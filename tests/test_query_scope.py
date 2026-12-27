"""Tests for query-time scope pushdown (source_path / node-kind filtering).

Covers the SQL filter builders, the lexical-search pushdown, and the
post-expansion scope guard helpers added to support genre-restricted queries.
"""

from __future__ import annotations

from doc_kg.dockg import DocNode
from doc_kg.kg import _node_in_scope, _vector_where
from doc_kg.store import GraphStore, _node_filter_sql

# ---------------------------------------------------------------------------
# _node_filter_sql — parameterised SQL fragment for the nodes table
# ---------------------------------------------------------------------------


class TestNodeFilterSql:
    def test_empty_returns_no_clause(self):
        assert _node_filter_sql(None, None) == ("", [])

    def test_prefixes_only(self):
        sql, params = _node_filter_sql(("sci-fi/",), None, alias="n")
        assert sql.startswith(" AND ")
        assert "n.file_path LIKE ?" in sql
        assert "ESCAPE" in sql
        assert params == ["sci-fi/%"]

    def test_kinds_only(self):
        sql, params = _node_filter_sql(None, ("chunk", "section"), alias="n")
        assert "n.kind IN (?, ?)" in sql
        assert params == ["chunk", "section"]

    def test_prefixes_and_kinds_combined(self):
        sql, params = _node_filter_sql(("a/", "b/"), ("chunk",), alias="n")
        assert " OR " in sql  # two prefixes OR-combined
        assert params == ["a/%", "b/%", "chunk"]

    def test_like_wildcards_escaped(self):
        # %/_ in a prefix must be matched literally, not as wildcards.
        _, params = _node_filter_sql(("100%_done/",), None)
        assert params == [r"100\%\_done/%"]


# ---------------------------------------------------------------------------
# _vector_where — vector-store prefilter string
# ---------------------------------------------------------------------------


class TestVectorWhere:
    def test_empty_returns_none(self):
        assert _vector_where(None, None) is None

    def test_prefixes(self):
        where = _vector_where(("sci-fi/",), None)
        assert where == "(substr(file_path, 1, 7) = 'sci-fi/')"

    def test_kinds(self):
        where = _vector_where(None, ("chunk", "section"))
        assert where == "kind IN ('chunk', 'section')"

    def test_combined(self):
        where = _vector_where(("a/",), ("chunk",))
        assert where == "(substr(file_path, 1, 2) = 'a/') AND kind IN ('chunk')"

    def test_single_quotes_escaped(self):
        where = _vector_where(("o'brien/",), None)
        assert "o''brien/" in where

    def test_underscore_matches_literally(self):
        # An equality on the leading characters, so SQL LIKE wildcards (%/_)
        # in a prefix need no escaping and cannot over-match (e.g. 'doc_kg'
        # must not match 'docXkg').
        where = _vector_where(("doc_kg/",), None)
        assert where == "(substr(file_path, 1, 7) = 'doc_kg/')"
        assert "LIKE" not in where


# ---------------------------------------------------------------------------
# _node_in_scope — final post-expansion guard
# ---------------------------------------------------------------------------


class TestNodeInScope:
    def test_unconstrained_matches(self):
        assert _node_in_scope({"file_path": "x", "kind": "topic"}, None, None) is True

    def test_prefix_match(self):
        n = {"file_path": "science-fiction/Dune.md", "kind": "chunk"}
        assert _node_in_scope(n, ("science-fiction/",), None) is True

    def test_prefix_mismatch(self):
        n = {"file_path": "philosophy/Ethics.md", "kind": "chunk"}
        assert _node_in_scope(n, ("science-fiction/",), None) is False

    def test_kind_match_and_mismatch(self):
        n = {"file_path": "a/x.md", "kind": "topic"}
        assert _node_in_scope(n, None, ("chunk", "section")) is False
        assert _node_in_scope(n, None, ("topic",)) is True

    def test_missing_file_path_treated_as_empty(self):
        assert _node_in_scope({"kind": "chunk"}, ("a/",), None) is False


# ---------------------------------------------------------------------------
# search_lexical pushdown — true in-DB filtering
# ---------------------------------------------------------------------------


def _genre_nodes() -> list[DocNode]:
    """Two chunks under different genre subtrees plus a section node."""
    return [
        DocNode(
            id="chunk:sci-fi/dune.md:0",
            kind="chunk",
            name="c0",
            title="Arrakis",
            file_path="science-fiction/dune.md",
            char_start=0,
            char_end=80,
            heading_level=None,
            text="The desert planet spice melange shapes galactic travel.",
        ),
        DocNode(
            id="chunk:phil/ethics.md:0",
            kind="chunk",
            name="c1",
            title="Virtue",
            file_path="philosophy/ethics.md",
            char_start=0,
            char_end=80,
            heading_level=None,
            text="The desert of vice and the mean of virtue and travel of the soul.",
        ),
        DocNode(
            id="section:sci-fi/dune.md:s0",
            kind="section",
            name="s0",
            title="Part One",
            file_path="science-fiction/dune.md",
            char_start=0,
            char_end=200,
            heading_level=1,
            text="Part one covers desert travel and political intrigue on Arrakis.",
        ),
    ]


class TestSearchLexicalPushdown:
    def _store(self, tmp_path):
        store = GraphStore(tmp_path / "g.sqlite")
        store.write(_genre_nodes(), [], wipe=True)
        store.rebuild_fts(quiet=True)
        return store

    def test_unscoped_returns_both_genres(self, tmp_path):
        store = self._store(tmp_path)
        ids = store.search_lexical("desert travel", limit=10)
        # Without a filter, chunks from both genre subtrees are eligible.
        assert "chunk:sci-fi/dune.md:0" in ids
        assert "chunk:phil/ethics.md:0" in ids
        store.close()

    def test_prefix_pushdown_restricts_to_genre(self, tmp_path):
        store = self._store(tmp_path)
        ids = store.search_lexical("desert travel", limit=10, file_prefixes=("science-fiction/",))
        assert ids
        assert all("sci-fi" in i or "science-fiction" in i for i in ids)
        # the philosophy chunk must be excluded
        assert "chunk:phil/ethics.md:0" not in ids
        store.close()

    def test_kind_pushdown_restricts_to_chunks(self, tmp_path):
        store = self._store(tmp_path)
        ids = store.search_lexical("desert travel", limit=10, node_kinds=("chunk",))
        assert ids
        assert "section:sci-fi/dune.md:s0" not in ids
        store.close()

    def test_combined_pushdown(self, tmp_path):
        store = self._store(tmp_path)
        ids = store.search_lexical(
            "desert travel",
            limit=10,
            file_prefixes=("science-fiction/",),
            node_kinds=("chunk",),
        )
        assert ids == ["chunk:sci-fi/dune.md:0"]
        store.close()

    def test_node_ids_apply_before_the_phrase_is_judged(self, tmp_path):
        """A phrase found only outside the set must not stop the any-word search."""
        store = self._store(tmp_path)
        phrase = "galactic travel"  # word for word in the sci-fi chunk alone
        assert store.search_lexical(phrase) == ["chunk:sci-fi/dune.md:0"]
        ids = store.search_lexical(phrase, node_ids={"chunk:phil/ethics.md:0"})
        assert ids == ["chunk:phil/ethics.md:0"]
        store.close()

    def test_an_empty_set_of_node_ids_matches_nothing(self, tmp_path):
        store = self._store(tmp_path)
        assert store.search_lexical("desert travel", node_ids=set()) == []
        store.close()

    def test_node_ids_may_be_many_and_hold_quotes(self, tmp_path):
        """More IDs than SQLite allows bound parameters (32,766)."""
        store = self._store(tmp_path)
        many = {f"chunk:o'clock:{i}" for i in range(40000)} | {"chunk:phil/ethics.md:0"}
        assert store.search_lexical("desert travel", node_ids=many) == ["chunk:phil/ethics.md:0"]
        store.close()


# ---------------------------------------------------------------------------
# A scoped query end to end, on a real build (sqlite-vec is the only backend)
# ---------------------------------------------------------------------------


class _KeywordEmbedder:
    """One dimension per keyword, plus a constant so no vector is zero."""

    _words = ("whale", "rocket")
    dim = len(_words) + 1
    model_name = "keyword-test"

    def embed_texts(self, texts, encode_batch_size: int = 128):
        return [[float(w in t.lower()) for w in self._words] + [0.01] for t in texts]

    def embed_query(self, query: str):
        return self.embed_texts([query])[0]


def test_a_path_prefix_scope_runs_on_the_vector_store(tmp_path, monkeypatch):
    from doc_kg import DocKG

    monkeypatch.setattr("doc_kg.kg.make_embedder", lambda *_a, **_k: _KeywordEmbedder())
    text = "".join(f"Line {i} of this page mentions the whale once.\n" for i in range(12))
    # 'sea_x' differs from 'seaXx' only where a LIKE wildcard would match.
    for folder in ("sea_x", "seaXx", "sky"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "page.md").write_text(f"# Page\n\n{text}", encoding="utf-8")
    kg = DocKG(
        tmp_path,
        chunk_strategy="fixed",
        enable_topics=False,
        enable_entities=False,
        enable_keywords=False,
    )
    kg.build(wipe=True, discover_similar=False)
    try:
        everywhere = {n["file_path"] for n in kg.query("whale", k=8).nodes}
        assert {"sea_x/page.md", "seaXx/page.md", "sky/page.md"} <= everywhere
        for call in (kg.query, kg.pack):
            scoped = {
                n["file_path"] for n in call("whale", k=8, source_path_prefixes=("sea_x/",)).nodes
            }
            assert scoped == {"sea_x/page.md"}
    finally:
        kg.close()
