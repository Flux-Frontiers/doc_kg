"""DocKG against the kg_utils contract, on a real build with a keyword embedder."""

# pylint: disable=redefined-outer-name,missing-function-docstring

from __future__ import annotations

import pytest
from kg_utils.contract import check_constructor, check_methods, check_pack, check_query

from doc_kg import DocKG


class _KeywordEmbedder:
    """One dimension per keyword, plus a constant so no vector is zero."""

    _words = ("whale", "rocket", "song", "fuel")
    dim = len(_words) + 1
    model_name = "keyword-test"

    def embed_texts(self, texts, encode_batch_size: int = 128):
        return [[float(w in t.lower()) for w in self._words] + [0.01] for t in texts]

    def embed_query(self, query: str):
        return self.embed_texts([query])[0]


def _lines(word: str, first: int = 1) -> str:
    return "".join(f"Line {i} of this page mentions the {word} once.\n" for i in range(first, 25))


@pytest.fixture()
def kg(tmp_path, monkeypatch):
    monkeypatch.setattr("doc_kg.kg.make_embedder", lambda *_a, **_k: _KeywordEmbedder())
    # The page opens on both query words and goes on with one, so hits do not all tie.
    whales = "".join(_lines("whale and its song").splitlines(keepends=True)[:8]) + _lines(
        "whale", 9
    )
    (tmp_path / "whales.md").write_text("# Whales\n\n" + whales, encoding="utf-8")
    (tmp_path / "songs.md").write_text("# Songs\n\n" + _lines("song"), encoding="utf-8")
    (tmp_path / "rockets.md").write_text("# Rockets\n\n" + _lines("rocket"), encoding="utf-8")
    built = DocKG(
        tmp_path,
        chunk_strategy="fixed",
        chunk_size=200,
        chunk_overlap=0,
        enable_topics=False,
        enable_entities=False,
        enable_keywords=False,
    )
    built.build(wipe=True, discover_similar=False)
    yield built
    built.close()


def test_constructor_query_and_pack_keep_the_contract(kg):
    assert check_constructor(DocKG) == []
    assert check_methods(DocKG) == []
    assert check_query(kg, "whale song") == []
    assert check_pack(kg, "whale song") == []


def test_query_keeps_score_and_adds_semantic(kg):
    nodes = kg.query("whale song", k=5).nodes
    assert nodes
    for n in nodes:
        assert n["relevance"]["semantic"] == n["relevance"]["score"]
        assert n["module_path"] == n["file_path"]
        assert n["docstring"] == (n.get("text") or n.get("title") or "")[:200]
    # kg-rag reads ``score`` as the hit's similarity, so it is never rescaled:
    # a query no page fully matches has a best score below 1.0.
    partial = kg.query("whale fuel", k=5).nodes
    assert partial and max(n["relevance"]["score"] for n in partial) < 1.0
    for n in partial:
        assert n["relevance"]["score"] == pytest.approx(1 - n["relevance"]["dist"], abs=1e-4)
    scores = {n["relevance"]["semantic"] for n in nodes}
    assert len(scores) > 1
    packed = kg.pack("whale song", k=5, min_score=max(scores)).nodes
    assert packed and all(n["relevance"]["semantic"] >= max(scores) for n in packed)


def test_pack_snippet_is_the_trimmed_excerpt_with_no_lines(kg):
    narrow = kg.pack("whale", k=3, context=0).nodes
    wide = kg.pack("whale", k=3, context=5).nodes
    assert [n["snippet"] for n in narrow] == [n["snippet"] for n in wide]
    chunk = next(n for n in narrow if n["kind"] == "chunk")
    assert chunk["snippet"] == {
        "path": chunk["file_path"],
        "text": chunk["excerpt"].strip(),
        "start": None,
        "end": None,
    }


def test_analyze_reports_markdown_and_writes_nothing(kg, tmp_path):
    before = sorted(p.name for p in tmp_path.rglob("*"))
    report = kg.analyze()
    assert report.startswith("# DocKG Analysis Report")
    assert "whales.md" in report
    assert sorted(p.name for p in tmp_path.rglob("*")) == before


def test_json_form_leaves_out_the_keys_that_repeat_others(kg):
    for result in (kg.query("whale song", k=5), kg.pack("whale song", k=5)):
        assert any("docstring" in n and "module_path" in n for n in result.nodes)
        for n in result.to_dict()["nodes"]:
            assert not {"module_path", "docstring", "snippet"} & set(n)
            assert n["relevance"]["semantic"] == n["relevance"]["score"]


def test_close_releases_the_vector_store(kg):
    """SQLite keeps the ``-wal`` file while any connection to the store is open."""
    wal = kg.vectors_path.with_name(kg.vectors_path.name + "-wal")
    before = [n["id"] for n in kg.query("whale song", k=5).nodes]
    assert wal.exists()
    kg.close()
    assert not wal.exists()
    kg.close()
    assert [n["id"] for n in kg.query("whale song", k=5).nodes] == before


def test_query_and_pack_list_every_match_before_any_neighbor(kg):
    for search in (kg.query, kg.pack):
        matches = {n["id"] for n in search("whale song", k=6, hop=0).nodes}
        nodes = [n["id"] for n in search("whale song", k=6, hop=1, max_nodes=25).nodes]
        assert len(nodes) > len(matches)
        assert set(nodes[: len(matches)]) == matches
