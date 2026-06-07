# scout

An MCP server for fast, agent-driven search over large, unfamiliar file trees.
It's a thin wrapper around [ripgrep](https://github.com/BurntSushi/ripgrep): rg
does the searching, scout shapes the input/output for an agent and exposes it
over MCP.

The use case: you're handed a big directory and you don't know where the things
you care about live. You only have *keywords* you think are nearby. scout is
built to go broad-to-narrow:

1. `overview(path)` — how big is it, what file types are in it
2. `rank_files(keywords, path)` — which files contain the most of your keywords
3. `search(pattern, path)` — find the exact lines, in the whole tree or one file
4. `read_lines(path, start, end)` — pull the surrounding context to actually read

Every tool returns compact JSON and caps its own output, so a broad query can't
dump megabytes into a model's context. ripgrep skips binaries and honors
`.gitignore` by default, so results stay signal-heavy.

## Why no index?

ripgrep is fast enough that re-scanning per query is the right default for most
trees — no index to build, keep fresh, or get stale. scout is stateless. If you
later have a huge, mostly-static corpus you query constantly, a trigram index
(zoekt, csearch) is the next step; this is deliberately the simpler, zero-setup
tier.

## Tools

| Tool | Purpose |
|------|---------|
| `overview(path, ...)` | File count + extension histogram. Run first. |
| `rank_files(keywords, path, ...)` | Rank files by how many of your keywords they contain. The core triage tool. |
| `search(pattern, path, ...)` | Regex/literal content search → matching lines (path, line, column, optional context). |
| `list_matching_files(pattern, path, ...)` | Just the paths that contain a pattern. |
| `count_matches(pattern, path, ...)` | Per-file match counts, ranked. |
| `find_files(path, name=, ...)` | List files by name glob / type. |
| `list_file_types()` | The named type filters rg understands (for `file_types`). |
| `read_lines(path, start, end)` | Read a line range of a file (context for a hit). |

Common arguments: `fixed` (literal vs regex), `ignore_case` (default smart-case),
`word`, `globs`, `file_types`, `hidden`, `no_ignore`, `max_results` / `max_files`.

## Dependencies

- `mcp` (pip) — the server framework
- `ripgrep` (system) — `apt install ripgrep`

Nothing else; the rest is the Python standard library.

## Setup

See `setup.md`.

## Configuration

| Variable | Default | Purpose |
|----------|---------|---------|
| `SCOUT_RG` | `rg` on PATH | path to the ripgrep binary |
| `SCOUT_ROOT` | _(unset)_ | confine all paths under this dir (recommended when an agent drives it) |
| `SCOUT_MAX_RESULTS` | `200` | cap on match lines from `search` |
| `SCOUT_MAX_FILES` | `500` | cap on file paths from file tools |
| `SCOUT_MAX_LINE` | `500` | per-line character cap |
| `SCOUT_TIMEOUT` | `60` | per-call wall-clock budget (seconds) |

## Notes

- Set `SCOUT_ROOT` to the directory you're investigating to keep an agent from
  searching or reading outside it.
- `search` streams and stops at `max_results` (`truncated: true` when it does),
  so a pattern matching everything won't hang or blow up memory.

## Layout

```
config.py     limits, rg discovery, root confinement
backend.py    ripgrep wrappers (search / rank / count / read), all stateless
scout_mcp.py  FastMCP server exposing the tools
```
