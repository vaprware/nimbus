"""scout — ripgrep backend.

Thin, stateless wrappers over the `rg` binary. Each function builds an argv,
runs ripgrep, and returns plain JSON-serializable data. No state, no index:
ripgrep is fast enough that re-scanning on every call is the right default, and
it respects .gitignore / skips binaries so you aren't wading through junk.

ripgrep exit codes: 0 = matches found, 1 = no matches (not an error), 2 = real
error. We treat 0/1 as success everywhere.
"""
from __future__ import annotations

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Optional

import config


class ScoutError(Exception):
    pass


# -- helpers -------------------------------------------------------------------

def _rg() -> str:
    if not config.RG:
        raise ScoutError(
            "ripgrep (rg) not found. Install it (e.g. `apt install ripgrep`) "
            "or point SCOUT_RG at the binary."
        )
    return config.RG


def resolve_path(path: Optional[str]) -> str:
    """Expand and resolve a path; enforce SCOUT_ROOT confinement if configured."""
    p = Path(os.path.expanduser(path or ".")).resolve()
    if config.ROOT:
        root = Path(config.ROOT).resolve()
        if p != root and root not in p.parents:
            raise ScoutError(f"path {p} is outside the allowed root {root}")
    return str(p)


def _truncate(s: Optional[str], n: Optional[int] = None) -> Optional[str]:
    if s is None:
        return None
    n = n or config.MAX_LINE
    return s if len(s) <= n else s[:n] + "…[truncated]"


def _flags(fixed, ignore_case, word, hidden, no_ignore, globs, file_types,
           follow, multiline) -> list[str]:
    args: list[str] = []
    if fixed:
        args.append("-F")
    # Case: None -> smart-case (-S), True -> insensitive (-i), False -> sensitive (-s).
    if ignore_case is True:
        args.append("-i")
    elif ignore_case is False:
        args.append("-s")
    else:
        args.append("-S")
    if word:
        args.append("-w")
    if hidden:
        args.append("--hidden")
    if no_ignore:
        args.append("--no-ignore")
    if follow:
        args.append("-L")
    if multiline:
        args += ["-U", "--multiline-dotall"]
    for g in (globs or []):
        args += ["-g", g]
    for t in (file_types or []):
        args += ["-t", t]
    return args


def _run(args: list[str], timeout: Optional[int] = None) -> str:
    """Run rg to completion and return stdout. For bounded outputs only."""
    timeout = timeout or config.TIMEOUT
    try:
        proc = subprocess.run([_rg()] + args, capture_output=True, text=True,
                              timeout=timeout)
    except subprocess.TimeoutExpired:
        raise ScoutError(f"timed out after {timeout}s — narrow the pattern or path")
    if proc.returncode not in (0, 1):
        raise ScoutError(proc.stderr.strip() or f"rg exited {proc.returncode}")
    return proc.stdout


# -- search --------------------------------------------------------------------

def search(pattern: str, path: str = ".", *, fixed: bool = False,
           ignore_case: Optional[bool] = None, word: bool = False,
           hidden: bool = False, no_ignore: bool = False,
           globs: Optional[list] = None, file_types: Optional[list] = None,
           follow: bool = False, multiline: bool = False,
           max_count: Optional[int] = None, context: int = 0,
           max_results: Optional[int] = None) -> dict:
    """Stream matches from ripgrep, stopping once `max_results` is hit so a broad
    query stays bounded in time and memory."""
    max_results = max_results or config.MAX_RESULTS
    target = resolve_path(path)
    args = ["--json"] + _flags(fixed, ignore_case, word, hidden, no_ignore,
                               globs, file_types, follow, multiline)
    if max_count:
        args += ["-m", str(max_count)]
    args += ["--", pattern, target]

    proc = subprocess.Popen([_rg()] + args, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    matches: list[dict] = []
    truncated = timed_out = False
    deadline = time.monotonic() + config.TIMEOUT
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            if time.monotonic() > deadline:
                timed_out = True
                break
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get("type") != "match":
                continue
            d = ev["data"]
            p = d["path"].get("text")
            if p is None:               # non-UTF8 path; skip
                continue
            subs = d.get("submatches", [])
            first = subs[0] if subs else None
            text = d["lines"].get("text")
            matches.append({
                "path": p,
                "line_number": d.get("line_number"),
                "line": _truncate(text.rstrip("\n")) if text else text,
                "match": first["match"].get("text") if first else None,
                "column": (first["start"] + 1) if first else None,
            })
            if len(matches) >= max_results:
                truncated = True
                break
    finally:
        err = _shutdown(proc)

    if not matches and proc.returncode == 2:
        raise ScoutError(err or "rg error")
    if context and matches:
        _attach_context(matches, context)
    return {
        "matches": matches,
        "returned": len(matches),
        "truncated": truncated,
        "timed_out": timed_out,
    }


def _shutdown(proc: subprocess.Popen) -> str:
    """Close out a streamed rg process, returning any stderr."""
    try:
        if proc.stdout:
            proc.stdout.close()
    except OSError:
        pass
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()
    err = ""
    try:
        if proc.stderr:
            err = proc.stderr.read()
            proc.stderr.close()
    except OSError:
        pass
    return err.strip()


# -- file-level triage ---------------------------------------------------------

def list_matching_files(pattern: str, path: str = ".", *, fixed: bool = False,
                        ignore_case: Optional[bool] = None, word: bool = False,
                        hidden: bool = False, no_ignore: bool = False,
                        globs: Optional[list] = None,
                        file_types: Optional[list] = None,
                        max_files: Optional[int] = None) -> dict:
    """Just the file paths that contain the pattern (rg -l). Cheapest triage."""
    max_files = max_files or config.MAX_FILES
    target = resolve_path(path)
    args = ["-l"] + _flags(fixed, ignore_case, word, hidden, no_ignore, globs,
                           file_types, False, False) + ["--", pattern, target]
    out = _run(args)
    files = [ln for ln in out.splitlines() if ln]
    return {"files": files[:max_files], "returned": min(len(files), max_files),
            "total": len(files), "truncated": len(files) > max_files}


def count_matches(pattern: str, path: str = ".", *, fixed: bool = False,
                  ignore_case: Optional[bool] = None, word: bool = False,
                  hidden: bool = False, no_ignore: bool = False,
                  globs: Optional[list] = None,
                  file_types: Optional[list] = None,
                  max_files: Optional[int] = None) -> dict:
    """Per-file match counts (rg -c), ranked high to low — find the densest hits."""
    max_files = max_files or config.MAX_FILES
    target = resolve_path(path)
    args = ["-c"] + _flags(fixed, ignore_case, word, hidden, no_ignore, globs,
                           file_types, False, False) + ["--", pattern, target]
    out = _run(args)
    rows = []
    for ln in out.splitlines():
        p, _, c = ln.rpartition(":")
        if p:
            try:
                rows.append({"path": p, "count": int(c)})
            except ValueError:
                pass
    rows.sort(key=lambda r: r["count"], reverse=True)
    return {"files": rows[:max_files], "returned": min(len(rows), max_files),
            "total_files": len(rows), "truncated": len(rows) > max_files}


def rank_files(keywords: list, path: str = ".", *, fixed: bool = True,
               ignore_case: Optional[bool] = None, word: bool = False,
               hidden: bool = False, no_ignore: bool = False,
               globs: Optional[list] = None, file_types: Optional[list] = None,
               min_keywords: int = 1, max_files: Optional[int] = None) -> dict:
    """Score files by how many of `keywords` they contain.

    This is the "I don't know where it is, but these words should be near it"
    tool. Each keyword is searched independently (in parallel); files are then
    ranked by number of distinct keywords matched, then by total hit count. The
    files at the top are the ones worth opening first.
    """
    if not keywords:
        raise ScoutError("provide at least one keyword")
    max_files = max_files or config.MAX_FILES
    target = resolve_path(path)
    base = _flags(fixed, ignore_case, word, hidden, no_ignore, globs,
                  file_types, False, False)

    def one(kw: str):
        out = _run(["-c"] + base + ["--", kw, target])
        counts = {}
        for ln in out.splitlines():
            p, _, c = ln.rpartition(":")
            if p:
                try:
                    counts[p] = int(c)
                except ValueError:
                    pass
        return kw, counts

    agg: dict[str, dict] = {}
    workers = min(8, max(1, len(keywords)))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for kw, counts in ex.map(one, keywords):
            for p, c in counts.items():
                a = agg.setdefault(p, {"path": p, "keywords": [], "hits": 0,
                                       "per_keyword": {}})
                a["keywords"].append(kw)
                a["per_keyword"][kw] = c
                a["hits"] += c

    ranked = [a for a in agg.values() if len(a["keywords"]) >= min_keywords]
    ranked.sort(key=lambda a: (len(a["keywords"]), a["hits"]), reverse=True)
    for a in ranked:
        a["keywords_matched"] = len(a["keywords"])
    return {"files": ranked[:max_files], "returned": min(len(ranked), max_files),
            "total_files": len(ranked), "keywords": keywords,
            "truncated": len(ranked) > max_files}


# -- structure -----------------------------------------------------------------

def find_files(path: str = ".", *, name: Optional[str] = None,
               globs: Optional[list] = None, file_types: Optional[list] = None,
               hidden: bool = False, no_ignore: bool = False,
               max_files: Optional[int] = None) -> dict:
    """List files (rg --files), optionally filtered by name glob / type."""
    max_files = max_files or config.MAX_FILES
    target = resolve_path(path)
    args = ["--files"]
    if hidden:
        args.append("--hidden")
    if no_ignore:
        args.append("--no-ignore")
    if name:
        args += ["-g", name]
    for g in (globs or []):
        args += ["-g", g]
    for t in (file_types or []):
        args += ["-t", t]
    args += ["--", target]
    out = _run(args)
    files = [ln for ln in out.splitlines() if ln]
    return {"files": files[:max_files], "returned": min(len(files), max_files),
            "total": len(files), "truncated": len(files) > max_files}


def overview(path: str = ".", *, hidden: bool = False,
             no_ignore: bool = False, top: int = 25) -> dict:
    """Orient yourself in an unknown tree: total file count and a histogram of
    file extensions (respecting .gitignore). Run this first."""
    target = resolve_path(path)
    args = ["--files"]
    if hidden:
        args.append("--hidden")
    if no_ignore:
        args.append("--no-ignore")
    args += ["--", target]

    proc = subprocess.Popen([_rg()] + args, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)
    total = 0
    exts: dict[str, int] = {}
    try:
        for line in proc.stdout:  # type: ignore[union-attr]
            line = line.rstrip("\n")
            if not line:
                continue
            total += 1
            ext = Path(line).suffix.lower() or "(none)"
            exts[ext] = exts.get(ext, 0) + 1
    finally:
        _shutdown(proc)
    top_exts = sorted(exts.items(), key=lambda kv: kv[1], reverse=True)[:top]
    return {"root": target, "total_files": total,
            "by_extension": [{"ext": e, "count": n} for e, n in top_exts]}


def file_types() -> dict:
    """List the named file-type filters ripgrep understands (for `file_types`)."""
    out = _run(["--type-list"])
    types = []
    for ln in out.splitlines():
        name, _, globs = ln.partition(":")
        if name:
            types.append({"type": name.strip(), "globs": globs.strip()})
    return {"types": types, "count": len(types)}


# -- reading -------------------------------------------------------------------

def read_lines(path: str, start: int, end: int) -> dict:
    """Return lines [start, end] (1-indexed, inclusive) of a file — for pulling
    context around a hit without loading the whole file."""
    target = resolve_path(path)
    start = max(1, int(start))
    end = max(start, int(end))
    rows = []
    try:
        with open(target, "r", errors="replace") as f:
            for i, line in enumerate(f, 1):
                if i < start:
                    continue
                if i > end:
                    break
                rows.append({"line_number": i, "text": _truncate(line.rstrip("\n"))})
    except OSError as e:
        raise ScoutError(str(e))
    return {"path": target, "start": start, "end": end, "lines": rows}


def _attach_context(matches: list[dict], context: int) -> None:
    """Read each matched file once and hang `before`/`after` lines on its matches."""
    by_file: dict[str, list[dict]] = {}
    for m in matches:
        if m.get("line_number"):
            by_file.setdefault(m["path"], []).append(m)
    for path, ms in by_file.items():
        wanted: set[int] = set()
        hi = 0
        for m in ms:
            ln = m["line_number"]
            for k in range(max(1, ln - context), ln + context + 1):
                wanted.add(k)
                hi = max(hi, k)
        line_map: dict[int, str] = {}
        try:
            with open(path, "r", errors="replace") as f:
                for i, line in enumerate(f, 1):
                    if i in wanted:
                        line_map[i] = _truncate(line.rstrip("\n"))
                    if i >= hi:
                        break
        except OSError:
            continue
        for m in ms:
            ln = m["line_number"]
            m["before"] = [{"line_number": k, "text": line_map[k]}
                           for k in range(max(1, ln - context), ln) if k in line_map]
            m["after"] = [{"line_number": k, "text": line_map[k]}
                          for k in range(ln + 1, ln + context + 1) if k in line_map]
