# Release Notes -- v0.35.1

> Released: 2026-12-29

A document with numbered verses no longer loses the text that has no verse
numbers.

## What changed

**Prologues and unnumbered sections are indexed.** In a verse document, such as
a Bible, text before a section's first `chapter:verse` number was left out of
the index without a warning, and so was a whole section with no verse numbers.
That text is now chunked as prose, with no verse address. Text under 50
characters, such as a subtitle, is still skipped, and so is the front matter
before the first book. In a library of 265 books, the change adds five chunks,
all in the Apocrypha, and leaves every other verse chunk as it was.

## Upgrading

Upgrade with `uv tool upgrade doc-kg` or `pip install -U doc-kg`. To pick up
the missing text, rebuild an index that holds verse documents. Other indexes
need nothing.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
