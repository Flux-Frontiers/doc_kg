# Release Notes -- v0.35.0

> Released: 2026-12-28

Search now sees the whole of a long passage, and hadith collections are chunked
one report at a time.

## What changed

**Long passages are embedded whole.** Text used to be cut at 1,024 characters
before it was embedded, so the vector of a longer chunk described only its
opening. About 18% of the chunks in a five-verse King James Bible build were
affected. A longer text is now embedded in overlapping windows, and the window
vectors are pooled into one. Each node still has one vector, and the vector of
a text that fits in one window does not change.

**Hadith collections.** A file whose paragraphs open with a bold citation, such
as `**Bukhari 12**`, is detected automatically and split into one chunk per
report. A report is never cut, and its collection and number are recorded with
the chunk. Lettered, combined and ranged numbers are read too. Detection looks
for a bold capitalized name and a number, so a document built from paragraphs
such as `**Step 1**` is chunked the same way.

**Unchanged snapshots.** With kgmodule-utils 0.41.0 or later, `dockg snapshot
save` writes nothing when the metrics match the last snapshot, and says so.

## Upgrading

Upgrade with `uv tool upgrade doc-kg` or `pip install -U doc-kg`. Rebuild an
index in full if its corpus has chunks over 1,024 characters or is a hadith
collection; an incremental update keeps the old vectors. Other indexes need
nothing.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
