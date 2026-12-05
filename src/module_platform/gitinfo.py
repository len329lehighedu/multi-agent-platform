"""Read-only git view of a module folder.

The platform never commits, stages, stashes or switches branches: committing is the developer's
review step. It only reports which files differ from the last commit, and shows the diff.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

TIMEOUT = 15
MAX_DIFF = 60_000


def _git(module: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=module, capture_output=True, text=True, timeout=TIMEOUT)


def status(module: Path) -> dict:
    """{"repo": bool, "branch": str|None, "changes": [{"path", "status"}]} for files inside the module folder."""
    module = Path(module)
    if not module.is_dir():
        return {"repo": False, "branch": None, "changes": []}
    try:
        inside = _git(module, "rev-parse", "--is-inside-work-tree")
        if inside.returncode != 0 or inside.stdout.strip() != "true":
            return {"repo": False, "branch": None, "changes": []}
        prefix = _git(module, "rev-parse", "--show-prefix").stdout.strip()
        branch = _git(module, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip() or None
        listed = _git(module, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--", ".")
    except (OSError, subprocess.SubprocessError):
        return {"repo": False, "branch": None, "changes": []}
    changes = []
    tokens = listed.stdout.split("\0")
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if len(token) < 4:
            continue
        code, path = token[:2], token[3:]
        if "R" in code or "C" in code:
            index += 1  # the next token is the original path of a rename or copy
        if prefix and path.startswith(prefix):
            path = path[len(prefix):]
        if any(part.startswith(".") or part == "__pycache__" for part in Path(path).parts):
            continue
        kind = "added" if code == "??" or "A" in code else "deleted" if "D" in code else "renamed" if "R" in code else "modified"
        changes.append({"path": path, "status": kind})
    return {"repo": True, "branch": branch if branch != "HEAD" else None, "changes": changes}


def diff(module: Path, path: str) -> str:
    """Unified diff of one file against the last commit. A new file is shown as all added lines."""
    module = Path(module)
    target = module / path
    try:
        tracked = _git(module, "ls-files", "--error-unmatch", "--", path).returncode == 0
        has_head = _git(module, "rev-parse", "--verify", "-q", "HEAD").returncode == 0
        if tracked and has_head:
            text = _git(module, "diff", "--no-color", "HEAD", "--", path).stdout
            return text[:MAX_DIFF]
    except (OSError, subprocess.SubprocessError):
        pass
    if not target.is_file():
        return ""
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    return (f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + line for line in lines))[:MAX_DIFF]
