# Release Notes -- v0.33.0

> Released: 2026-12-27

Keyword search can now look inside a chosen set of chunks. A program that
limits a search, for example to the diary entries of one month, no longer
loses its keyword matches when the exact phrase occurs only somewhere else.

## What changed

**Search inside a set of chunks.** `GraphStore.search_lexical()` takes
`node_ids`, a set of chunk IDs of any size. DocKG looks for the exact phrase
first and falls back to any of its words when the phrase is not found. A
caller that filtered the results afterward could lose everything: the phrase
was found, but only outside its set, so the fallback never ran. The set now
applies first. On a journal of 3,803 chunks, a phrase searched in a window of
380 went from no keyword matches to 36.

**The plugin installs in Codex.** The `dockg` plugin, with its MCP server and
skill, installs in Codex from the same `flux-frontiers` marketplace as in
Claude Code.

## Upgrading

Upgrade with `uv tool install doc-kg` or `pip install -U doc-kg`. No index
needs a rebuild, and searches that do not pass `node_ids` return what they did
before. This version requires `kgmodule-utils` 0.40.0 or later.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
