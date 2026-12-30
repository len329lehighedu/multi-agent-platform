"""Where a linked module's repository stands, compared with the team's: read-only, and computed from exit codes and
machine formats (see `gitinfo`). `team.py` decides from this what a button may do.

The team's shared branch is the remote's default branch (`main`). A member is either on it or on a work branch whose pull
request is open or merged. Counts are against the shared branch: `ahead` is the member's own work, `behind` is what the
team has that this folder lacks.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from . import gitinfo

IN_PROGRESS = {"MERGE_HEAD": "merge", "rebase-merge": "rebase", "rebase-apply": "rebase", "CHERRY_PICK_HEAD": "cherry-pick", "REVERT_HEAD": "revert"}
NOBODY = ("-c", "user.name=Module Foundry", "-c", "user.email=platform@localhost")  # for commits git needs to compare; a member may have no name set yet
MERGED_LOOKBACK = 40  # commits of the shared branch searched for a squash merge


@dataclass
class Repo:
    path: Path
    repo: bool = False
    branch: str | None = None  # None: no branch is checked out (detached)
    remote: str | None = None
    remote_url: str | None = None
    default: str = "main"
    base: str | None = None  # the team's branch as last fetched, or None while the remote is empty
    own: str | None = None   # this branch on the remote, or None when it was never pushed
    ahead: int = 0
    behind: int = 0
    unpushed: int = 0
    own_behind: int = 0      # commits a teammate pushed to this same work branch
    merged: bool = False
    mergeable: bool | None = None
    clashes: list[str] = field(default_factory=list)
    clash_with: str | None = None  # the ref they clash with
    empty: bool = False  # `merged`, but only because nothing on the branch differs from the team's version: nobody merged a pull request
    join: str | None = None  # the team's version as a commit that also knows what it took from this branch by a squash
    in_progress: str | None = None
    changes: list[dict] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    prefix: str = ""

    @property
    def on_default(self) -> bool:
        return self.branch == self.default

    @property
    def has_commit(self) -> bool:
        return gitinfo.head(self.path) is not None

    @property
    def missing(self) -> list[str]:
        """What the team has and this folder lacks: the refs to merge, a teammate's commits on this work branch first."""
        return list(dict.fromkeys(self.join or ref if ref == self.base else ref for ref, count in ((self.own, self.own_behind), (self.base, _count(self.path, f"HEAD..{self.base}") if self.base else 0)) if ref and count))


def look(path: Path) -> Repo:
    state = Repo(Path(path))
    listed = gitinfo.status(path)
    if not listed["repo"]:
        return state
    state.repo, state.branch, state.changes, state.unresolved = True, listed["branch"], listed["changes"], listed["conflicts"]
    state.prefix = gitinfo.read(path, "rev-parse", "--show-prefix") or ""
    folder = Path(gitinfo.read(path, "rev-parse", "--absolute-git-dir") or path)
    state.in_progress = next((what for name, what in IN_PROGRESS.items() if (folder / name).exists()), None)
    remotes = (gitinfo.read(path, "remote") or "").splitlines()
    tracked = gitinfo.read(path, "config", f"branch.{state.branch}.remote") if state.branch else None
    state.remote = tracked if tracked in remotes else "origin" if "origin" in remotes else remotes[0] if len(remotes) == 1 else None
    if state.remote is None:
        return state
    state.remote_url = public_url(gitinfo.read(path, "config", f"remote.{state.remote}.url"))
    state.default = default_branch(path, state.remote, state.branch)
    state.base = _ref(path, state.remote, state.default)
    if state.branch and not state.on_default:
        merge = gitinfo.read(path, "config", f"branch.{state.branch}.merge") if tracked == state.remote else None
        state.own = _ref(path, state.remote, (merge or state.branch).removeprefix("refs/heads/"))
    if not state.has_commit:
        state.behind = _count(path, state.base) if state.base else 0
        return state
    if state.own:
        # What came in from the team's version is on GitHub already, so it is not counted as something to send.
        state.unpushed = _count(path, "HEAD", "--not", state.own, *([state.base] if state.base else []))
        state.own_behind = _count(path, f"HEAD..{state.own}")
    if state.base:
        state.ahead = _count(path, f"{state.base}..HEAD")
        state.behind = _count(path, state.base, *([state.own] if state.own else []), "--not", "HEAD")
    if not state.own:
        state.unpushed = state.ahead if state.base else _count(path, "HEAD")
    if not state.branch:
        return state
    if state.on_default and state.ahead and is_merged(path, "HEAD", state.base):
        state.ahead = state.unpushed = 0  # committed on `main` by hand and merged through a pull request since: nothing left to send
    state.merged = not state.on_default and bool(state.base) and is_merged(path, "HEAD", state.base)
    if state.merged and gitinfo.read(path, "merge-base", "--is-ancestor", "HEAD", state.base) is None:
        state.empty = gitinfo.read(path, "diff", "--quiet", f"{state.base}...HEAD") is not None
    if state.behind and state.ahead and not state.merged:
        state.mergeable, both = True, "HEAD"
        for ref in state.missing:  # one after the other, as they are combined: two that both fit this folder can clash with each other
            clean, tree, files = trial_merge(path, both, ref)
            if clean is False and ref == state.base and (joined := _join(path, ref)):
                state.join, (clean, tree, files) = joined, trial_merge(path, both, joined)
            if clean is not True:
                state.mergeable, state.clashes, state.clash_with = clean, [_inside(state.prefix, f) for f in files], ref
                break
            if ref != state.missing[-1]:
                both = gitinfo.read(path, *NOBODY, "commit-tree", tree, "-p", both, "-p", ref, "-m", "Trial") or both
    return state


def fetched_at(path: Path) -> str | None:
    folder = gitinfo.read(path, "rev-parse", "--absolute-git-dir")
    try:
        return datetime.fromtimestamp((Path(folder) / "FETCH_HEAD").stat().st_mtime, timezone.utc).isoformat() if folder else None
    except OSError:
        return None


def default_branch(path: Path, remote: str, current: str | None = None) -> str:
    head = gitinfo.read(path, "symbolic-ref", "-q", "--short", f"refs/remotes/{remote}/HEAD")
    if head:
        return head.removeprefix(f"{remote}/")
    return next((name for name in ("main", "master") if _ref(path, remote, name)), current or "main")


def trial_merge(path: Path, ours: str, theirs: str) -> tuple[bool | None, str | None, list[str]]:
    """Whether two commits merge without conflicts, the tree that gives, and the files that clash. Nothing in the folder
    changes. None: this git cannot tell (older than 2.38), or the histories are unrelated."""
    try:
        done = gitinfo.git(path, *gitinfo.MERGING, "merge-tree", "--write-tree", "--name-only", "--no-messages", "-z", ours, theirs)
    except (OSError, subprocess.SubprocessError):
        return None, None, []
    if done.returncode not in (0, 1):
        return None, None, []
    tree, *files = done.stdout.split("\0")
    return done.returncode == 0, tree.strip(), sorted({f for f in files if f})


@lru_cache(maxsize=1)
def can_try_merges() -> bool:
    """Git 2.38 or newer. Judged from the version number, the one part of that answer that is not translated."""
    version = re.search(r"(\d+)\.(\d+)", gitinfo.read(Path.home(), "--version") or "")
    return bool(version) and (int(version[1]), int(version[2])) >= (2, 38)


def is_merged(path: Path, ref: str, base: str) -> bool:
    """The shared branch already has everything `ref` changed: its commits, or their content in another commit.

    GitHub's squash and rebase merges leave none of the branch's own commits on `main`, so the content decides: at some
    point after the branch started, merging it would have changed nothing. Later work on `main` does not matter."""
    if gitinfo.read(path, "merge-base", "--is-ancestor", ref, base) is not None:
        return True
    root = gitinfo.read(path, "merge-base", ref, base)
    if not root:
        return False
    if not can_try_merges():  # an older git: the files the branch changed are the same on both sides
        top = Path(gitinfo.read(path, "rev-parse", "--show-toplevel") or path)
        files = [f for f in (gitinfo.read(top, "diff", "--name-only", "--no-renames", "-z", root, ref) or "").split("\0") if f]
        return not files or gitinfo.read(top, "diff", "--quiet", base, ref, "--", *files) is not None
    since = (gitinfo.read(path, "rev-list", "--first-parent", f"-n{MERGED_LOOKBACK}", f"{root}..{base}") or "").split()
    for commit in since or [root]:  # nothing new on the shared branch: does `ref` differ from it at all?
        clean, tree, _files = trial_merge(path, commit, ref)
        if clean and tree == gitinfo.read(path, "rev-parse", f"{commit}^{{tree}}"):
            return True
    return False


def joined(path: Path, base: str, commit: str) -> str | None:
    """The team's version as it is, in a commit that also names `commit` as a parent: git then knows that this work is in it."""
    return gitinfo.read(path, *NOBODY, "commit-tree", f"{base}^{{tree}}", "-p", base, "-p", commit, "-m", "The team's version, which has this work")


def _join(path: Path, base: str) -> str | None:
    """A squash merge leaves none of the branch's commits on `main`, so later work on the branch clashed with itself, and "both only added
    something" put the old text beside the new (2026-12-29). Compared from the newest own commit the team's version has, only the new work counts."""
    own = (gitinfo.read(path, "rev-list", "--first-parent", "-n20", f"{base}..HEAD") or "").split()
    return next((joined(path, base, commit) for commit in own if is_merged(path, commit, base)), None)


def public_url(url: str | None) -> str | None:
    """A remote address without a name or token someone put into it."""
    return re.sub(r"^(https?://)[^/@]*@", r"\1", url) if url else None


def github_page(url: str | None) -> str | None:
    """https://github.com/<owner>/<repo> for a GitHub remote written either way, else None."""
    found = re.match(r"^(?:https://(?:www\.)?github\.com/|(?:ssh://)?git@github\.com[:/])([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url or "")
    return f"https://github.com/{found[1]}/{found[2]}" if found else None


def host(url: str) -> tuple[str, int] | None:
    if url.startswith("https://"):
        parts = urlsplit(url)
        return (parts.hostname, parts.port or 443) if parts.hostname else None
    found = re.match(r"^(?:ssh://)?[\w.-]+@([\w.-]+)", url)
    return (found[1], 22) if found else None


def _ref(path: Path, remote: str, branch: str) -> str | None:
    name = f"refs/remotes/{remote}/{branch}"
    return name if gitinfo.read(path, "rev-parse", "--verify", "-q", f"{name}^{{commit}}") else None


def _count(path: Path, *span: str) -> int:
    return int(gitinfo.read(path, "rev-list", "--count", *span) or 0)


def _inside(prefix: str, path: str) -> str:
    return path[len(prefix):] if prefix and path.startswith(prefix) else path
