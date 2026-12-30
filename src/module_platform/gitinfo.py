"""How the platform calls git, and a read-only view of a module folder.

Nothing here writes to a repository: it reports which files differ from the last commit and shows the diff. The commands
that change something (a commit, a pull) live in `team.py` and run only when the developer presses a button.

Git is always called with an argument list and answers are judged by exit code and machine formats, never by message
text: git speaks the user's language (this was found on a machine where it answers in Vietnamese).
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

HERE = Path(__file__).parent  # for questions about git itself, which any folder answers
TIMEOUT = 15
MAX_DIFF = 60_000
UNMERGED = {"DD", "AU", "UD", "UA", "DU", "AA", "UU"}
NOISE = {".DS_Store", "Thumbs.db", "desktop.ini"}


class GitMissing(OSError):
    """There is no git on this computer (which is not the same as a folder without a repository)."""


def environment(**extra: str) -> dict[str, str]:
    """Git must never wait for an answer nobody can type, act on another repository, or translate its output."""
    drop = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_PREFIX", "GIT_ASKPASS", "SSH_ASKPASS"}
    return {**{k: v for k, v in os.environ.items() if k not in drop}, "LC_ALL": "C", "LANGUAGE": "C", "GIT_TERMINAL_PROMPT": "0",
            "GCM_INTERACTIVE": "never", "GIT_LITERAL_PATHSPECS": "1", "GIT_PAGER": "cat", "GIT_EDITOR": "true", **extra}


# Before a merge the line endings of both sides are made alike: on Windows a file saved by an editor differs in every line from the same file
# of a teammate with a Mac, and git called that a conflict in the whole file (GitHub's Windows computers, 2026-12-29).
MERGING = ("-c", "merge.renormalize=true", "-c", f"core.attributesFile={Path(__file__).with_name('line_endings').as_posix()}")


def git(folder: Path, *args: str, timeout: float = TIMEOUT, stdin: str | None = None, **env: str) -> subprocess.CompletedProcess:
    """Run git in `folder`. Text is UTF-8 on every system (Windows would otherwise decode paths with its code page)."""
    try:
        return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=folder, capture_output=True, timeout=timeout,
                              input=stdin, encoding="utf-8", errors="replace", env=environment(**env),
                              **({} if stdin is not None else {"stdin": subprocess.DEVNULL}),
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except FileNotFoundError as error:
        if Path(folder).is_dir():
            raise GitMissing("git is not installed") from error
        raise


def read(folder: Path, *args: str) -> str | None:
    """The trimmed answer of a read-only git command, or None when it fails."""
    try:
        done = git(folder, *args, GIT_OPTIONAL_LOCKS="0")
    except (OSError, subprocess.SubprocessError):
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def installed() -> bool:
    """False also for the macOS placeholder, which exists as a file but only offers to install the developer tools."""
    if os.name == "nt" and not shutil.which("git"):  # installed after this program's terminal was opened: look where the installer puts it
        for base in (os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA") and os.path.join(os.environ["LOCALAPPDATA"], "Programs")):
            if base and os.path.isfile(os.path.join(base, "Git", "cmd", "git.exe")):
                os.environ["PATH"] = os.environ.get("PATH", "") + os.pathsep + os.path.join(base, "Git", "cmd")
                break
    return read(HERE, "--version") is not None


def is_repo(module: Path) -> bool:
    return Path(module).is_dir() and read(module, "rev-parse", "--is-inside-work-tree") == "true"


def head(module: Path) -> str | None:
    """The commit the folder is at; None without a repository or before its first commit."""
    return read(module, "rev-parse", "--verify", "-q", "HEAD^{commit}") if Path(module).is_dir() else None


def _noise(path: str) -> bool:
    parts = Path(path).parts
    return "__pycache__" in parts or parts[-1] in NOISE or path.endswith(".pyc")


def status(module: Path) -> dict:
    """{"repo": bool, "branch": str|None, "changes": [{"path", "status"}], "conflicts": [path]} for files inside the module folder.

    Hidden files (`.env`, `.gitignore`) are listed, since a commit would take them along; only untracked caches are left out.
    A rename is a deleted and an added file, so that choosing files to commit never leaves half of it behind."""
    nothing = {"repo": False, "branch": None, "changes": [], "conflicts": []}
    module = Path(module)
    if not is_repo(module):
        return nothing
    prefix = read(module, "rev-parse", "--show-prefix") or ""
    try:
        listed = git(module, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames", "--", ".", GIT_OPTIONAL_LOCKS="0")
    except (OSError, subprocess.SubprocessError):
        return nothing
    changes = []
    for token in listed.stdout.split("\0"):
        if len(token) < 4:
            continue
        code, path = token[:2], token[3:]
        if prefix and path.startswith(prefix):
            path = path[len(prefix):]
        if code == "??" and _noise(path):
            continue
        kind = ("conflicted" if code in UNMERGED else "added" if code == "??" or "A" in code else
                "deleted" if "D" in code else "modified")
        changes.append({"path": path, "status": kind})
    return {"repo": True, "branch": read(module, "symbolic-ref", "--short", "-q", "HEAD"), "changes": changes,
            "conflicts": [c["path"] for c in changes if c["status"] == "conflicted"]}


def conflicts(module: Path) -> list[str]:
    """Files an unfinished merge left with conflict markers (or deleted on one side): not a module that can run."""
    listed = read(module, "ls-files", "--unmerged", "-z", "--", ".") if Path(module).is_dir() else None
    return sorted({entry.split("\t", 1)[1] for entry in (listed or "").split("\0") if "\t" in entry})


def diff(module: Path, path: str) -> str:
    """Unified diff of one file against the last commit. A new file is shown as all added lines."""
    module = Path(module)
    target = module / path
    if read(module, "ls-files", "--error-unmatch", "--", path) is not None and head(module):
        return (read(module, "diff", "--no-color", "--no-ext-diff", "HEAD", "--", path) or "")[:MAX_DIFF]
    if not target.is_file():
        return ""
    lines = target.read_text(encoding="utf-8", errors="replace").splitlines()
    return (f"--- /dev/null\n+++ b/{path}\n@@ -0,0 +1,{len(lines)} @@\n" + "\n".join("+" + line for line in lines))[:MAX_DIFF]


def changed_between(module: Path, *span: str) -> list[str]:
    """Files of the module that differ between two commits (paths relative to the module); `a...b` is what b changed since they parted."""
    listed = read(module, "diff", "--name-only", "--no-renames", "--relative", "-z", *span, "--", ".")
    return [path for path in (listed or "").split("\0") if path]


def commits(module: Path, *span: str, limit: int = 20) -> list[dict]:
    """The commits in `span` (`old..new`), newest first: author, subject and time."""
    text = read(module, "-c", "log.showSignature=false", "-c", "i18n.logOutputEncoding=UTF-8", "log", f"-n{limit}", "--format=%an%x1f%s%x1f%aI%x1e", *span)
    rows = [row.strip("\n").split("\x1f") for row in (text or "").split("\x1e")]
    return [{"author": row[0], "subject": row[1], "when": row[2]} for row in rows if len(row) == 3]
