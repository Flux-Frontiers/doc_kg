# DocKG — Installation Guide

## Requirements

- Python ≥ 3.12, < 3.14
- `uv` (or `pipx`) for the tool install; `pip` or `poetry` for library use

---

## Quick install

```bash
uv tool install doc-kg            # or: pipx install doc-kg
```

That's the recommended path for most users: `dockg` is a command you run
against a corpus, so install it once, globally. The Claude Code plugin and
the MCP configs below run this copy. The core runtime includes the graph
store, vector index, chunker, CLI, and MCP server. After a new release,
upgrade with `uv tool upgrade doc-kg`.

To import DocKG as a library in your own project, use `pip install doc-kg`.

---

## Install variants

Each extra works with `uv tool install` and with `pip install`:

```bash
# Core only (CLI + MCP, no visualizer)
uv tool install doc-kg

# With Streamlit / PyVis visualizer
uv tool install 'doc-kg[viz]'

# Everything above
uv tool install 'doc-kg[analysis,sqlite-vec,viz]'

# Development (pytest, ruff, ty, pre-commit, pdoc) — Poetry only
poetry install --with dev
```

There is no `doc-kg[dev]` on PyPI. Dev tooling is a Poetry group, not an extra,
so the maintainer toolchain and its repo-reasoned pins stay out of published
wheel metadata.

**Cross-KG siblings** (PyCodeKG, KGRAG, AgentKG) are deliberately *not* declared
as extras of `doc-kg`. Each sibling pins its own `transformers` range, and
declaring them here forces the resolver to reconcile every published sibling's
pin against this one — which deadlocks, since `doc-kg` and `pycode-kg` each
depend on the other. Install whichever you need by hand, after `doc-kg`:

```bash
pip install pycode-kg
pip install 'kg-rag @ git+https://github.com/Flux-Frontiers/KGRAG.git'
```

**AgentKG** is not yet on PyPI — install it separately if needed:

```bash
pip install git+https://github.com/Flux-Frontiers/agent_kg.git
```

---

## Poetry install

```bash
poetry add doc-kg                            # core
poetry add 'doc-kg[viz]'                     # core + visualizer
poetry add 'doc-kg[analysis]'                # core + topic clustering / manifold
poetry add pycode-kg                         # KG integrations, added separately
```

Dev tooling is not available this way — it is a Poetry group of *this* repo, not
an extra of the published package. Clone the repo and run `poetry install --with
dev` (see [Editable install](#editable-install-contributor)).

---

## First-time setup

```bash
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install doc-kg

# Index your corpus
dockg build .

# Run a query
dockg query "your topic"
```

---

## Editable install (contributor)

```bash
git clone https://github.com/Flux-Frontiers/doc_kg.git
cd doc_kg
poetry install --extras "analysis viz" --with dev
poetry run pre-commit install
poetry run pytest
```

Dev setups are Poetry-only across the KG fleet — there is no `pip install -e
'.[dev]'` path, because the toolchain is a Poetry group rather than a published
extra. The `pycodekg` CLI that `.mcp.json` and the release workflow invoke is
not a dependency of this repo at all: it is a tool installed once, globally
(`uv tool install pycode-kg`), and resolved from `PATH`. The same is true of
`dockg` itself when another repo runs it.

---

## MCP server setup

Start the server:

```bash
dockg-mcp --repo /path/to/your/corpus
```

### Claude Code plugin

In Claude Code, the `dockg` plugin replaces the `.mcp.json` entry below. It
starts the server for the open project and adds the `dockg` skill.

1. Install the tool globally. The plugin runs it and never installs Python:

   ```bash
   uv tool install doc-kg
   ```

2. Add the fleet marketplace and install the plugin:

   ```
   /plugin marketplace add Flux-Frontiers/KGRAG
   /plugin install dockg@flux-frontiers
   ```

3. In `/plugin`, turn on auto-update for the `flux-frontiers` marketplace.

Under the plugin, tools are named `mcp__plugin_dockg_dockg__<tool>` and the
skill `dockg:dockg`. Remove any `dockg` entry from the project's
`.mcp.json`, or Claude Code starts the server twice. In a folder with no
graph, the server starts and each tool call returns an error until you run
`dockg build`.

### Codex plugin

The same plugin installs in Codex. Install the tool globally as above, then:

```bash
codex plugin marketplace add Flux-Frontiers/KGRAG
codex plugin add dockg@flux-frontiers
```

Remove any `[mcp_servers.dockg]` entry from `.codex/config.toml`: it takes
precedence over the plugin's server. The plugin forwards `DOCKG_REPO`,
`KG_EMBED_DEVICE` and `KGRAG_MODEL_DIR` from your environment.

### Regenerating the plugin

To regenerate the plugin's files after changing a tool, run
`dockg mcp --write-plugin plugin` from the repo root;
`tests/test_plugin.py` fails until you do.

### Claude Code / Kilo Code

Add to `.mcp.json` in your project root:

```json
{
  "mcpServers": {
    "dockg": {
      "command": "dockg-mcp",
      "args": ["--repo", "."]
    }
  }
}
```

### Claude Desktop

Add to `~/Library/Application Support/Claude/claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "dockg": {
      "command": "dockg-mcp",
      "args": ["--repo", "/path/to/your/corpus"]
    }
  }
}
```

### GitHub Copilot (VS Code)

Add to `.vscode/mcp.json`:

```json
{
  "servers": {
    "dockg": {
      "type": "stdio",
      "command": "dockg-mcp",
      "args": ["--repo", "."]
    }
  }
}
```

### Cline

Add to Cline's MCP settings with the same `stdio` transport and `dockg-mcp` command.

---

## Pre-commit hooks

DocKG ships a pre-commit hook that rebuilds the graph on every commit so the index stays current:

```bash
pre-commit install
```

The hook configuration is in `.pre-commit-config.yaml`. To rebuild manually:

```bash
dockg build .
```

---

## Offline model cache

The sentence-transformer (`BAAI/bge-small-en-v1.5`) is downloaded once and cached. To pre-cache it for offline use:

```bash
dockg download-model
```

Override the cache location with the `KGRAG_MODEL_DIR` environment variable.

---

## Troubleshooting

**`dockg: command not found`** — activate your virtual environment or use `python -m doc_kg`.

**Slow first build** — the model downloads on first run (~90 MB). Subsequent builds use the local cache.

**A corpus still has a `.dockg/lancedb` directory** — LanceDB support, including `dockg convert-index`, was removed in 0.29.0. The vector index is derived from the graph, so rebuild it and delete the old directory:

```bash
dockg build-index --repo .
rm -rf .dockg/lancedb
```

**Empty query results** — run `dockg build .` first. The graph must be indexed before querying.
