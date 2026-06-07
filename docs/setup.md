# Setup

## 1. System dependency: ripgrep

```
apt install ripgrep      # Debian/Ubuntu  (dnf/pacman/brew elsewhere)
rg --version             # confirm it's on PATH
```

If `rg` isn't on PATH, point `SCOUT_RG` at the binary instead.

## 2. Virtualenv + Python deps

```
cd /path/to/scout       # wherever you cloned it
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
```

Only `mcp` is installed; everything else is the standard library. Python 3.10+.

## 3. Register the MCP server

### Claude Code

```
claude mcp add scout /path/to/scout/.venv/bin/python /path/to/scout/scout_mcp.py
```

or merge the `mcp-config.json` block into your settings (fix the paths). To
confine the agent to one directory, set `SCOUT_ROOT` in the server's `env`.

### opencode

```json
{
  "mcp": {
    "scout": {
      "type": "local",
      "command": ["/path/to/scout/.venv/bin/python", "/path/to/scout/scout_mcp.py"],
      "environment": { "SCOUT_ROOT": "/data/the/tree/to/search" }
    }
  }
}
```

## 4. Smoke test (no MCP client needed)

The backend is plain stdlib + ripgrep, so you can exercise it directly:

```
.venv/bin/python -c "import backend, json; print(json.dumps(backend.overview('.'), indent=2))"
.venv/bin/python -c "import backend, json; print(json.dumps(backend.rank_files(['def','import'], '.'), indent=2))"
```

Then confirm the server itself imports:

```
.venv/bin/python -c "import scout_mcp; print('ok', [t for t in scout_mcp.mcp._tool_manager._tools])"
```

## Typical agent flow

1. `overview(path)` — size up the tree, see which extensions dominate.
2. `rank_files(keywords=[...], path)` — surface the files most associated with
   your keywords.
3. `search(pattern, path=<a top file or the tree>, context=2)` — locate exact
   lines.
4. `read_lines(path, start, end)` — read around a hit.
