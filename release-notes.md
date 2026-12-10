# Release Notes -- v0.31.0

> Released: 2026-12-10

DocKG 0.31.0 keeps the kg_utils contract, so kg-rag can serve a document
corpus through its generic adapter, and it fixes path-scoped queries, which
have raised an error since 0.29.0. Every contract change is an addition: the
keys and scores a caller reads today are unchanged.

## What changed

**A query scoped to a path prefix runs again.** Since 0.29.0, `query()` and
`pack()` with `source_path_prefixes` raised
`sqlite3.OperationalError: no such function: starts_with`, because the vector
prefilter still called a LanceDB function after sqlite-vec became the only
store. The prefilter now compares the leading characters of `file_path`.
kg-rag skips a KG that raises, so a path-scoped federated query returned
nothing from document and Gutenberg corpora during that time. Scoping by
`node_kinds` alone was never affected.

**Result nodes carry the contract's keys.** Each node has
`relevance.semantic` (the same value as `relevance.score`), `module_path`
(its `file_path`) and `docstring` (the first 200 characters of its text).
Each `pack()` node that has text carries its excerpt as `snippet`, with no
line span. The JSON form and the MCP `query` tool gain only
`relevance.semantic`.

**`min_score` and `analyze()`.** `query()` and `pack()` take `min_score`,
which drops nodes whose `relevance.semantic` is below it.
`DocKG.analyze()` returns the corpus analysis as Markdown and writes no
file.

**A new logo.** The mark is redrawn in Art Techno: a page that holds its own
graph, with the tagline DOCUMENTS AS A GRAPH. The README's images now use
absolute URLs, so they show on PyPI.

**Dependencies.** DocKG requires kgmodule-utils 0.35.0. The lock carries
filelock 4.4.2, which closes 30 security alerts, and sentence-transformers
5.7.0, because kgmodule-utils caps it below 6.

## Upgrading

No rebuild is needed; stores built by 0.30.0 are read as they are. If you
worked around the path-prefix error by filtering results yourself, you can
pass `source_path_prefixes` again.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
