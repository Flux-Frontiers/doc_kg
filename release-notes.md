# Release Notes -- v0.31.1

> Released: 2026-12-18

DocKG 0.31.1 fixes how graph expansion credits a node that two search
matches share. Such a node is now scored from the closer match, so results
with `hop` > 0 rank neighbors by the best evidence that reached them. Results
at `hop=0` are unchanged.

## What changed

**A node next to two matches is credited to the better one.** `expand` kept
its frontier in node-ID order, so a node reached from two seeds at the same
hop took the lowest-ID seed as its `via_seed`, and `query` and `pack` scored
it by that seed's `dist` even when another seed was closer. `expand` now
walks the seeds in the order given and keeps that order at every hop, and
the `max_frontier` cap drops the weakest seeds' neighbors first. `query` and
`pack` pass the seeds sorted by `dist`, the distance a neighbor inherits.
They do not use the fused rank, because a lexical-only match can rank first
while carrying a deliberately high `dist`. On kgrag_priv's document index,
the hop-1 results scored from a farther seed than necessary went from 2 of
205 to 0 of 208. A caller that passes a set of seeds gets them in sorted ID
order, as before, so its results stay the same in every process. This
matches kgmodule-utils 0.37.0.

**Current dependencies.** The lock tracks kgmodule-utils 0.37.0 and current
releases of the other dependencies. No dependency floor changed.

**The `dockg` skill moved.** The Claude Code skill now lives at
`plugin/skills/dockg/SKILL.md`; `.claude/skills/dockg` is a symlink to it.

## Upgrading

No rebuild is needed: the index format is unchanged. Results with `hop` > 0
can change in order and, under `max_nodes`, in membership. Gutenberg's Swift
export packs and golden query list do not use graph expansion and are
unchanged.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
