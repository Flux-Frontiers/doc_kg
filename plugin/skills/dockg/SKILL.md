---
name: dockg
description: Expert knowledge for installing, configuring, and using DocKG — a hybrid semantic + structural knowledge graph for document corpora (.md and .txt files). Use this skill when the user asks about: setting up DocKG in a project, adding doc-kg as a Poetry dependency, building the SQLite or sqlite-vec knowledge graph from documents, running the multipass analysis pipeline (dockg pipeline run/embed/manifold), configuring .mcp.json for Claude Code or Kilo Code, configuring .vscode/mcp.json for GitHub Copilot, configuring claude_desktop_config.json for Claude Desktop, using the dockg CLI (dockg build, dockg build-graph, dockg build-index, dockg query, dockg pack, dockg analyze, dockg semantic-analyze, dockg pipeline, dockg viz, dockg mcp, dockg snapshot), using the stats / query / pack / get_node / neighbors MCP tools, or troubleshooting DocKG errors.
---

# DocKG Skill

> **Use DocKG first — before grep, file reads, or text search.**
>
> Text search finds strings. DocKG understands documents. It knows which sections contain which chunks, how topics and entities cross-reference across files, and surfaces the most semantically relevant excerpts in a single query. One `pack` call replaces five rounds of search-and-read and gives the agent real structural insight into the corpus — not just keyword matches.

DocKG indexes `.md` and `.txt` document corpora into a hybrid knowledge graph (SQLite + sqlite-vec) and exposes it as MCP tools for AI agents. It also provides a **multipass analysis pipeline** (diary_kg-style) for deep NLP transformation with diversity sampling, hybrid topic classification, corpus embedding, and manifold analysis.

## Installation (Poetry)

```bash
# Core runtime — includes the CLI and the MCP server
poetry add doc-kg
```

Adds to `pyproject.toml`:
```toml
doc-kg = "^0.35.0"
```

There is no `[mcp]` extra: the `mcp` package is a core dependency, so
`dockg mcp` works off a plain install.

## Build the Knowledge Graph

DocKG uses a **single build command** that runs corpus parsing, SQLite persistence, and sqlite-vec vector indexing in one step:

```bash
# Full rebuild from scratch (default — wipes existing data)
dockg build docs

# Build from an absolute path
dockg build /absolute/path/to/corpus

# Incremental update — keep existing graph, upsert new/changed files only
dockg build docs --update
```

**Default is a full wipe-and-rebuild.** Add `--update` to preserve existing data and only process changes.

### Granular build steps (advanced)

For large corpora you can run steps independently:

```bash
# Step 1 — parse corpus and write SQLite graph (full rebuild by default)
dockg build-graph docs

# Step 1 incremental — keep existing SQLite, upsert changes
dockg build-graph docs --update

# Step 2 — build the vector index from existing SQLite (full rebuild by default)
dockg build-index

# Step 2 incremental — keep existing vectors, upsert changes
dockg build-index --update
```

### Excluding directories

**Via `pyproject.toml` (persistent — recommended):**
```toml
[tool.dockg]
exclude = ["archive", "vendor", "generated"]
```

**Via CLI flags (per-command override):**
```bash
dockg build docs --exclude-dir archive --exclude-dir vendor
```

Both are additive — CLI flags extend `pyproject.toml` excludes. Excluded names are matched at every depth.

> **Why exclude matters:** Test directories, vendored docs, and archive folders pollute the graph with irrelevant nodes and degrade semantic retrieval accuracy. Always exclude non-canonical content.

## Rebuilding After Content Changes

The knowledge graph is a snapshot of the corpus at build time. It does **not** update automatically.

| Change | Action |
|---|---|
| Added / deleted documents | Full rebuild (plain `dockg build`) |
| Large content updates across many files | Full rebuild (plain `dockg build`) |
| Minor edits within existing documents | `dockg build --update` is usually sufficient |
| New file added | `dockg build --update` is sufficient |

> **Why full rebuild matters:** Deleted or renamed documents remain as phantom entries in `--update` mode. The default full rebuild clears orphan nodes from both the graph and the vector index automatically.

## Additional CLI Commands

| Command | Purpose |
|---|---|
| `dockg build-index` | Rebuild the vector index from existing SQLite (wipes by default; use `--update` to keep) |
| `dockg build-index --no-similar` | Skip SIMILAR_TO edge discovery |
| `dockg build-index --encode-batch N` | Embedding batch size (default: 1024; lower to reduce RAM on large corpora) |
| `dockg query <QUERY>` | Hybrid semantic + graph query, prints ranked result summary |
| `dockg pack <QUERY>` | Hybrid query + text excerpt pack, outputs Markdown or JSON |
| `dockg analyze` | Structural analysis — metrics, coverage, hotspots, orphaned nodes |
| `dockg semantic-analyze` | Semantic analysis — themes, entities, language metrics, cohesion |
| `dockg viz` | Launch Streamlit graph visualizer (PyVis network) |
| `dockg snapshot save <version>` | Capture metrics snapshot (commit, branch, version) |
| `dockg snapshot list` | List all snapshots in reverse chronological order |
| `dockg snapshot show <commit>` | Full details for a single snapshot |
| `dockg snapshot diff <a> <b>` | Compare two snapshots side-by-side |
| `dockg mcp` | Start the MCP server (stdio transport) |

## Verse Corpus Ingestion (KJV Bible, Quran, Sacred Texts)

DocKG auto-detects `chapter:verse`-structured files and uses `VerseChunker` automatically.

### 5-Phase Workflow

```bash
# Phase 1 — discover topics from corpus (K-means on embeddings)
dockg pipeline discover-topics --repo /path/to/corpus --n-clusters 16

# Phase 2 — review/rename cluster labels in discovered_topics.yaml

# Phase 3 — build graph with embedding-based topic assignment (~100% coverage)
dockg build-graph /path/to/corpus \
    --chunk-strategy verse \
    --kmeans-model /path/to/corpus/discovered_topics.kmeans.joblib

# Phase 4 — build the vector index (wipes by default)
dockg build-index --repo /path/to/corpus

# Phase 5 — query
dockg pack "covenant and sacrifice"
```

### Key Options

| Option | Purpose |
|---|---|
| `--chunk-strategy verse` | Force verse chunker (auto-detected by default) |
| `--kmeans-model FILE` | Use embedding-based topic assignment (~100% coverage vs ~7% keyword) |
| `--topics-file FILE` | Use keyword-based YAML topic catalog |
| `--n-clusters N` | Number of K-means topic clusters (default: 16) |

### Verse Chunk Metadata

Verse chunks carry five extra fields: `content_type="verse"`, `book`, `chapter`, `verse_start`, `verse_end`.

## Hadith Collections

A document whose paragraphs open with a bold citation, such as `**Bukhari 12**`,
is detected automatically and chunked one report per chunk, never split.
`--chunk-strategy hadith` forces it. Each chunk carries
`content_type="hadith"`, `book` (the collection), `verse_start` and `verse_end`
(the report number, or the first and last of a combined citation).

## Large Corpus Tips (>100K nodes)

For very large corpora, tune `build-index` to avoid OOM:

```bash
# Reduce encode batch size if embedding OOMs (default: 1024)
dockg build-index --encode-batch 256

# Skip SIMILAR_TO on first pass, add later
dockg build-index --no-similar
```

The indexer streams nodes from SQLite in `--encode-batch` pages — it never loads the full node list into RAM.

## Multipass Analysis Pipeline

DocKG includes a diary_kg-style multipass analysis pipeline for deep NLP transformation. This is complementary to the core build — use it for corpus-level analysis, embedding quality evaluation, and structured provenance tracking.

### Pipeline Commands

| Command | Purpose |
|---|---|
| `dockg pipeline run` | 5-phase analysis: sampling → chunking → classification → memory → output |
| `dockg pipeline embed` | Multi-process corpus embedding (BAAI/bge-small-en-v1.5, 384-d) |
| `dockg pipeline manifold` | Intrinsic dimensionality, PCA elbow, MRL truncation quality |
| `dockg pipeline discover-topics` | K-means topic discovery — writes YAML catalog + `.kmeans.joblib` model |

### The 5 Phases

1. **Diversity Sampling** — NLP feature extraction, K-means clustering, representative batch selection
2. **Sentence-Group Chunking** — N sentences per chunk (default: 4), natural boundaries, fast
3. **Hybrid Topic Classification** — supervised keyword matching (primary) + unsupervised K-means (fallback)
4. **Memory Creation** — `EntryChunk` objects with full source provenance, confidence scores, entities
5. **Structured Output** — pipe-delimited `.psv` with run parameters, source tracking, statistics

### Quick Start

```bash
# Run full pipeline on a corpus (samples 20 docs by default)
dockg pipeline run --repo docs --batch 20 --strategy sentence_group

# Embed full corpus for manifold analysis
dockg pipeline embed --repo docs --workers 4

# Analyze embedding geometry
dockg pipeline manifold
```

### Key Options

| Option | Default | Purpose |
|---|---|---|
| `--strategy` | `sentence_group` | Chunking strategy (`sentence_group` or `semantic`) |
| `--sentences` | `4` | Sentences per chunk (sentence_group strategy) |
| `--batch` | `20` | Documents to sample per run |
| `--sampling` | `diversity` | Sampling strategy (`diversity`, `random`, `temporal`) |
| `--n-clusters` | `8` | K-means clusters for diversity sampling and topic fallback |
| `--supervised-threshold` | `0.3` | Min confidence to accept supervised classification |
| `--topics-file` | built-in | Custom topic catalog (YAML/JSON) |
| `--model` | `BAAI/bge-small-en-v1.5` | Embedding model for pipeline |

### Pipeline Output

Output files are written to `.dockg/pipeline/`:
- `PipelineRun_<id>_<timestamp>.psv` — pipe-delimited analysis results
- `embeddings.json` — corpus embedding cache (from `pipeline embed`)

### Embedding Models

| Pipeline | Model | Dims | Notes |
|---|---|---|---|
| Core build (`dockg build`) | `BAAI/bge-small-en-v1.5` | 384 | Default; fast, general-text, SIMILAR_TO discovery |
| Multipass (`dockg pipeline`) | `BAAI/bge-small-en-v1.5` | 384 | Asymmetric retrieval with `search_document:` prefix, matches diary_kg |

## Configure Claude Code / Kilo Code (.mcp.json)

Both Claude Code and Kilo Code read per-repo config from `.mcp.json` in the project root.

```json
{
  "mcpServers": {
    "dockg": {
      "command": "dockg",
      "args": [
        "mcp",
        "--repo",   "/absolute/path/to/repo"
      ]
    }
  }
}
```

Always use **absolute paths**. Merge into existing `mcpServers` — don't overwrite other entries.

> ⚠️ Do NOT add `dockg` to any global settings file — use per-repo `.mcp.json` only.

## Configure GitHub Copilot (.vscode/mcp.json)

GitHub Copilot requires `"servers"` key and `"type": "stdio"`:

```json
{
  "servers": {
    "dockg": {
      "type": "stdio",
      "command": "dockg",
      "args": [
        "mcp",
        "--repo",    "/absolute/path/to/repo"
      ]
    }
  }
}
```

VS Code will prompt you to **Trust** the server on first use.

## Configure Claude Desktop (claude_desktop_config.json)

Claude Desktop has no Poetry on PATH — use the absolute venv binary:

```bash
poetry env info --path
# → /path/to/venv
# binary: /path/to/venv/bin/dockg
```

Config path: `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS)

```json
{
  "mcpServers": {
    "dockg": {
      "command": "/path/to/venv/bin/dockg",
      "args": [
        "mcp",
        "--repo",    "/abs/path"
      ]
    }
  }
}
```

## MCP Tools

| Tool | When to use |
|---|---|
| `stats()` | First call — understand corpus size, node/edge breakdown |
| `query(q)` | Structural exploration — find relevant nodes and relationships |
| `pack(q)` | Read actual document text (prefer over `query`) |
| `get_node(node_id)` | Fetch one node by its stable ID — metadata, title, file path |
| `neighbors(node_id)` | Walk the structure — a section's chunks, a chunk's NEXT / SIMILAR_TO neighbours; graph only, no model |

These are the fleet's canonical names, the same on every KG server. `rels` is a
list (`["HAS_TOPIC", "SIMILAR_TO"]`). `dockg mcp --manifest` prints the live list.

## Node & Edge Reference

### Node kinds

| Kind | ID prefix | Description |
|---|---|---|
| `document` | `doc:<file_path>` | Top-level document (one per file) |
| `section` | `sec:<file_path>:<heading-slug>` | Markdown heading block |
| `chunk` | `chunk:<file_path>:<index:04d>` | Text fragment (≈512 chars, overlapping) |
| `topic` | `topic:<slug>` | Inferred topic category (e.g. `topic:architecture`) |
| `entity` | `entity:<slug>` | Named entity extracted from chunk text |
| `keyword` | `keyword:<slug>` | Significant keyword extracted from chunk text |

### Edge types

| Relation | Direction | Meaning |
|---|---|---|
| `CONTAINS` | document → section → chunk | Structural containment hierarchy |
| `NEXT` | chunk → chunk | Sequential adjacency (reading order) |
| `REFERENCES` | chunk → document/section | Cross-document citation or link |
| `SIMILAR_TO` | chunk → chunk | High cosine similarity (≥0.85 by default) |
| `HAS_TOPIC` | chunk → topic | Topic classification edge |
| `MENTIONS_ENTITY` | chunk → entity | Named entity mention |
| `HAS_KEYWORD` | chunk → keyword | Keyword occurrence |
| `CO_OCCURS_WITH` | topic/entity/keyword → topic/entity/keyword | Co-occurrence within a chunk window |

## Query Strategy Guide

### Choosing `k` and `hop`

| Goal | Settings |
|---|---|
| Narrow, precise lookup | `k=4, hop=0` |
| Standard exploration | `k=8, hop=1` (default) |
| Broad topic sweep | `k=12, hop=2` |
| Follow document structure | `k=8, hop=1, rels=["CONTAINS", "NEXT"]` |
| Trace topics and entities | `k=8, hop=2, rels=["HAS_TOPIC", "MENTIONS_ENTITY"]` |
| Find semantically similar chunks | `k=6, hop=1, rels=["SIMILAR_TO"]` |

### Choosing `rels`

| Relation | When to include |
|---|---|
| `CONTAINS` | Always — keeps structural context (document → section → chunk) |
| `NEXT` | When you need adjacent context (reading order) |
| `REFERENCES` | When tracing cross-document links |
| `SIMILAR_TO` | When you want semantically related chunks across files |
| `HAS_TOPIC` | When exploring by topic category |
| `MENTIONS_ENTITY` | When tracing named entities across documents |
| `HAS_KEYWORD` | When doing keyword-centric searches |
| `CO_OCCURS_WITH` | When finding concept clusters |

### Typical session workflow

```
1. stats()                                                 → orientation: corpus size and shape
2. query("authentication flow", k=8, hop=1)                → find relevant nodes
3. pack("JWT token validation", k=6, hop=1)                → read actual document text
4. pack("error handling", k=4, hop=2, rels=["SIMILAR_TO"]) → related chunks across files
5. get_node("doc:docs/auth.md")                            → single node metadata
6. query("topic overview", rels=["HAS_TOPIC"], hop=2)      → topic-centric traversal
```

### Common query patterns

| Goal | Query |
|---|---|
| "What does this corpus say about X?" | `pack("X concept")` |
| "Find all documents about topic T" | `query("T", rels=["HAS_TOPIC"])` |
| "What chunks mention entity E?" | `query("E", rels=["MENTIONS_ENTITY"])` |
| "Find chunks similar to this one" | `query("concept", rels=["SIMILAR_TO"])` |
| "Show the structure of a document" | `query("doc name", rels=["CONTAINS"], hop=2)` |
| "Find cross-references between docs" | `query("topic", rels=["REFERENCES"])` |
| "Get adjacent context around a chunk" | `query("chunk text", rels=["CONTAINS", "NEXT"])` |

## Key Defaults

- `k=8, hop=1`, `rels` omitted = every relation above
- `max_chars=2000` (pack), `max_nodes=15` (pack), `max_nodes=25` (query)
- Embedding model (all pipelines): `BAAI/bge-small-en-v1.5` (384-d)
- Storage: `.dockg/graph.sqlite` (SQLite) + `.dockg/vectors.sqlite` (sqlite-vec)
- Pipeline output: `.dockg/pipeline/` (`.psv` runs, `embeddings.json` cache)
- Feature cache: `.dockg/cache/` (pickle, per-file with SHA-256 invalidation)
- Transport: `stdio` (Claude Code/Desktop), `streamable-http` (HTTP clients)

## .gitignore Setup

```gitignore
.dockg/
```

The `.dockg/` directory holds the SQLite graph, sqlite-vec vector index, snapshots, pipeline outputs, feature caches, and embedding caches. All are local reproducible artifacts. Add this to `.gitignore` when installing DocKG in a new repo.

## Offline Setup

To pre-download the embedding model for air-gapped or CI environments:

```bash
dockg build docs  # model is cached on first run
```

Set `DOCKG_MODEL_DIR` to cache elsewhere:
```bash
export DOCKG_MODEL_DIR=/path/to/shared/models
```

## Troubleshooting

| Error | Fix |
|---|---|
| `no graph at ...` | Run `dockg build <corpus_root>` first |
| `no such option: --vectors-path` | Rename it `--vectors` in the MCP config (0.29.0) |
| `mcp package not found` | `poetry install` — `mcp` is a core dependency, no extra needed |
| No tools visible in MCP client | Use absolute paths in config; restart the client |
| Empty query results | Run `dockg build <corpus_root>` (full rebuild, no flags needed) |
| Wrong corpus queried | Verify `--repo` points to the intended repo; artifacts default to its `.dockg/` |
| Stale nodes after deleting files | Run `dockg build` without `--update` — default is a full wipe-and-rebuild |

## Full Reference

Both are in the doc_kg repo (`~/repos/doc_kg`, https://github.com/Flux-Frontiers/doc_kg).

See `references/tools.md` in this skill for every MCP tool and its parameters, generated from the server.
See `docs/MCP.md` for complete MCP config templates and tool semantics.
See `docs/ingestion.md` for the complete ingestion architecture (core build + multipass pipeline).
