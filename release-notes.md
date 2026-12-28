# Release Notes -- v0.35.0

> Released: 2026-12-28

A search can now find a passage by any part of its text. Until this release
only the first 1,024 characters of a passage were embedded, so the end of a
long one could not be matched by meaning. Hadith collections also get a
chunker of their own, which keeps each report whole.

## What changed

**The whole text is embedded.** A longer text is now embedded in overlapping
windows of 1,024 characters, and the window vectors are pooled into one vector
for the node. In a five-verse King James Bible build, about 18% of the chunks
were long enough to be cut before. A text that fits in one window gets the
same vector as before.

**One chunk per hadith.** `HadithChunker` makes each report one chunk, whatever
its length, and records the collection and report number as the chunk's
address. A document whose paragraphs open with a bold citation such as
`**Bukhari 12**` is detected automatically, and `--chunk-strategy hadith`
forces it. Citations may carry a lettered number (`402b`), several numbers
(`272, 273`) or a run (`5709-5712`).

**Unchanged snapshots are skipped.** With kgmodule-utils 0.41, `dockg snapshot
save` does not write a new snapshot when nothing changed. It now says so
instead of printing a path.

## Upgrading

Upgrade with `uv tool upgrade doc-kg` or `pip install -U doc-kg`. Existing
indexes keep working. If a corpus has passages over 1,024 characters, rebuild
its index in full with `dockg build` to get the new vectors. A hadith
collection also needs a full rebuild to be chunked by report.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
