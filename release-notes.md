# Release Notes -- v0.32.1

> Released: 2026-12-21

DocKG no longer drops text for being short. Before this release, any
piece of a document under the chunker's minimum (50 characters, or 30 for
verse) was left out of the index, so it could never be found. Diaries
lost their closing lines, such as Pepys's "So to supper, prayers, and
bed.", and plays lost their one-line exchanges, because each speaker is
a heading of its own.

## What changed

**Short pieces join a neighbor.** A short piece now joins the chunk
before it in the same section. A section whose whole text is short, like
a one-line speech, joins the previous section's last chunk together with
its heading. The first short piece in a document joins the next chunk,
and a document with nothing else is still one chunk. In verse, a short
window of verses joins the one before it in the chapter.

**Chunk counts do not change.** Nothing is added except one chunk for a
document that is shorter than the minimum, which used to have none. On
the measured samples every chunk count stayed the same.

## Measured

Old and new chunker on the same files, with the same embedding model:

| Files | Text kept, before | Text kept, after |
|---|---|---|
| Pepys's diary, 10,900 entry chunks | 96.53% | 99.9996% |
| Evelyn's diary, two volumes | 97.29%, 96.90% | 100%, 100% |
| Boswell's Hebrides journal | 96.81% | 99.995% |
| 11 books: plays, manuals, the Bible, novels | 97.72% | 99.995% |

## Upgrading

Upgrade with `uv tool install doc-kg` or `pip install -U doc-kg`, then
rebuild an index (`dockg build`) to get the text back. An index built
with an earlier version keeps its gaps until it is rebuilt.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
