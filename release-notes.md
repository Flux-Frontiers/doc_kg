# Release Notes -- v0.32.0

> Released: 2026-12-19

DocKG now ships as a Claude Code plugin. Installing it from the
`flux-frontiers` marketplace gives Claude Code the `dockg` MCP server and
the DocKG skill in one step, with no `.mcp.json` to edit. The plugin runs
the globally installed `dockg` tool and never installs Python itself.

## What changed

**The plugin.** `plugin/` holds the plugin's manifest, its MCP config, a
small wrapper that starts the global `dockg` (and refuses a project
virtualenv's copy), the `dockg` skill, and a reference of the five MCP
tools. Everything but the skill is generated from the live server by
`dockg mcp --write-plugin plugin`, and a test fails when the committed
files drift from what the server would generate, so the plugin always
matches the tools it serves.

**Dependencies.** doc-kg now requires kgmodule-utils 0.37.0 or later,
which provides the plugin generator. The lock was refreshed to current
releases.

## Upgrading

Install or upgrade the tool globally with `uv tool install doc-kg`, then
in Claude Code:

```
/plugin marketplace add Flux-Frontiers/KGRAG
/plugin install dockg@flux-frontiers
```

Turn on auto-update for the marketplace in `/plugin`. If a project's
`.mcp.json` also defines a `dockg` server, remove that entry, or Claude
Code starts the server twice. Existing graphs need no rebuild.

---

_Full changelog: [CHANGELOG.md](CHANGELOG.md)_
