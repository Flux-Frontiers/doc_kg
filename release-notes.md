# Release Notes -- v0.36.0

> Released: 2027-01-01

Searches now list every direct match before the neighbors the graph adds, and
run several times faster on a large library.

## What changed

**Matches come first.** `query` and `pack` used to put a match's topics,
entities, keywords and sections ahead of the next match, and those could fill
the whole result. In a small test on a library of 266 books, the right passage
is in the top 10 for 55 of 60 searches, from 10.

**Faster searches on a large graph.** Finding a match's neighbors no longer
reads every link in the graph. On that library, with 4 million links, a search
takes about 0.7 seconds instead of 5.6.

**An empty graph is refused.** In a folder that was never built, or whose build
was interrupted, commands such as `query`, `status` and `analyze` stop with a
message that names the missing graph and says how to build it. They exit with
status 1 and write nothing.

**`close()` closes everything.** `DocKG.close()` left the vector database open,
so a program that opened many stores could run out of open files.

## Upgrading

Upgrade with `uv tool upgrade doc-kg` or `pip install -U doc-kg`. Existing
indexes need no rebuild. Results come back in a different order, and with a
small `max_nodes` you will see more passages and fewer topics and entities.
Requires kgmodule-utils 0.42.0.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
