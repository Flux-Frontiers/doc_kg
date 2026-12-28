"""Tests for whole-text embedding: long node text is windowed and pooled."""

import json

import pytest

from doc_kg.embedder_worker import CorpusEmbedder
from doc_kg.index import (
    INDEX_TEXT_CHARS,
    SemanticIndex,
    _build_index_text,
    _build_index_texts,
    _embed_index_nodes,
    _pool_cache_windows,
    _pool_vectors,
    _text_windows,
)


def _node(text, node_id="c1"):
    return {
        "id": node_id,
        "kind": "chunk",
        "name": "chunk:0001",
        "title": "A Title",
        "file_path": "book.md",
        "text": text,
    }


LONG = " ".join(f"word{i}" for i in range(1200))  # ~8,000 characters


def test_short_text_is_one_window_and_unchanged():
    text = "  A short passage.  "
    assert _text_windows(text) == ["A short passage."]
    assert _build_index_texts(_node(text)) == [
        "KIND: chunk\nTITLE: A Title\nFILE: book.md\nTEXT:\nA short passage."
    ]
    exact = "x" * INDEX_TEXT_CHARS
    assert _text_windows(exact) == [exact]


def test_long_text_is_fully_covered_by_windows():
    windows = _text_windows(LONG)
    assert len(windows) > 5
    assert all(len(w) <= INDEX_TEXT_CHARS for w in windows)
    words = LONG.split()
    seen = {w for window in windows for w in window.split()}
    assert seen == set(words)  # nothing dropped, no word cut in two
    assert windows[0].split()[0] == "word0" and windows[-1].split()[-1] == "word1199"
    # consecutive windows overlap
    assert all(set(a.split()) & set(b.split()) for a, b in zip(windows, windows[1:]))


def test_text_without_spaces_still_terminates():
    windows = _text_windows("y" * (INDEX_TEXT_CHARS * 3 + 7))
    assert "".join(windows) == "y" * (INDEX_TEXT_CHARS * 3 + 7)


def test_every_window_carries_the_header():
    docs = _build_index_texts(_node(LONG))
    assert all(d.startswith("KIND: chunk\nTITLE: A Title\nFILE: book.md\nTEXT:\n") for d in docs)
    assert _build_index_text(_node(LONG)) == docs[0]
    assert _build_index_texts({"kind": "section", "name": "S", "title": "", "file_path": ""}) == [
        "KIND: section\nNAME: S"
    ]


def test_pool_vectors_mean_direction_at_input_scale():
    assert _pool_vectors([[1.0, 0.0]]) == [1.0, 0.0]
    pooled = _pool_vectors([[1.0, 0.0], [0.0, 1.0]])
    assert pooled == pytest.approx([2**-0.5, 2**-0.5])
    assert _pool_vectors([[0.0, 0.0], [0.0, 0.0]]) == [0.0, 0.0]


def test_embed_index_nodes_pools_per_node():
    calls = []

    def embed(texts):
        calls.append(len(texts))
        # direction depends on whether the window mentions the last word
        return [[0.0, 1.0] if "word1199" in t else [1.0, 0.0] for t in texts]

    nodes = [_node("short one", "a"), _node(LONG, "b"), _node("short two", "c")]
    texts, vecs = _embed_index_nodes(embed, nodes)
    assert len(texts) == len(vecs) == 3
    assert calls == [1 + len(_text_windows(LONG)) + 1]
    assert vecs[0] == [1.0, 0.0] and vecs[2] == [1.0, 0.0]
    assert vecs[1][1] > 0.0  # the tail of the long text reached the vector
    assert texts[1] == _build_index_texts(nodes[1])[0]
    assert _embed_index_nodes(embed, []) == ([], [])


def test_pool_cache_windows_merges_rows_by_id(tmp_path):
    path = tmp_path / "embeddings.jsonl"
    rows = [
        {"__meta__": {"version": 1, "model": "m", "dim": 2}},
        {"id": "a", "kind": "chunk", "text": "a0", "vector": [1.0, 0.0]},
        {"id": "b", "kind": "chunk", "text": "b0", "vector": [1.0, 0.0]},
        {"id": "b", "kind": "chunk", "text": "b1", "vector": [0.0, 1.0]},
        {"id": "c", "kind": "chunk", "text": "c0", "vector": [0.0, 1.0]},
    ]
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert _pool_cache_windows(path) == 3
    out = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert "__meta__" in out[0]
    assert [r["id"] for r in out[1:]] == ["a", "b", "c"]
    assert out[2]["text"] == "b0"
    assert out[2]["vector"] == pytest.approx([2**-0.5, 2**-0.5])
    assert out[1]["vector"] == [1.0, 0.0]


def test_json_cache_build_has_one_vector_per_long_node(tmp_path, monkeypatch):
    """The path ``dockg build`` takes: embed to a JSON cache, then index it."""

    class FakeEmbedder:
        model_name = "fake"
        dim = 2

    class FakeStore:
        def iter_nodes(self, *, kinds=None, batch_size=512):
            yield [_node("short one", "a"), _node(LONG, "b"), _node("short two", "c")]

        def query_nodes(self, *, kinds=None):
            return next(self.iter_nodes())

    monkeypatch.setattr(
        CorpusEmbedder,
        "_embed_sequential",
        lambda self, texts: [[0.0, 1.0] if "word1199" in t else [1.0, 0.0] for t in texts],
    )
    index = SemanticIndex(tmp_path / "vectors.sqlite", embedder=FakeEmbedder())
    store = FakeStore()
    path = index.precompute_embeddings(
        store, tmp_path / "embeddings.json", n_workers=1, device="cpu", quiet=True
    )
    cache = CorpusEmbedder.load_cache(path)
    assert [m["id"] for m in cache.metadata] == ["a", "b", "c"]
    assert cache.texts[1] == _build_index_text(_node(LONG))
    assert cache.vectors[1][1] > 0.0  # the tail of the long text reached the vector

    stats = index.build_from_cache(store, path, wipe=True, quiet=True, discover_similar=False)
    assert stats["indexed_rows"] == 3
