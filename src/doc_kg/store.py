#!/usr/bin/env python3
"""
store.py

GraphStore — SQLite persistence layer for DocKG.

Mirrors CodeKG's GraphStore almost exactly.  SQLite is the authoritative,
canonical store.  No embeddings, no vector store, no text parsing.

Schema differences from PyCodeKG:
  - ``nodes.text``   replaces  ``nodes.docstring``
  - ``nodes.title``  replaces  ``nodes.qualname``
  - ``nodes.char_start`` / ``nodes.char_end``  replace  ``nodes.lineno`` / ``nodes.end_lineno``
  - ``nodes.heading_level`` is new (int, nullable)
  - DEFAULT_RELS includes SIMILAR_TO and NEXT in addition to CONTAINS/REFERENCES

Author: Eric G. Suchanek, PhD
License: Elastic 2.0
"""

from __future__ import annotations

import contextlib
import json
import re
import sqlite3
from collections.abc import Collection, Iterable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from rich.console import Console

from doc_kg.dockg import DocEdge, DocNode

# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

#: The node columns, in the order every read path selects them and
#: :func:`_row_to_node` unpacks them. One tuple drives both, so a column can
#: never reach some reads and not others -- the failure that put an
#: unselected `metadata` column into one of doc_kg's read paths (and three of
#: ftree_kg's), where a missing key reads as "undated" rather than raising.
_NODE_COLUMNS: tuple[str, ...] = (
    "id",
    "kind",
    "name",
    "title",
    "file_path",
    "char_start",
    "char_end",
    "heading_level",
    "text",
    "content_type",
    "book",
    "chapter",
    "verse_start",
    "verse_end",
    "metadata",
)

#: ``"id, kind, name, ..."`` -- interpolated into every node SELECT.
_NODE_COLUMN_SQL = ", ".join(_NODE_COLUMNS)

#: ``"n.id, n.kind, n.name, ..."`` -- for SELECTs that join `nodes` against
#: another table, where a bare column name would be ambiguous.
_NODE_COLUMN_SQL_N = ", ".join(f"n.{c}" for c in _NODE_COLUMNS)

_SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA synchronous=NORMAL;

CREATE TABLE IF NOT EXISTS nodes (
  id            TEXT PRIMARY KEY,
  kind          TEXT NOT NULL,
  name          TEXT NOT NULL,
  title         TEXT,
  file_path     TEXT,
  char_start    INTEGER,
  char_end      INTEGER,
  heading_level INTEGER,
  text          TEXT,
  content_type  TEXT,
  book          TEXT,
  chapter       INTEGER,
  verse_start   INTEGER,
  verse_end     INTEGER,
  metadata      TEXT
);

CREATE TABLE IF NOT EXISTS edges (
  src      TEXT NOT NULL,
  rel      TEXT NOT NULL,
  dst      TEXT NOT NULL,
  evidence TEXT,
  PRIMARY KEY (src, rel, dst)
);

CREATE INDEX IF NOT EXISTS idx_nodes_kind      ON nodes(kind);
CREATE INDEX IF NOT EXISTS idx_nodes_name      ON nodes(name);
CREATE INDEX IF NOT EXISTS idx_nodes_file_path ON nodes(file_path);

CREATE INDEX IF NOT EXISTS idx_edges_src ON edges(src);
CREATE INDEX IF NOT EXISTS idx_edges_dst ON edges(dst);
CREATE INDEX IF NOT EXISTS idx_edges_rel ON edges(rel);
CREATE INDEX IF NOT EXISTS idx_edges_src_rel ON edges(src, rel);
CREATE INDEX IF NOT EXISTS idx_edges_dst_rel ON edges(dst, rel);
"""

# Default edge types used for graph expansion (document layer only)
DEFAULT_RELS: tuple[str, ...] = (
    "CONTAINS",
    "NEXT",
    "REFERENCES",
    "SIMILAR_TO",
    "HAS_TOPIC",
    "MENTIONS_ENTITY",
    "HAS_KEYWORD",
)

# Memory layer edge types (semantic assertions + events)
MEMORY_RELS: tuple[str, ...] = (
    "SUPPORTS",  # chunk → assertion
    "ABOUT",  # assertion → entity (subject)
    "REFERS_TO",  # assertion → entity (object)
    "INVOLVES",  # event → entity
    "DESCRIBES",  # chunk → event
    "SUPERSEDES",  # assertion → assertion
    "DERIVED_FROM",  # assertion → event
)


# ---------------------------------------------------------------------------
# Provenance metadata returned by expand()
# ---------------------------------------------------------------------------


class ProvMeta:
    """
    Provenance metadata for a node returned by :meth:`GraphStore.expand`.

    :param best_hop: Minimum hop distance from any seed node.
    :param via_seed: ID of the seed node that yielded the shortest path.
    """

    __slots__ = ("best_hop", "via_seed")

    def __init__(self, best_hop: int, via_seed: str) -> None:
        self.best_hop = best_hop
        self.via_seed = via_seed

    def __repr__(self) -> str:
        return f"ProvMeta(best_hop={self.best_hop}, via_seed={self.via_seed!r})"


# ---------------------------------------------------------------------------
# GraphStore
# ---------------------------------------------------------------------------


class GraphStore:
    """
    SQLite-backed authoritative store for the DocKG.

    Manages the ``nodes`` and ``edges`` tables and provides graph
    traversal primitives used by the query layer.

    Example::

        store = GraphStore("dockg.sqlite")
        store.write(nodes, edges, wipe=True)
        print(store.stats())

    :param db_path: Path to the SQLite database file (created if absent).
    """

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self._con: sqlite3.Connection | None = None

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    @property
    def con(self) -> sqlite3.Connection:
        """Lazy SQLite connection (created on first access)."""
        if self._con is None:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            self._con = sqlite3.connect(
                str(self.db_path),
                check_same_thread=False,
            )
            self._con.executescript(_SCHEMA_SQL)
            # Migrate existing DBs: add verse columns if they don't exist yet
            for col, typ in [
                ("content_type", "TEXT"),
                ("book", "TEXT"),
                ("chapter", "INTEGER"),
                ("verse_start", "INTEGER"),
                ("verse_end", "INTEGER"),
                ("metadata", "TEXT"),
            ]:
                try:
                    self._con.execute(f"ALTER TABLE nodes ADD COLUMN {col} {typ}")
                    self._con.commit()
                except Exception:  # pylint: disable=broad-exception-caught  # column already exists — sqlite3.OperationalError
                    pass
        return self._con

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        if self._con is not None:
            self._con.close()
            self._con = None

    def __enter__(self) -> GraphStore:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def clear(self) -> None:
        """Delete all nodes and edges."""
        self.con.execute("DELETE FROM edges;")
        self.con.execute("DELETE FROM nodes;")
        self.con.commit()

    def stamp_meta(self, builder_name: str, builder_version: str) -> None:
        """Write KGRAG builder-version metadata into the ``_kgrag_meta`` table.

        :param builder_name: Builder package name (e.g. ``"doc_kg"``).
        :param builder_version: Builder package ``__version__``.
        """
        self.con.execute(
            "CREATE TABLE IF NOT EXISTS _kgrag_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        self.con.executemany(
            "INSERT OR REPLACE INTO _kgrag_meta (key, value) VALUES (?, ?)",
            [
                ("builder_name", builder_name),
                ("builder_version", builder_version),
                ("built_at", datetime.now(UTC).isoformat()),
            ],
        )
        self.con.commit()

    def write(
        self,
        nodes: Sequence[DocNode],
        edges: Sequence[DocEdge],
        *,
        wipe: bool = False,
        quiet: bool = False,
        batch_size: int = 10_000,
    ) -> None:
        """Persist a complete graph to SQLite.

        :param nodes: Node list from :class:`~doc_kg.graph.DocGraph`.
        :param edges: Edge list from :class:`~doc_kg.graph.DocGraph`.
        :param wipe: If ``True``, clear existing data before writing.
        :param quiet: Suppress progress output (default: ``False``).
        :param batch_size: Rows per commit batch.
        """
        if wipe:
            if not quiet:
                Console().print("  Clearing existing graph\u2026")
            self.clear()
        self._upsert_nodes(nodes, quiet=quiet, batch_size=batch_size)
        self._upsert_edges(edges, quiet=quiet, batch_size=batch_size)

    def _upsert_nodes(
        self,
        nodes: Iterable[DocNode],
        *,
        quiet: bool = False,
        batch_size: int = 10_000,
    ) -> None:
        node_list = list(nodes)
        if not node_list:
            return

        if not quiet:
            from rich.progress import (  # pylint: disable=import-outside-toplevel
                BarColumn,
                MofNCompleteColumn,
                Progress,
                SpinnerColumn,
                TextColumn,
                TimeElapsedColumn,
                TimeRemainingColumn,
            )

            _ctx: contextlib.AbstractContextManager = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                TimeRemainingColumn(),
            )
        else:
            _ctx = contextlib.nullcontext()

        with _ctx as prog:
            task = (
                prog.add_task("  Writing nodes", total=len(node_list)) if prog is not None else None
            )
            for i in range(0, len(node_list), batch_size):
                batch = node_list[i : i + batch_size]
                self.con.executemany(
                    """
                    INSERT INTO nodes
                      (id, kind, name, title, file_path, char_start, char_end, heading_level,
                       text, content_type, book, chapter, verse_start, verse_end, metadata)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                      kind=excluded.kind,
                      name=excluded.name,
                      title=excluded.title,
                      file_path=excluded.file_path,
                      char_start=excluded.char_start,
                      char_end=excluded.char_end,
                      heading_level=excluded.heading_level,
                      text=excluded.text,
                      content_type=excluded.content_type,
                      book=excluded.book,
                      chapter=excluded.chapter,
                      verse_start=excluded.verse_start,
                      verse_end=excluded.verse_end,
                      metadata=excluded.metadata
                    """,
                    [
                        (
                            n.id,
                            n.kind,
                            n.name,
                            n.title,
                            n.file_path,
                            n.char_start,
                            n.char_end,
                            n.heading_level,
                            n.text,
                            n.content_type,
                            n.book,
                            n.chapter,
                            n.verse_start,
                            n.verse_end,
                            (json.dumps(n.metadata, ensure_ascii=False) if n.metadata else None),
                        )
                        for n in batch
                    ],
                )
                self.con.commit()
                if prog is not None and task is not None:
                    prog.advance(task, len(batch))

    def _upsert_edges(
        self,
        edges: Iterable[DocEdge],
        *,
        quiet: bool = False,
        batch_size: int = 10_000,
    ) -> None:
        edge_list = list(edges)
        if not edge_list:
            return

        if not quiet:
            from rich.progress import (  # pylint: disable=import-outside-toplevel
                BarColumn,
                MofNCompleteColumn,
                Progress,
                SpinnerColumn,
                TextColumn,
                TimeElapsedColumn,
                TimeRemainingColumn,
            )

            _ctx: contextlib.AbstractContextManager = Progress(
                SpinnerColumn(),
                TextColumn("[progress.description]{task.description}"),
                BarColumn(),
                MofNCompleteColumn(),
                TimeElapsedColumn(),
                TimeRemainingColumn(),
            )
        else:
            _ctx = contextlib.nullcontext()

        with _ctx as prog:
            task = (
                prog.add_task("  Writing edges", total=len(edge_list)) if prog is not None else None
            )
            for i in range(0, len(edge_list), batch_size):
                batch = edge_list[i : i + batch_size]
                self.con.executemany(
                    """
                    INSERT INTO edges (src, rel, dst, evidence)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(src, rel, dst) DO UPDATE SET
                      evidence=excluded.evidence
                    """,
                    [
                        (
                            e.src,
                            e.rel,
                            e.dst,
                            (
                                json.dumps(e.evidence, ensure_ascii=False)
                                if e.evidence is not None
                                else None
                            ),
                        )
                        for e in batch
                    ],
                )
                self.con.commit()
                if prog is not None and task is not None:
                    prog.advance(task, len(batch))

    # ------------------------------------------------------------------
    # Read — single node
    # ------------------------------------------------------------------

    def node(self, node_id: str) -> dict | None:
        """Fetch a single node by id.

        :param node_id: Stable node identifier.
        :return: Node dict or ``None`` if not found.
        """
        row = self.con.execute(
            f"""
            SELECT {_NODE_COLUMN_SQL}
            FROM nodes WHERE id = ?
            """,
            (node_id,),
        ).fetchone()
        return _row_to_node(row) if row else None

    def nodes_batch(self, node_ids: set[str]) -> dict[str, dict]:
        """Fetch multiple nodes in a single query.

        :param node_ids: Node IDs to fetch.
        :return: ``{node_id: node_dict}`` for all found nodes.
        """
        if not node_ids:
            return {}
        self.con.execute("DROP TABLE IF EXISTS _tmp_nids;")
        self.con.execute("CREATE TEMP TABLE _tmp_nids (id TEXT PRIMARY KEY);")
        self.con.executemany("INSERT INTO _tmp_nids (id) VALUES (?)", [(i,) for i in node_ids])
        rows = self.con.execute(f"""
            SELECT {_NODE_COLUMN_SQL_N}
            FROM nodes n
            JOIN _tmp_nids t ON t.id = n.id
            """).fetchall()
        return {r[0]: _row_to_node(r) for r in rows}

    # ------------------------------------------------------------------
    # Read — filtered node lists
    # ------------------------------------------------------------------

    def count_nodes(self, *, kinds: Sequence[str] | None = None) -> int:
        """Return total count of nodes matching optional kind filter.

        :param kinds: Restrict to these node kinds.
        :return: Row count.
        """
        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            row = self.con.execute(
                f"SELECT COUNT(*) FROM nodes WHERE kind IN ({placeholders})",
                list(kinds),
            ).fetchone()
        else:
            row = self.con.execute("SELECT COUNT(*) FROM nodes").fetchone()
        return int(row[0]) if row else 0

    def query_nodes(
        self,
        *,
        kinds: Sequence[str] | None = None,
        file_path: str | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[dict]:
        """Return nodes matching optional filters.

        :param kinds: Restrict to these node kinds (e.g. ``["chunk", "section"]``).
        :param file_path: Restrict to nodes in this file path (exact match).
        :param limit: Maximum rows to return (``None`` = all).
        :param offset: Row offset for pagination.
        :return: List of node dicts.
        """
        clauses: list[str] = []
        params: list[object] = []

        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"kind IN ({placeholders})")
            params.extend(kinds)

        if file_path is not None:
            clauses.append("file_path = ?")
            params.append(file_path)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        page = ""
        if limit is not None:
            page = f"LIMIT {int(limit)} OFFSET {int(offset)}"

        rows = self.con.execute(
            f"""
            SELECT {_NODE_COLUMN_SQL}
            FROM nodes {where}
            ORDER BY file_path, char_start
            {page}
            """,
            params,
        ).fetchall()
        return [_row_to_node(r) for r in rows]

    def iter_nodes(
        self,
        *,
        kinds: Sequence[str] | None = None,
        batch_size: int = 512,
    ):
        """Yield node dicts in batches without loading all rows into RAM.

        :param kinds: Restrict to these node kinds.
        :param batch_size: Rows per batch.
        :return: Generator of ``list[dict]`` batches.
        """
        clauses: list[str] = []
        params: list[object] = []

        if kinds:
            placeholders = ",".join("?" for _ in kinds)
            clauses.append(f"kind IN ({placeholders})")
            params.extend(kinds)

        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        cursor = self.con.execute(
            f"""
            SELECT {_NODE_COLUMN_SQL}
            FROM nodes {where}
            ORDER BY file_path, char_start
            """,
            params,
        )

        while True:
            rows = cursor.fetchmany(batch_size)
            if not rows:
                break
            yield [_row_to_node(r) for r in rows]

    # ------------------------------------------------------------------
    # Read — edges
    # ------------------------------------------------------------------

    def edges_within(self, node_ids: set[str]) -> list[dict]:
        """Return all edges where both src and dst are in *node_ids*.

        :param node_ids: Set of node IDs to restrict to.
        :return: List of edge dicts.
        """
        if not node_ids:
            return []

        self.con.execute("DROP TABLE IF EXISTS _tmp_ids;")
        self.con.execute("CREATE TEMP TABLE _tmp_ids (id TEXT PRIMARY KEY);")
        self.con.executemany("INSERT INTO _tmp_ids (id) VALUES (?)", [(i,) for i in node_ids])
        # CROSS JOIN makes SQLite start from the given nodes, not from every edge.
        rows = self.con.execute("""
            SELECT e.src, e.rel, e.dst, e.evidence
            FROM _tmp_ids s
            CROSS JOIN edges e ON e.src = s.id
            CROSS JOIN _tmp_ids d ON d.id = e.dst
            ORDER BY e.src, e.rel, e.dst
            """).fetchall()
        return [{"src": r[0], "rel": r[1], "dst": r[2], "evidence": r[3]} for r in rows]

    def edges_from(
        self, node_id: str, *, rel: str | None = None, limit: int | None = None
    ) -> list[dict]:
        """Return all edges originating from *node_id*.

        :param node_id: Source node identifier.
        :param rel: Relation type filter (``None`` returns all relations).
        :param limit: Maximum number of edges to return.
        :return: List of edge dicts.
        """
        if rel is not None:
            query = "SELECT src, rel, dst, evidence FROM edges WHERE src = ? AND rel = ?"
            params: list[object] = [node_id, rel]
        else:
            query = "SELECT src, rel, dst, evidence FROM edges WHERE src = ?"
            params: list[object] = [node_id]
        if limit is not None:
            query += " LIMIT ?"
            params.append(limit)
        rows = self.con.execute(query, params).fetchall()
        return [{"src": r[0], "rel": r[1], "dst": r[2], "evidence": r[3]} for r in rows]

    def edges_touching(
        self,
        node_id: str,
        *,
        direction: str = "both",
        rels: Sequence[str] | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        """Return the edges incident on *node_id*, in either or both directions.

        The same contract as :meth:`kg_utils.store.GraphStore.edges_touching`:
        every relation unless *rels* narrows it, ordered by ``(rel, src, dst)``
        so a capped result is deterministic.

        :param node_id: The node whose edges to return.
        :param direction: ``"out"``, ``"in"`` or ``"both"``.
        :param rels: Relation types to keep, or ``None`` for all of them.
        :param limit: Maximum number of edges, or ``None`` for no cap.
        :return: Edge dicts with keys ``src``, ``rel``, ``dst``, ``evidence``.
        :raises ValueError: If *direction* is not one of the three values.
        """
        if direction == "out":
            where, args = "src = ?", [node_id]
        elif direction == "in":
            where, args = "dst = ?", [node_id]
        elif direction == "both":
            where, args = "(src = ? OR dst = ?)", [node_id, node_id]
        else:
            raise ValueError(f"direction must be 'out', 'in' or 'both', got {direction!r}")
        sql = f"SELECT src, rel, dst, evidence FROM edges WHERE {where}"
        params: list[object] = list(args)
        if rels:
            sql += f" AND rel IN ({','.join('?' for _ in rels)})"
            params.extend(rels)
        sql += " ORDER BY rel, src, dst"
        if limit is not None:
            sql += " LIMIT ?"
            params.append(limit)
        rows = self.con.execute(sql, params).fetchall()
        return [{"src": r[0], "rel": r[1], "dst": r[2], "evidence": r[3]} for r in rows]

    # ------------------------------------------------------------------
    # Graph traversal
    # ------------------------------------------------------------------

    def expand(
        self,
        seed_ids: Iterable[str],
        *,
        hop: int = 1,
        rels: tuple[str, ...] = DEFAULT_RELS,
        max_frontier: int = 5_000,
    ) -> dict[str, ProvMeta]:
        """Expand the graph from *seed_ids* up to *hop* hops.

        Returns a mapping from every reachable node ID to its
        :class:`ProvMeta` (minimum hop distance and originating seed).

        Uses a single batched SQL query per hop (via a temp table + UNION)
        rather than one query per frontier node, which is orders of magnitude
        faster over large graphs.  The frontier is capped at *max_frontier*
        nodes before each hop to prevent explosive expansion through
        high-degree hub nodes (e.g. CO_OCCURS_WITH, CONTAINS).

        A node reached from several seeds at the same hop is credited
        (``via_seed``) to the seed that comes first in *seed_ids*, so pass the
        seeds best match first. The frontier keeps that order at every hop,
        and the cap keeps its head. A set gives no such order, so a set is
        taken in sorted ID order, the same in every process.

        :param seed_ids: Starting node IDs (hop 0), best match first.
        :param hop: Maximum number of hops to traverse.
        :param rels: Edge relation types to follow.
        :param max_frontier: Maximum frontier size per hop.  The nodes
            reached from the weakest seeds are dropped before the next hop
            (seeds are always kept at hop 0).
        :return: ``{node_id: ProvMeta}`` for all reachable nodes.
        """
        rels = tuple(rels)
        rel_ph = ",".join("?" for _ in rels)

        if isinstance(seed_ids, (set, frozenset)):
            seed_ids = sorted(seed_ids)
        meta: dict[str, ProvMeta] = {}
        for sid in seed_ids:
            meta.setdefault(sid, ProvMeta(best_hop=0, via_seed=sid))
        frontier: list[str] = list(meta)

        for h in range(1, hop + 1):
            if not frontier:
                break

            # Cap frontier to prevent explosive fan-out through hub nodes.
            if len(frontier) > max_frontier:
                frontier = frontier[:max_frontier]

            # Load frontier + provenance into a temp table for batch lookup.
            self.con.execute("DROP TABLE IF EXISTS _tmp_frontier;")
            self.con.execute(
                "CREATE TEMP TABLE _tmp_frontier (id TEXT PRIMARY KEY, via_seed TEXT, ord INTEGER);"
            )
            self.con.executemany(
                "INSERT INTO _tmp_frontier (id, via_seed, ord) VALUES (?, ?, ?)",
                [(nid, meta[nid].via_seed, i) for i, nid in enumerate(frontier)],
            )

            # Two index-friendly JOIN scans (no OR) unified with UNION ALL.
            # CROSS JOIN makes SQLite start from the frontier; left to choose,
            # it reads every edge of the given relations.
            rows = self.con.execute(
                f"""
                SELECT f.ord, f.via_seed, e.src, e.dst
                FROM _tmp_frontier f
                CROSS JOIN edges e ON e.src = f.id
                WHERE e.rel IN ({rel_ph})
                UNION ALL
                SELECT f.ord, f.via_seed, e.src, e.dst
                FROM _tmp_frontier f
                CROSS JOIN edges e ON e.dst = f.id
                WHERE e.rel IN ({rel_ph})
                ORDER BY 1, 3, 4
                """,
                (*rels, *rels),
            ).fetchall()

            nxt: list[str] = []
            for _ord, via_seed, src, dst in rows:
                for cand in (src, dst):
                    if cand not in meta:
                        meta[cand] = ProvMeta(best_hop=h, via_seed=via_seed)
                        nxt.append(cand)

            frontier = nxt

        return meta

    # ------------------------------------------------------------------
    # Lexical (full-text) index — SQLite FTS5
    # ------------------------------------------------------------------

    def rebuild_fts(self, *, quiet: bool = False) -> int:
        """(Re)build the FTS5 lexical index over chunk text.

        Creates a *contentless* FTS5 table ``nodes_fts`` keyed by ``nodes.rowid``
        so it stores only the inverted index (≈1× the chunk text size), not a
        second copy of the text.  Safe to call repeatedly — it drops and
        rebuilds.  No-ops cleanly if SQLite was compiled without FTS5.

        :param quiet: Suppress the summary line.
        :return: Number of chunk rows indexed (``0`` if FTS5 is unavailable).
        """
        con = self.con
        try:
            con.execute("DROP TABLE IF EXISTS nodes_fts")
            con.execute("CREATE VIRTUAL TABLE nodes_fts USING fts5(text, content='')")
        except sqlite3.OperationalError as exc:  # FTS5 not compiled in
            if not quiet:
                Console().print(f"  [yellow]FTS5 unavailable, skipping lexical index ({exc})[/]")
            return 0
        con.execute(
            "INSERT INTO nodes_fts(rowid, text) "
            "SELECT rowid, text FROM nodes "
            "WHERE kind='chunk' AND text IS NOT NULL AND text != ''"
        )
        con.commit()
        n = con.execute("SELECT count(*) FROM nodes_fts").fetchone()[0]
        if not quiet:
            Console().print(f"  Built lexical index (nodes_fts): {n} chunks")
        return n

    def has_fts(self) -> bool:
        """Return ``True`` if the ``nodes_fts`` lexical index exists."""
        row = self.con.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='nodes_fts'"
        ).fetchone()
        return row is not None

    def search_lexical(
        self,
        query: str,
        *,
        limit: int = 24,
        file_prefixes: Sequence[str] | None = None,
        node_kinds: Sequence[str] | None = None,
        node_ids: Collection[str] | None = None,
    ) -> list[str]:
        """BM25 lexical search over chunk text via FTS5.

        Tries an exact-phrase query first (adjacent terms, in order), then falls
        back to an OR-of-terms query for recall.  Returns chunk node IDs ordered
        best-first.  Returns ``[]`` when the index is absent (older corpora) or
        the query has no usable terms, so callers degrade to dense-only.

        When ``file_prefixes``, ``node_kinds`` or ``node_ids`` are given, the underlying SQL is
        constrained so the filter is applied *in the database* (true pushdown)
        rather than discarding rows after retrieval — this keeps the BM25 budget
        focused on in-scope nodes (e.g. a single genre subtree).  The fallback
        then runs when no *in-scope* node holds the phrase.

        :param query: Natural-language query string.
        :param limit: Maximum number of chunk IDs to return.
        :param file_prefixes: Restrict to nodes whose ``file_path`` starts with
            any of these prefixes (matched with SQL ``LIKE '<prefix>%'``).
        :param node_kinds: Restrict to nodes whose ``kind`` is in this set.
        :param node_ids: Restrict to these node IDs, however many; an empty
            collection matches nothing.
        :return: Ordered list of node IDs.
        """
        if not self.has_fts():
            return []
        terms = _fts_terms(query)
        if not terms:
            return []
        con = self.con

        filter_sql, filter_params = _node_filter_sql(
            file_prefixes, node_kinds, node_ids=node_ids, alias="n"
        )

        def _run(match: str) -> list[str]:
            try:
                rows = con.execute(
                    "SELECT n.id FROM nodes_fts f JOIN nodes n ON n.rowid = f.rowid "
                    f"WHERE nodes_fts MATCH ?{filter_sql} ORDER BY bm25(nodes_fts) LIMIT ?",
                    (match, *filter_params, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                return []
            return [r[0] for r in rows]

        ids = _run('"' + " ".join(terms) + '"')  # phrase
        if not ids:
            ids = _run(" OR ".join(terms))  # any-term fallback
        return ids

    # ------------------------------------------------------------------
    # Stats
    # ------------------------------------------------------------------

    def stats(self) -> dict:
        """Return node and edge counts by kind/relation.

        :return: dict with ``total_nodes``, ``total_edges``, ``node_counts``,
                 ``edge_counts``.
        """
        node_rows = self.con.execute("SELECT kind, COUNT(*) FROM nodes GROUP BY kind").fetchall()
        edge_rows = self.con.execute("SELECT rel, COUNT(*) FROM edges GROUP BY rel").fetchall()
        total_nodes = self.con.execute("SELECT COUNT(*) FROM nodes").fetchone()[0]
        total_edges = self.con.execute("SELECT COUNT(*) FROM edges").fetchone()[0]
        return {
            "db_path": str(self.db_path),
            "total_nodes": total_nodes,
            "total_edges": total_edges,
            "node_counts": {r[0]: r[1] for r in node_rows},
            "edge_counts": {r[0]: r[1] for r in edge_rows},
        }

    def __repr__(self) -> str:
        return f"GraphStore(db_path={self.db_path!r})"


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

_FTS_TOKEN = re.compile(r"[a-z0-9]+")


def _node_filter_sql(
    file_prefixes: Sequence[str] | None,
    node_kinds: Sequence[str] | None,
    *,
    node_ids: Collection[str] | None = None,
    alias: str = "n",
) -> tuple[str, list[str]]:
    """Build a parameterised SQL fragment scoping a ``nodes`` query.

    Produces a leading-``AND`` clause (or empty string) plus the ordered bind
    parameters, restricting rows by ``file_path`` prefix, ``kind`` and/or ``id``.  All
    values are bound, never interpolated, so prefixes/kinds are injection-safe.

    :param file_prefixes: Prefixes matched as ``file_path LIKE '<prefix>%'``
        (OR-combined).  ``%`` and ``_`` in a prefix are escaped so they match
        literally.
    :param node_kinds: Allowed ``kind`` values (IN-combined).
    :param node_ids: Allowed ``id`` values, bound as one JSON array because
        SQLite limits the number of bound parameters.  Empty allows none.
    :param alias: Table alias for the ``nodes`` table in the surrounding query.
    :return: ``(sql_fragment, params)`` where ``sql_fragment`` begins with
        ``" AND "`` when non-empty.
    """
    clauses: list[str] = []
    params: list[str] = []
    if file_prefixes:
        ors: list[str] = []
        for prefix in file_prefixes:
            escaped = prefix.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            ors.append(f"{alias}.file_path LIKE ? ESCAPE '\\'")
            params.append(f"{escaped}%")
        clauses.append("(" + " OR ".join(ors) + ")")
    if node_kinds:
        placeholders = ", ".join("?" for _ in node_kinds)
        clauses.append(f"{alias}.kind IN ({placeholders})")
        params.extend(node_kinds)
    if node_ids is not None:
        clauses.append(f"{alias}.id IN (SELECT value FROM json_each(?))")
        params.append(json.dumps(list(node_ids)))
    if not clauses:
        return "", []
    return " AND " + " AND ".join(clauses), params


def _fts_terms(query: str) -> list[str]:
    """Tokenise a query into bare alphanumeric terms for FTS5.

    Strips apostrophes, quotes and punctuation that would otherwise be
    interpreted as FTS5 query syntax (e.g. ``Lot's`` → ``lot``, ``s``).
    """
    return _FTS_TOKEN.findall(query.lower())


def _row_to_node(row: tuple) -> dict:
    """Convert a raw SQLite row into a node dict.

    Built from :data:`_NODE_COLUMNS`, the same tuple every SELECT
    interpolates, so the mapper cannot fall out of step with what was
    actually selected. The migration in :attr:`GraphStore.con` adds every
    column in :data:`_NODE_COLUMNS` on connection open, before any SELECT
    runs, so a row is always exactly this wide -- there is no older-schema
    case left to tolerate.

    :param row: A row in ``_NODE_COLUMNS`` order.
    :return: Node dict keyed by column name, with ``metadata`` decoded.
    """
    node = dict(zip(_NODE_COLUMNS, row, strict=True))
    node["metadata"] = _load_metadata(node.get("metadata"))
    return node


def _load_metadata(raw: str | None) -> dict:
    """Decode a stored metadata blob, tolerating anything unreadable.

    A corrupt or hand-edited blob yields an empty dict rather than raising:
    metadata is extension data, and losing it must not make the node itself
    unreadable.

    :param raw: The stored JSON text, or ``None``.
    :return: The decoded mapping, or ``{}``.
    """
    if not raw:
        return {}
    try:
        loaded = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return loaded if isinstance(loaded, dict) else {}
