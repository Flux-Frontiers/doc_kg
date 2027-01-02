"""``expand`` credits a shared neighbor to the best match (fleet sweep item 138).

When two seeds reach one node at the same hop, the node takes the first
seed's ``via_seed``, and ``query`` and ``pack`` rank it by that seed. Seeds go
in best match first and keep that order at every hop, including when the
frontier is cut to ``max_frontier``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap

from doc_kg.dockg import DocEdge, DocNode
from doc_kg.store import GraphStore

_SEEDS = [f"chunk:fan.md:{i:04d}" for i in range(16)]


def _node(nid: str, kind: str = "chunk") -> DocNode:
    return DocNode(
        id=nid,
        kind=kind,
        name=nid,
        title=nid,
        file_path="fan.md",
        char_start=0,
        char_end=10,
        heading_level=None,
        text=nid,
    )


def _fan_in(tmp_path):
    """Every seed is contained by one document, the shared neighbor."""
    store = GraphStore(tmp_path / "fan.sqlite")
    nodes = [_node("doc:fan.md", "document")] + [_node(s) for s in _SEEDS]
    edges = [DocEdge(src="doc:fan.md", rel="CONTAINS", dst=s) for s in _SEEDS]
    store.write(nodes, edges, wipe=True)
    return store


def test_shared_neighbor_goes_to_the_first_seed(tmp_path):
    store = _fan_in(tmp_path)
    for order in (_SEEDS, _SEEDS[::-1], _SEEDS[5:] + _SEEDS[:5]):
        meta = store.expand(order, hop=1, rels=("CONTAINS",))
        assert meta["doc:fan.md"].via_seed == order[0]
    store.close()


def test_seed_order_holds_at_the_second_hop(tmp_path):
    # s1 -> a -> x and s2 -> b -> x: x is two hops from both seeds.
    store = GraphStore(tmp_path / "g.sqlite")
    store.write(
        [_node(n) for n in ("s1", "s2", "a", "b", "x")],
        [
            DocEdge(src="s2", rel="NEXT", dst="b"),
            DocEdge(src="b", rel="NEXT", dst="x"),
            DocEdge(src="s1", rel="NEXT", dst="a"),
            DocEdge(src="a", rel="NEXT", dst="x"),
        ],
        wipe=True,
    )
    for order in (["s1", "s2"], ["s2", "s1"]):
        meta = store.expand(order, hop=2, rels=("NEXT",))
        assert meta["x"].best_hop == 2
        assert meta["x"].via_seed == order[0]
    store.close()


def test_the_frontier_cap_keeps_the_best_seeds_neighbors(tmp_path):
    # Each seed has its own neighbor; a cap of 2 keeps the first two seeds'.
    store = GraphStore(tmp_path / "g.sqlite")
    seeds = ["s1", "s2", "s3", "s4"]
    store.write(
        [_node(n) for n in seeds + ["n1", "n2", "n3", "n4", "m1", "m2", "m3", "m4"]],
        [DocEdge(src=f"s{i}", rel="NEXT", dst=f"n{i}") for i in range(1, 5)]
        + [DocEdge(src=f"n{i}", rel="NEXT", dst=f"m{i}") for i in range(1, 5)],
        wipe=True,
    )
    meta = store.expand(["s3", "s1", "s4", "s2"], hop=2, rels=("NEXT",), max_frontier=2)
    assert {n for n in meta if n.startswith("m")} == {"m3", "m1"}
    store.close()


def test_a_set_of_seeds_is_taken_in_id_order(tmp_path):
    """Callers that pass a set (diary_kg) get the same answer in every process."""
    store = _fan_in(tmp_path)
    meta = store.expand(set(_SEEDS), hop=1, rels=("CONTAINS",))
    assert meta["doc:fan.md"].via_seed == min(_SEEDS)
    store.close()


def test_the_first_seed_wins_under_every_hash_seed(tmp_path):
    store = _fan_in(tmp_path)
    store.close()
    script = textwrap.dedent(
        f"""
        from doc_kg.store import GraphStore

        store = GraphStore({str(tmp_path / "fan.sqlite")!r})
        meta = store.expand({_SEEDS[::-1]!r}, hop=1, rels=("CONTAINS",))
        print(meta["doc:fan.md"].via_seed)
        store.close()
        """
    )
    seen = set()
    for hash_seed in ("0", "1", "2", "3", "4"):
        env = {**os.environ, "PYTHONHASHSEED": hash_seed}
        out = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, check=True, env=env
        )
        seen.add(out.stdout.strip())
    assert seen == {_SEEDS[-1]}


# ---------------------------------------------------------------------------
# query and pack credit a neighbor to the seed with the lowest dist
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


def test_query_and_pack_credit_the_seed_with_the_lowest_dist(tmp_path, monkeypatch):
    """Fused rank can put a weak lexical seed first; the neighbor must not inherit it.

    A lexical-only seed carries a deliberately high ``dist`` for its
    neighbours. Here it comes first in fused order, and a closer dense seed
    second; the chunk between them must rank by the closer seed.
    """
    from doc_kg import DocKG

    monkeypatch.setattr("doc_kg.kg.make_embedder", lambda *_a, **_k: _KeywordEmbedder())
    text = "".join(f"Line {i} of this page mentions the whale once.\n" for i in range(40))
    (tmp_path / "page.md").write_text(f"# Page\n\n{text}", encoding="utf-8")
    kg = DocKG(
        tmp_path,
        chunk_strategy="fixed",
        enable_topics=False,
        enable_entities=False,
        enable_keywords=False,
    )
    kg.build(wipe=True, discover_similar=False)
    try:
        first, middle, last = (f"chunk:page.md:{i:04d}" for i in (0, 1, 2))
        assert kg.store.edges_within({first, middle, last})  # NEXT links them
        fused = {
            first: {"rank": 0, "dist": 0.6, "self_dist": 0.2},  # lexical-only seed
            last: {"rank": 1, "dist": 0.1, "self_dist": 0.1},  # closer dense seed
        }
        monkeypatch.setattr(kg, "_fused_seeds", lambda *_a, **_k: dict(fused))
        for call in (kg.query, kg.pack):
            nodes = {n["id"]: n for n in call("whale", k=2, hop=1, rels=("NEXT",)).nodes}
            assert nodes[middle]["relevance"]["dist"] == 0.1
    finally:
        kg.close()


def test_neighbor_lookups_start_from_the_given_nodes(tmp_path):
    """Starting from the edge table reads all of it: seconds on a large library."""
    store = _fan_in(tmp_path)
    asked: list[str] = []
    store.con.set_trace_callback(asked.append)
    ids = list(store.expand(["a"], hop=1))
    store.edges_within(set(ids))
    store.con.set_trace_callback(None)
    joins = [sql for sql in asked if "JOIN" in sql]
    assert len(joins) == 2
    for sql in joins:
        plan = [row[3] for row in store.con.execute(f"EXPLAIN QUERY PLAN {sql}")]
        edges = [step for step in plan if " e " in step]
        assert edges and all("src=?" in s or "dst=?" in s for s in edges), plan


def test_edges_within_returns_edges_in_a_fixed_order(tmp_path):
    """A set's order changes from run to run; the result must not."""
    store = GraphStore(tmp_path / "line.sqlite")
    ids = [f"n{i}" for i in range(30)]
    edges = [DocEdge(src=a, rel="NEXT", dst=b) for a, b in zip(ids, ids[1:])]
    store.write([_node(n) for n in ids], edges, wipe=True)
    srcs = [e["src"] for e in store.edges_within(set(ids))]
    assert srcs == sorted(srcs)
