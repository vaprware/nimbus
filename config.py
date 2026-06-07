"""scout — configuration and limits.

Everything is environment-overridable. The defaults are tuned for feeding an
agent: results are capped so a broad query can't dump megabytes into a model's
context, and every ripgrep call has a wall-clock budget.
"""
import os
import shutil


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ[name])
    except (KeyError, ValueError):
        return default


# ripgrep binary. Falls back to PATH; override with SCOUT_RG.
RG = os.environ.get("SCOUT_RG") or shutil.which("rg")

# Optional confinement: if set, every searched/read path must live under here.
# Recommended when an untrusted agent drives the server.
ROOT = os.environ.get("SCOUT_ROOT")

# Output caps (protect the agent's context window).
MAX_RESULTS = _int("SCOUT_MAX_RESULTS", 200)   # match lines returned by search()
MAX_FILES = _int("SCOUT_MAX_FILES", 500)       # file paths returned by file tools
MAX_LINE = _int("SCOUT_MAX_LINE", 500)         # per-line character cap

# Per-call wall-clock budget, seconds.
TIMEOUT = _int("SCOUT_TIMEOUT", 60)
