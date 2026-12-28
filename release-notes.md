# Release Notes -- v0.34.0

> Released: 2026-12-28

A program that builds an index can now say which kinds of node get a vector.
A corpus that only ever searches passages no longer has to embed and store
vectors for its topics, entities and keywords.

## What changed

**Choose the kinds to embed.** `DocKG(index_kinds=...)` takes the node kinds
to embed, for example `("chunk", "section")`. Embedding, the index build and
the prune after an update all use the same list. Without the argument every
kind is embedded, as before. The `dockg` commands already had `--index-kind`;
this gives a program that calls `DocKG` directly the same choice.

On a store built for the Pepys diary, embedding chunks only cut the vectors
from 58,774 to 24,379 and the file from 100 MB to 41 MB. A search that filters
by kind returned the same results from both stores.

A search with no kind filter is different on a store built this way. It can
no longer start from a topic, entity or keyword, so it starts from passages
only and returns different results. Leave the argument out if you rely on
that.

## Upgrading

Upgrade with `uv tool upgrade doc-kg` or `pip install -U doc-kg`. Nothing
changes unless you pass `index_kinds`. No index needs a rebuild.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
