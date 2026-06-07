#!/usr/bin/env python3
"""scout — an MCP server for fast, agent-driven search over large file trees.

Backed entirely by ripgrep. The point is triage: you're dropped into a big,
unfamiliar directory and you don't know where the interesting things are. You
have keywords you *think* are nearby. scout lets an agent go broad-to-narrow:

    1. overview(path)                  — how big is this, what's in it
    2. rank_files(keywords, path)      — which files contain the most of my words
    3. search(pattern, top_file)       — find the exact lines in those files
    4. read_lines(path, start, end)    — pull surrounding context to read

Every tool returns compact JSON and caps its own output so a broad query can't
flood the model's context. ripgrep respects .gitignore and skips binaries, so
results stay signal-heavy by default.

Stateless and self-contained: the only dependencies are the `mcp` pip package
and the `rg` binary (apt install ripgrep).
"""
from __future__ import annotations

import json
from typing import Optional

from mcp.server.fastmcp import FastMCP

import backend
from backend import ScoutError

mcp = FastMCP("scout")


def _json(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2)


def _guard(fn, *a, **k) -> str:
    try:
        return _json(fn(*a, **k))
    except ScoutError as e:
        return _json({"error": str(e)})


# -- orientation ---------------------------------------------------------------

@mcp.tool()
def overview(path: str = ".", hidden: bool = False, no_ignore: bool = False,
             top: int = 25) -> str:
    """Summarize an unknown directory tree: total file count and the top file
    extensions (respecting .gitignore). Run this first to size up the data and
    decide which file types to target. `hidden`/`no_ignore` widen the scope.
    """
    return _guard(backend.overview, path, hidden=hidden, no_ignore=no_ignore, top=top)


@mcp.tool()
def find_files(path: str = ".", name: Optional[str] = None,
               globs: Optional[list] = None, file_types: Optional[list] = None,
               hidden: bool = False, no_ignore: bool = False,
               max_files: Optional[int] = None) -> str:
    """List files in the tree, optionally filtered by a name glob (e.g.
    "*.log"), extra `globs`, or ripgrep `file_types` (e.g. ["py","md"]). Use to
    locate things by filename rather than content. See list_file_types().
    """
    return _guard(backend.find_files, path, name=name, globs=globs,
                  file_types=file_types, hidden=hidden, no_ignore=no_ignore,
                  max_files=max_files)


@mcp.tool()
def list_file_types() -> str:
    """List the named file-type filters ripgrep knows (the values usable in the
    `file_types` argument of other tools), with their globs."""
    return _guard(backend.file_types)


# -- the headline: narrow down by keywords -------------------------------------

@mcp.tool()
def rank_files(keywords: list, path: str = ".", fixed: bool = True,
               ignore_case: Optional[bool] = None, word: bool = False,
               hidden: bool = False, no_ignore: bool = False,
               globs: Optional[list] = None, file_types: Optional[list] = None,
               min_keywords: int = 1, max_files: Optional[int] = None) -> str:
    """Rank files by how many of `keywords` they contain — the core triage tool.

    Give it the words you associate with what you're hunting for. Each keyword
    is searched independently, and files are ranked by how many *distinct*
    keywords they hit (then by total hits). The top results are where to look
    first. `fixed=True` (default) treats keywords as literal text; set
    `fixed=False` to treat them as regexes. `min_keywords` filters to files that
    matched at least that many. Returns per-file the matched keywords and counts.
    """
    return _guard(backend.rank_files, keywords, path, fixed=fixed,
                  ignore_case=ignore_case, word=word, hidden=hidden,
                  no_ignore=no_ignore, globs=globs, file_types=file_types,
                  min_keywords=min_keywords, max_files=max_files)


# -- content search ------------------------------------------------------------

@mcp.tool()
def search(pattern: str, path: str = ".", fixed: bool = False,
           ignore_case: Optional[bool] = None, word: bool = False,
           hidden: bool = False, no_ignore: bool = False,
           globs: Optional[list] = None, file_types: Optional[list] = None,
           follow: bool = False, multiline: bool = False,
           max_count: Optional[int] = None, context: int = 0,
           max_results: Optional[int] = None) -> str:
    """Search file contents for a regex (or literal text with `fixed=True`) and
    return matching lines with path, line number, and column.

    Case is smart by default (lowercase pattern = insensitive); force with
    `ignore_case`. Narrow with `globs` / `file_types`, or point `path` at one of
    the files rank_files surfaced. `context=N` attaches N lines before/after each
    match. `max_count` caps matches per file; `max_results` caps the total
    (output is truncated, never unbounded). For deeper context use read_lines().
    """
    return _guard(backend.search, pattern, path, fixed=fixed,
                  ignore_case=ignore_case, word=word, hidden=hidden,
                  no_ignore=no_ignore, globs=globs, file_types=file_types,
                  follow=follow, multiline=multiline, max_count=max_count,
                  context=context, max_results=max_results)


@mcp.tool()
def list_matching_files(pattern: str, path: str = ".", fixed: bool = False,
                        ignore_case: Optional[bool] = None, word: bool = False,
                        hidden: bool = False, no_ignore: bool = False,
                        globs: Optional[list] = None,
                        file_types: Optional[list] = None,
                        max_files: Optional[int] = None) -> str:
    """Return only the file paths that contain the pattern (no line content).
    The cheapest way to find which files are relevant before searching inside."""
    return _guard(backend.list_matching_files, pattern, path, fixed=fixed,
                  ignore_case=ignore_case, word=word, hidden=hidden,
                  no_ignore=no_ignore, globs=globs, file_types=file_types,
                  max_files=max_files)


@mcp.tool()
def count_matches(pattern: str, path: str = ".", fixed: bool = False,
                  ignore_case: Optional[bool] = None, word: bool = False,
                  hidden: bool = False, no_ignore: bool = False,
                  globs: Optional[list] = None,
                  file_types: Optional[list] = None,
                  max_files: Optional[int] = None) -> str:
    """Per-file count of matching lines for a pattern, ranked high to low. Good
    for finding the files where a term is most concentrated."""
    return _guard(backend.count_matches, pattern, path, fixed=fixed,
                  ignore_case=ignore_case, word=word, hidden=hidden,
                  no_ignore=no_ignore, globs=globs, file_types=file_types,
                  max_files=max_files)


# -- reading -------------------------------------------------------------------

@mcp.tool()
def read_lines(path: str, start: int, end: int) -> str:
    """Return lines [start, end] (1-indexed, inclusive) of a file. Use after
    search() to read the context around an interesting line without loading the
    whole file."""
    return _guard(backend.read_lines, path, start, end)


if __name__ == "__main__":
    mcp.run()
