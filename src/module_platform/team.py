"""Team work on a module that lives in a shared repository: get latest, open a pull request, review a teammate's branch.

Everything here runs because the developer pressed a button that says what it does; agents never reach it. The rules:

- Nobody's work is lost. There is no force push, `reset --hard`, `clean` or `stash`. When an operation cannot be done
  safely it is refused, in one plain sentence with the next step, and nothing has changed.
- The platform changes branch in two cases only: a new work branch that takes the uncommitted files along, and back to the
  shared branch once the work is merged, when no uncommitted file is among those that change.
- A merge is never started in the member's folder. It is made beside it, and the folder moves to the result in one step or stays
  as it was: a merge left half done looked finished, and committing it threw the teammate's work away (2026-12-29).
- The project's write lock is held while git changes the folder, so no agent writes at the same time.
- The team's own version can fail its checks (two pull requests that each worked alone can disagree). Everyone is told, and
  nobody is stopped by it: only a failure the team's version does not have keeps work from being shared.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import stat
import subprocess
import tempfile
import time
from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from threading import RLock
from urllib.parse import quote

from . import combine_versions, folders, gitinfo, history, module_repo, test_edits, unshareable
from .check_results import failing_names, opens
from .domain import Refused
from .layout import CONTROLS_FAIL, DRAWN_FAIL, entry_stem, find_entry, python_for, requirement_imports
from .workspaces import module_files, resolve_module_path

NETWORK_TIMEOUT, CLONE_TIMEOUT, LOCAL_TIMEOUT = 120, 600, 120
URL_LIMIT = 7_000  # GitHub answers "URI too long" a little above 8,000 characters
HTTPS = re.compile(r"^https://[A-Za-z0-9.-]+(:\d+)?/[^\s@\\]+$")
SSH = re.compile(r"^git@[A-Za-z0-9.-]+:[^\s\\]+$")
GITIGNORE = """# Python
__pycache__/
*.py[cod]
.venv/
venv/
env/

# Keys stay on your own computer
.env
.env.*
!.env.example

# Made by the system or an editor
.DS_Store
Thumbs.db
.idea/
.vscode/
.ipynb_checkpoints/
logs/
"""
SETUP = "Open \u201cThis computer\u201d at the bottom left of the Modules page: it says how, step by step."
NO_GIT = f"Git is not installed on this computer, and working with a team needs it. {SETUP}"
NO_NAME = f"Git does not know your name yet, and all shared work carries one. {SETUP}"
SIGN_IN = f"{SETUP} Check also that you have access to the repository. The platform never asks for a password or token."
NOT_OPENING, NOT_RUNNING = "the app (it does not open)", "the checks (they could not run to the end)"
NOT_WORKING = "going through the tabs (something stops with an error or freezes)"
MARKS = re.compile(r"^<{7,} .*?^={7,}$.*?^>{7,} ", re.M | re.S)
RESOLVE = "Open the folder in GitHub Desktop or your editor, decide what to keep, and commit; then come back."


def _by_hand(repo: module_repo.Repo) -> str:
    """The folder is clean after a refusal: whoever wants to do it by hand has to start the merge first."""
    return (f"Try again, or do it by hand: in a terminal in the module's folder run git merge {(repo.clash_with or repo.base).removeprefix('refs/remotes/')}, "
            "decide in your editor what to keep, and commit; then come back.")


class TeamService:
    """The operations behind `/projects/{id}/team`. One instance per platform process."""

    def __init__(self, orchestrator, builder, previews, modules_root: Path, forbidden: list[Path]):
        self.orchestrator, self.builder, self.previews = orchestrator, builder, previews
        self.modules_root, self.forbidden = Path(modules_root), forbidden
        self.allow_local_remotes = False  # only for tests: a bare repository in a folder instead of GitHub
        self._locks: dict[str, RLock] = defaultdict(RLock)  # by folder: two fetches of one repository at once fail on each other's locks

    # -- state ---------------------------------------------------------------

    def state(self, project_id: str, fetch: bool = False) -> dict:
        project = self.orchestrator.projects.get(project_id)
        error = None
        if fetch and self.orchestrator.is_external(project) and Path(project.module_path).is_dir() and gitinfo.installed():
            repo = module_repo.look(Path(project.module_path))
            if repo.remote:
                error = self._fetch(repo, project_id)
                if error is None:
                    self._notice_pull_request(project_id, repo)
        return self._describe(project_id, fetch_error=error)

    def _describe(self, project_id: str, fetch_error: str | None = None, repo: module_repo.Repo | None = None) -> dict:
        project, module = self.orchestrator.projects.get(project_id), self.orchestrator.module_dir(project_id)
        linked, installed = self.orchestrator.is_external(project), gitinfo.installed()
        repo = repo or (module_repo.look(module) if linked and installed else module_repo.Repo(module))
        changes = [{**c, "blocked": unshareable.reason(module, c["path"])} for c in repo.changes]
        work = repo.branch if repo.branch and not repo.on_default else None
        return {
            "linked": linked, "path": str(module), "git_installed": installed, "repo": repo.repo, "branch": repo.branch,
            "remote_url": repo.remote_url, "fetched_at": module_repo.fetched_at(module) if repo.repo else None, "fetch_error": fetch_error,
            "ahead": repo.ahead, "behind": repo.behind, "unpushed": repo.unpushed, "diverged": bool(repo.ahead and repo.behind and not repo.merged),
            "mergeable": repo.mergeable,
            "incoming": gitinfo.commits(module, *([repo.base] if repo.base else []), *([repo.own] if repo.own else []), "--not", "HEAD")
            if repo.behind and repo.has_commit else [],
            "changes": changes, "conflicts": repo.unresolved or repo.clashes, "in_progress": repo.in_progress,
            "default_branch": repo.default if repo.repo else None, "work_branch": work,
            "pull_request": self._pull_request(project_id, repo) if work else None,
            "review": self._review_state(project_id),
            "actions": self._actions(project_id, repo, changes, linked, installed),
        }

    def _actions(self, project_id: str, repo: module_repo.Repo, changes: list[dict], linked: bool, installed: bool) -> dict:
        names = ("pull", "combine", "share", "publish", "resolve")
        why = dict.fromkeys(names)
        blocker = None if installed else NO_GIT
        if not linked:
            for name in names[:3]:
                why[name] = "This module lives only on this computer. Publish it to a GitHub repository first."
            why["resolve"] = why["combine"]
            why["publish"] = (blocker or self._busy(project_id) or (None if module_files(repo.path) else "There is no module to publish yet. Build it first.")
                              or (None if self._identity(repo.path) else NO_NAME))
        else:
            why["publish"] = "This module is already in a folder of its own" + (" with a repository." if repo.remote else
                              ". Put it on GitHub with GitHub Desktop (Add local repository, then Publish).")
            blocker = blocker or self._obstacle(project_id, repo)
            for name in names[:3]:
                why[name] = blocker or getattr(self, f"_why_not_{name}")(repo, changes)
            why["resolve"] = blocker or self._why_not_resolve(repo, changes)
        return {name: {"ok": why[name] is None, "why": why[name]} for name in names}

    def _obstacle(self, project_id: str, repo: module_repo.Repo) -> str | None:
        """What stands in the way of every team action on a linked module."""
        if not repo.path.is_dir():
            return f"The module folder is missing: {repo.path}. Put it back where it was, or link the project to its new place."
        if not repo.repo:
            return "This folder is not a git repository. Put it on GitHub with GitHub Desktop (Add local repository, then Publish)."
        if repo.unresolved:
            return f"{_names(repo.unresolved)} {'has' if len(repo.unresolved) == 1 else 'have'} unresolved merge conflicts. {RESOLVE}"
        if repo.in_progress:
            return f"A {repo.in_progress} was started in this folder and is not finished. Finish it in GitHub Desktop or your editor, then come back."
        if repo.branch is None:
            return "No branch is checked out in this folder (an older commit is). Switch to a branch in GitHub Desktop, then come back."
        if repo.remote is None:
            return "This repository is not connected to GitHub yet. Publish it once with GitHub Desktop, then come back."
        return self._busy(project_id)

    @staticmethod
    def _why_not_pull(repo: module_repo.Repo, changes: list[dict]) -> str | None:
        if repo.base is None:
            return "The shared repository is still empty."
        news = repo.behind or repo.merged
        if not news:
            return "You already have the latest."
        if mine := TeamService._overlap(repo, changes):  # git leaves every other unshared file alone
            return TeamService._share_first(repo, mine)
        if in_the_way := TeamService._in_the_way(repo):
            return in_the_way
        if repo.merged or not repo.ahead or (repo.own_behind and not repo.unpushed):
            return None
        return ("You and the team both have new work. Combine them." if repo.on_default else
                "Your pull request is not merged yet. Combine brings the team's new work into your branch.")

    @staticmethod
    def _coming(repo: module_repo.Repo) -> set[str]:
        """The module's files that would change here with the team's work. After a merged pull request: on the way to the shared branch."""
        if not repo.has_commit:
            return set()
        if repo.merged:
            return set(gitinfo.changed_between(repo.path, "HEAD", TeamService._home(repo)[0]))
        return {p for ref in repo.missing for p in gitinfo.changed_between(repo.path, f"HEAD...{ref}")}

    @staticmethod
    def _home(repo: module_repo.Repo) -> tuple[str, bool]:
        """Where a merged branch goes back to: the team's version, or (True) this computer's own shared branch, which has work the team does not have."""
        local = f"refs/heads/{repo.default}"
        if gitinfo.read(repo.path, "rev-parse", "--verify", "-q", local) is None or TeamService._inside(repo, local, repo.base):
            return repo.base, False
        if TeamService._inside(repo, local, "HEAD") or module_repo.is_merged(repo.path, local, repo.base):  # made on `main` by hand, and merged since
            return module_repo.joined(repo.path, repo.base, local) or repo.base, False
        return local, True

    @staticmethod
    def _overlap(repo: module_repo.Repo, changes: list[dict]) -> list[str]:
        """Files with unshared changes that the team's work changes too. Git leaves every other unshared file alone."""
        coming = {p.lower() for p in TeamService._coming(repo)} if changes else set()
        return sorted(c["path"] for c in changes if c["path"].lower() in coming)

    @staticmethod
    def _share_first(repo: module_repo.Repo, mine: list[str]) -> str:
        never = next(((p, why) for p in mine if (why := unshareable.reason(repo.path, p))), None)
        if never:
            return (f"The team also changed {never[0]}, and yours cannot be shared: it {never[1]}. Put a copy of yours outside the module's folder, "
                    f"then in a terminal in that folder run git restore \"{never[0]}\" and press again.")
        return f"The team also changed {_names(mine)}, where you have a change that is not shared yet. Share it first."

    @staticmethod
    def _in_the_way(repo: module_repo.Repo) -> str | None:
        """Git would replace a file it ignores without asking."""
        mine = {c["path"].lower() for c in repo.changes}
        found = [p for p in _untracked(repo.path, TeamService._coming(repo)) if p.lower() not in mine]
        return f"The team added {_names(found)}, and you have a file of that name that git ignores. Move yours away first." if found else None

    @staticmethod
    def _why_not_combine(repo: module_repo.Repo, changes: list[dict]) -> str | None:
        if not repo.behind or not repo.ahead or repo.merged:
            return "There is nothing to combine."
        if repo.mergeable is None:
            return ("The platform needs Git 2.38 or newer to combine safely. Update Git, or merge in GitHub Desktop." if not module_repo.can_try_merges() else
                    "These two histories have no common start, so they cannot be combined here.")
        if not repo.mergeable:
            return (f"You and a teammate changed the same lines in {_names(repo.clashes)}. Nothing was changed. The agents can combine both "
                    "versions for you.")
        if not TeamService._identity(repo.path):
            return NO_NAME
        if in_the_way := TeamService._in_the_way(repo):
            return in_the_way
        mine = TeamService._overlap(repo, changes)
        return TeamService._share_first(repo, mine) if mine else None

    @staticmethod
    def _why_not_resolve(repo: module_repo.Repo, changes: list[dict]) -> str | None:
        if not repo.behind or not repo.ahead or repo.merged or repo.mergeable is not False:
            return "There is no conflict to resolve."
        if mine := TeamService._overlap(repo, changes):
            return TeamService._share_first(repo, mine)
        return (None if TeamService._identity(repo.path) else NO_NAME) or TeamService._in_the_way(repo)

    @staticmethod
    def _why_not_share(repo: module_repo.Repo, changes: list[dict]) -> str | None:
        free = [c for c in changes if not c["blocked"]]
        if not free and changes and not repo.unpushed:
            return f"Nothing can be shared: {changes[0]['path']} {changes[0]['blocked']}."
        if not free and repo.merged:
            return f"Your work is merged. Get latest to go back to {repo.default}."
        if not free and not repo.unpushed:
            return "There is nothing new to share."
        return None if TeamService._identity(repo.path) else NO_NAME

    def _busy(self, project_id: str) -> str | None:
        return self.builder.busy(project_id)

    @staticmethod
    def _identity(folder: Path) -> str | None:
        """The member's own name in git, or None when git would have to guess it."""
        def value(key: str, *variables: str) -> str | None:
            return next((os.environ[v] for v in variables if os.environ.get(v)), None) or gitinfo.read(folder if Path(folder).is_dir() else Path.home(), "config", key)
        name = value("user.name", "GIT_AUTHOR_NAME")
        return name if name and value("user.email", "GIT_AUTHOR_EMAIL") else None

    # -- module folders ------------------------------------------------------

    def folders(self) -> dict:
        linked = {str(Path(p.module_path).resolve()): p.id for p in self.orchestrator.projects.list() if p.module_path}
        items = []
        for path in sorted(self.modules_root.iterdir()) if self.modules_root.is_dir() else []:
            if not path.is_dir() or path.name.startswith("."):
                continue
            repo = (path / ".git").exists()
            items.append({"path": str(path.resolve()), "name": path.name, "entry": find_entry(path), "repo": repo,
                          "remote_url": module_repo.public_url(gitinfo.read(path, "config", "remote.origin.url")) if repo else None,
                          "linked_project_id": linked.get(str(path.resolve()))})
        return {"root": str(self.modules_root), "items": items}

    def browse(self, path: str = "") -> dict:
        """One folder of this computer with the folders in it, for "Open a folder" (see `folders.py`)."""
        found = folders.browse(path, self.modules_root)
        linked = {str(Path(p.module_path).resolve()): p.id for p in self.orchestrator.projects.list() if p.module_path}
        for item in [found, *found["items"]]:
            item["linked_project_id"] = linked.get(str(Path(item["path"]).resolve()))
            repo = item.get("module") and (Path(item["path"]) / ".git").exists()
            item["remote_url"] = module_repo.public_url(gitinfo.read(Path(item["path"]), "config", "remote.origin.url")) if repo else None
        try:
            resolve_module_path(found["path"], self.forbidden)
            found["blocked"] = None
        except ValueError as problem:
            found["blocked"] = str(problem)
        return {**found, "places": folders.places(self.modules_root)}

    def clone(self, url: str, name: str = "", created_by: str = "local-user"):
        url = self._checked_url(url)
        name = " ".join(name.split()) or re.split(r"[/:\\]", url.rstrip("/"))[-1].removesuffix(".git")
        self._need_git()
        if any(p.name.lower() == name.lower() for p in self.orchestrator.projects.list()):
            raise Refused(f"A project named '{name}' already exists. Open it, or give this one another name.", "name_taken")
        folder = self._new_folder(name)
        unfinished = folder.with_name(f".{folder.name}.unfinished")
        _remove_tree(unfinished)
        try:
            done = self._run(self.modules_root, "clone", "--origin", "origin", "--no-recurse-submodules", "--", url, str(unfinished), timeout=CLONE_TIMEOUT, network=url)
            if done.returncode != 0:
                raise self._no_answer(url, done)
            unfinished.rename(folder)
        except BaseException:
            _remove_tree(unfinished)
            raise
        project = self.orchestrator.create_project(name, created_by, str(folder))
        self._log(project.id, "clone", {"url": url})
        return project

    def _new_folder(self, name: str) -> Path:
        self.modules_root.mkdir(parents=True, exist_ok=True)
        folder, _files = resolve_module_path(str(self.modules_root / entry_stem(name)), self.forbidden)
        if folder.exists():
            raise Refused(f"There is already a folder {folder}. Link that folder instead, or choose another name.", "folder_exists")
        return folder

    def _checked_url(self, url: str) -> str:
        url = str(url or "").strip()
        if self.allow_local_remotes and Path(url).is_absolute():
            return url
        if re.match(r"^https?://[^/]*@", url):
            raise ValueError(f"leave the name or token out of the address. {SIGN_IN}")
        if not (HTTPS.match(url) or SSH.match(url)):
            raise ValueError("use the repository's address, for example https://github.com/team/gas-laws or git@github.com:team/gas-laws.git")
        return url

    # -- first share ---------------------------------------------------------

    def publish(self, project_id: str, remote_url: str) -> dict:
        """Give a module that lives in the platform a folder and a repository of its own. The platform's copy is only read:
        whatever fails on the way, the project keeps working as before."""
        url = self._checked_url(remote_url)
        project = self.orchestrator.projects.get(project_id)
        self._allowed(project_id, "publish")
        with self._held(project_id):
            source = self.orchestrator.module_dir(project_id)
            files = [f["path"] for f in module_files(source)] + ([".gitignore"] if (source / ".gitignore").is_file() else [])
            self._refuse_blocked([(p, why) for p in files if (why := unshareable.reason(source, p))])
            listed = self._run(source, "ls-remote", "--", url, timeout=NETWORK_TIMEOUT, network=url)
            if listed.returncode != 0:
                raise self._no_answer(url, listed)
            if listed.stdout.strip():
                raise Refused("That repository already has files in it. Create an empty one on GitHub (without a README, .gitignore or license), "
                              "or clone it if it is this module.", "remote_not_empty")
            folder = self._new_folder(project.name)
            unfinished = folder.with_name(f".{folder.name}.unfinished")
            _remove_tree(unfinished)
            try:
                for path in files:
                    (unfinished / path).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source / path, unfinished / path)
                if not (unfinished / ".gitignore").exists():
                    (unfinished / ".gitignore").write_text(GITIGNORE, encoding="utf-8", newline="\n")
                self._must(unfinished, "init", "-q")
                self._must(unfinished, "symbolic-ref", "HEAD", "refs/heads/main")
                self._must(unfinished, "add", "-A")
                self._must(unfinished, "commit", "-q", "-F", "-", stdin=f"{project.name}: first version\n")
                self._must(unfinished, "remote", "add", "origin", url)
                pushed = self._run(unfinished, "push", "--porcelain", "-u", "origin", "HEAD:refs/heads/main", timeout=NETWORK_TIMEOUT, network=url)
                if pushed.returncode != 0:
                    raise self._no_answer(url, pushed)
                self._must(unfinished, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
                unfinished.rename(folder)
            except BaseException:
                _remove_tree(unfinished)
                raise
            self.previews.stop(project_id)
            self.orchestrator.move_module(project_id, folder)
            self._log(project_id, "publish", {"url": url, "folder": str(folder)})
        return self._answer(project_id, "publish", f"The module is now in {folder} and on GitHub. Send your team the address {module_repo.public_url(url)}.", files=files)

    # -- get latest and combine ----------------------------------------------

    def pull(self, project_id: str) -> dict:
        with self._held(project_id):
            repo = self._fresh(project_id, "pull")
            before, left, apart = gitinfo.head(repo.path), None, False
            try:
                if repo.merged:  # this branch has done its work
                    target, apart = self._home(repo)
                    self._move(repo, target, "cannot_update", onto=repo.default)
                    left = repo.branch
                else:
                    target = repo.own if repo.own_behind else repo.base
                    if repo.has_commit and not self._inside(repo, "HEAD", target):
                        # Commits made on `main` by hand whose content the team has by now (squashed) are joined by a merge that changes nothing else.
                        tree = module_repo.trial_merge(repo.path, "HEAD", target)[1] if module_repo.is_merged(repo.path, "HEAD", target) else None
                        if not tree:
                            raise Refused(f"Your own {repo.default} has work the team does not have. Combine them.", "cannot_update")
                        target = self._must(repo.path, "commit-tree", tree, "-p", "HEAD", "-p", target, "-m", f"Combine with {repo.remote}/{repo.default}")
                    self._move(repo, target, "cannot_update")
            finally:
                files = gitinfo.changed_between(repo.path, before, "HEAD") if before else []
                self._after_change(project_id, files)
            self._log(project_id, "pull", {"from": before, "to": gitinfo.head(repo.path), "left_branch": left})
            if apart:
                return self._answer(project_id, "pull", ("" if repo.empty else "Your pull request was merged. ") + f"You are back on {repo.default}. It also has work of yours that the team does not have yet: "
                                    "combine the two next.", files=files, failing=[], request=None)
            told, checks, failing, request = self._told_after_pull(repo)
        got = f"You have the latest: {_plural(len(files), 'file')} changed." if files else "You have the latest."
        return self._answer(project_id, "pull", ("" if not left else f"You are back on {repo.default}. " if repo.empty else "Your pull request was merged. ") + got + told,
                            files=files, checks=checks, failing=sorted(failing), request=request)

    @staticmethod
    def _inside(repo: module_repo.Repo, ref: str, other: str) -> bool:
        """Whether `other` has everything of `ref`, by its commits."""
        return gitinfo.read(repo.path, "merge-base", "--is-ancestor", ref, other) is not None

    def _move(self, repo: module_repo.Repo, target: str, code: str, onto: str | None = None) -> None:
        """Bring the folder to `target`, a commit that holds all of HEAD, or to the branch `onto` at that commit. Done completely, or refused
        with the folder as it was. `repo` is the folder as it was looked at when the work began: the agents may have worked for minutes since."""
        top, head = Path(gitinfo.read(repo.path, "rev-parse", "--show-toplevel") or repo.path), gitinfo.head(repo.path)
        self._free(repo)
        if gitinfo.read(repo.path, "symbolic-ref", "--short", "-q", "HEAD") != repo.branch:
            raise Refused(f"The branch in this folder was changed meanwhile. Go back to {repo.branch}, then press again. Nothing was changed.", code)
        if head and not onto and not self._inside(repo, "HEAD", target):
            raise Refused("Something was committed in this folder meanwhile. Press again to take it along. Nothing was changed.", code)
        listed = lambda ref: [p for p in (gitinfo.read(top, "ls-tree", "-r", "--name-only", "-z", ref) or "").split("\0") if p]
        there, had = listed(target), listed("HEAD") if head else []
        incoming = gitinfo.changed_between(top, "HEAD", target) if head else there
        if gitinfo.read(top, "config", "--bool", "core.ignorecase") == "true" and (one := _one_file(there)) and one != _one_file(had):
            raise Refused(f"{one[0]} and {one[1]} are one file on this computer, whose names do not tell capitals apart. One of them needs another name: "
                          "rename yours here and share it, or the team's on GitHub. Then press again. Nothing was changed.", code, files=list(one))
        mine = {c["path"] for c in gitinfo.status(top)["changes"]} & set(incoming)
        if found := sorted(mine | set(_untracked(top, incoming))):
            it, are = ("it", "is") if len(found) == 1 else ("them", "are")
            raise Refused(f"{_names(found)} in your folder {are} in the way: you changed {it}, or git does not track {it}. "
                          "Share or move away what is yours, then press again. Nothing was changed.", code, files=found)
        if onto:
            local = f"refs/heads/{onto}"
            if local in (gitinfo.read(top, "worktree", "list", "--porcelain") or "").split():
                raise Refused(f"{onto} is open in another folder on this computer (a git worktree). Close that one first. Nothing was changed.", code)
            if gitinfo.read(top, "rev-parse", "--verify", "-q", local) is None:
                self._must(top, "branch", "--track", onto, f"{repo.remote}/{repo.default}")
            if self._inside(repo, local, target):  # only ever forward
                self._must(top, "update-ref", local, target)
            done = self._run(top, "switch", "--no-overwrite-ignore", onto)
        else:
            done = self._run(top, "merge", "--ff-only", "--no-overwrite-ignore", "--no-autostash", target)
        # Git goes on after a file it cannot replace, and `switch` even calls that a success.
        among = lambda: [c for c in gitinfo.status(top)["changes"] if c["path"] in incoming]
        if done.returncode == 0 and not among():
            return
        stuck = [p for p in incoming if self._blob(top, p) != gitinfo.read(top, "rev-parse", "--verify", "-q", f"{target}:{p}")]
        if onto:
            self._run(top, "symbolic-ref", "HEAD", f"refs/heads/{repo.branch}")
        if head:
            self._run(top, "reset", "-q", "--pathspec-from-file=-", "--pathspec-file-nul", stdin="\0".join(incoming))  # what git has noted, not the files
        written = among()  # none of these had a change of the member's own (looked at above): it is git's work, whole or cut off
        for change in written:
            if change["status"] == "added":
                (top / change["path"]).unlink(missing_ok=True)
        for change in written:
            if change["status"] != "added":
                self._run(top, "restore", "--", change["path"])  # from the index, which is HEAD here: with --source git keeps the old size and calls the file changed
        broken, said = [c["path"] for c in among()], next(iter(_detail(done).splitlines()), "")
        named = f" ({_names(stuck)})" if stuck and (written or len(stuck) < len(incoming) or len(stuck) == 1) else ""
        raise Refused(f"The folder could not be brought up to date: a file may be open in another program{named}, or the disk may be full." + (f" Git says: \u201c{said[:200]}\u201d." if said else "")
                      + (f" {_names(broken)} could not be put back: make room, then in a terminal in the module's folder run git restore {' '.join(f'{chr(34)}{p}{chr(34)}' for p in broken[:4])}." if broken else
                         " Nothing was changed. Close the file, then press again."), code, detail=_detail(done), files=stuck)

    @staticmethod
    def _blob(top: Path, path: str) -> str | None:
        return gitinfo.read(top, "hash-object", "--", path) if (top / path).is_file() else None

    def _free(self, repo: module_repo.Repo) -> None:
        """Another git program is at work here, or was stopped halfway. Said before anything is done or paid for."""
        lock = Path(gitinfo.read(repo.path, "rev-parse", "--absolute-git-dir") or repo.path) / "index.lock"
        for _ in range(20):
            if not lock.exists():
                return
            time.sleep(0.1)
        raise Refused(f"Another git program is working in this folder, or was stopped halfway. Close it and press again. If this stays, delete the file {lock}. Nothing was changed.", "locked")

    def _told_after_pull(self, repo: module_repo.Repo) -> tuple[str, dict | None, set[str], str | None]:
        """What the module's checks say about the version that came in. The update is done by now, so nothing here may stop it."""
        try:
            checks = self._checks(repo.path)
            failing = self._failing(repo.path, checks)
        except (OSError, subprocess.SubprocessError):
            return " Its checks could not be run on this computer, so try the module before you go on.", None, set(), None
        if not failing:
            return "", checks, failing, None
        lacking = sorted(set(re.findall(r"No module named '(\w+)", checks["output"])) & set(requirement_imports(repo.path)))
        if lacking:
            return (f" This computer does not have {_names(lacking)}, which the module needs, so its checks say nothing yet. In a terminal, go to {repo.path} "
                    f"and run: \"{python_for(repo.path)}\" -m pip install -r requirements.txt"), checks, failing, None
        if module_repo.look(repo.path).changes:
            told = f" The newest version together with your unshared changes fails some of the module's checks: {_names(sorted(failing))}."
        elif gitinfo.changed_between(repo.path, repo.base, "HEAD"):
            told = f" This version fails some of the module's checks: {_names(sorted(failing))}."
        else:
            told = (f" The team's version fails some of its own checks: {_names(sorted(failing))}. That is nobody's fault here: two shared changes can each "
                    "work alone and still disagree. You can go on working and share as usual.")
        return told + " To repair it, ask the Builder.", checks, failing, _repair(failing)

    def combine(self, project_id: str) -> dict:
        with self._held(project_id):
            repo = self._fresh(project_id, "combine")
            before = gitinfo.head(repo.path)
            both, refs = before, repo.missing
            for ref in refs:
                clean, tree, clashes = module_repo.trial_merge(repo.path, both, ref)
                if not clean:
                    raise Refused(f"The team's work could not be combined with yours{f' ({_names(clashes)})' if clashes else ''}. Nothing was changed. {_by_hand(repo)}", "cannot_combine", files=clashes)
                both = self._must(repo.path, "commit-tree", tree, "-p", both, "-p", ref, "-m", _combining(repo, ref))
            self._move(repo, both, "cannot_combine")
            files = gitinfo.changed_between(repo.path, before, "HEAD")
            twice = self._written_twice(repo, before, refs)
            checks = self._checks(repo.path)
            failing = self._failing(repo.path, checks)
            before_us = failing & self._failing_in(project_id, repo, repo.base) if failing else set()
            self._after_change(project_id, files)
            self._log(project_id, "combine", {"from": before, "to": gitinfo.head(repo.path), "checks_passed": checks["passed"] if checks else None})
        told = ("The team's work and yours are together in this folder" + (" and the module's checks pass" if checks and checks["passed"] else "") + ". "
                + ("Share to send them." if repo.on_default else "Share to update your pull request.") if not failing - before_us else
                f"The two merged without a conflict, but together they fail the module's checks: {_names(sorted(failing - before_us))}. Ask the Builder to fix it before you share.")
        return self._answer(project_id, "combine", " ".join([told + _already(before_us), *_said_twice(twice)]), files=files, checks=checks, failing=sorted(failing),
                            request=_repair(failing, twice))

    @staticmethod
    def _written_twice(repo: module_repo.Repo, before: str, refs: list[str]) -> dict[str, list[str]]:
        """{file: names both people gave to something of their own}, in the files both changed."""
        text = lambda ref, path: gitinfo.read(repo.path, "show", f"{ref}:./{path}") or ""
        theirs = {p: ref for ref in refs for p in gitinfo.changed_between(repo.path, f"{before}...{ref}")}
        mine = {p for ref in refs for p in gitinfo.changed_between(repo.path, f"{ref}...{before}")}
        found = {p: combine_versions.written_twice(text("HEAD", p), text(before, p), text(theirs[p], p)) for p in sorted(mine & set(theirs)) if p.endswith(".py")}
        return {path: names for path, names in found.items() if names}

    def resolve(self, project_id: str) -> dict:
        """Both changed the same lines: an agent combines the two versions in a copy of the repository. The member's folder takes
        the result over; what the two together still fail goes to the Builder, as after `combine`: "ask a teammate" left a student with nothing to do
        (live, 2026-12-29). Nothing is shared before the checks pass. When a part would be lost, or no agent can be asked for the first combination, nothing changed."""
        with self._held(project_id):
            repo = self._fresh(project_id, "resolve")
            before, refs, provider = gitinfo.head(repo.path), repo.missing, self.builder.w.providers[self.builder.w.default_provider]
            with self._copy(project_id, repo, "combine", "HEAD") as folder:
                choices, checks, by_agents, failing, together = self._combine_in(folder, repo, provider, project_id)
                done = gitinfo.head(folder)
                self._move(repo, done, "cannot_resolve")
            files = gitinfo.changed_between(repo.path, before, "HEAD")
            twice, nothing = self._written_twice(repo, before, refs), not gitinfo.changed_between(repo.path, repo.base, "HEAD")
            self._after_change(project_id, files)
            self._log(project_id, "resolve", {"from": before, "to": done, "files": repo.clashes, "choices": choices})
        who = "The agents combined your version and the team's" if by_agents else "Your version and the team's are kept together"
        told = (f"{who} in {_names(repo.clashes)}" + (", and the module's checks pass" if checks and not failing else "") + ". "
                + (f"These checks fail, as they did before you combined: {_names(sorted(failing - together))}. " if failing - together else "")
                + (f"Together they fail the module's checks: {_names(sorted(together))}. Ask the Builder to fix it before you share. " if together else "") +
                (f"Your branch has nothing any more that the team does not have, so there is nothing to share. Get latest to go back to {repo.default}." if nothing and not repo.on_default else
                 "Try the module and look at the changes") + ("" if nothing and not repo.on_default else "." if together else ", then share to send them." if repo.on_default else ", then share to update your pull request."))
        return self._answer(project_id, "resolve", told, files=files, checks=checks, choices=[*choices, *_said_twice(twice)], failing=sorted(failing),
                            request=_repair(failing, twice))

    def _combine_in(self, folder: Path, repo: module_repo.Repo, provider, project_id: str) -> tuple[list[str], dict | None, bool, set[str], set[str]]:
        """(choices, checks, whether agents wrote it, the checks that fail, those of them that only the two together fail)"""
        python = python_for(repo.path)  # the copy has no environment of its own
        module, chosen, asked, checks, by_agents, written = folder / repo.prefix, [], [], None, False, []
        told_of = lambda: list(dict.fromkeys([*chosen, *combine_versions.notes(written, {f["path"]: (folder / f["path"]).read_text(encoding="utf-8") for f in written})]))
        for ref in repo.missing:
            merged = self._run(folder, *gitinfo.MERGING, "merge", "--no-commit", "--no-ff", "--no-autostash", ref)
            clashes = [p for p in (gitinfo.read(folder, "diff", "--name-only", "--diff-filter=U", "-z") or "").split("\0") if p]
            files = []
            for path in clashes:
                start, mine, theirs = (gitinfo.git(folder, "show", f":{stage}:{path}") for stage in (1, 2, 3))
                if mine.returncode or theirs.returncode or any(c in mine.stdout + theirs.stdout for c in "\0\ufffd"):  # \ufffd: letters that are not UTF-8
                    chosen += self._keep_both(folder, path, mine.returncode == 0, theirs.returncode == 0, start.returncode == 0, repo, ref)
                    continue
                files.append({"path": path, "start": start.stdout if start.returncode == 0 else "", "mine": mine.stdout, "theirs": theirs.stdout})
            added = {f["path"]: combine_versions.both_added(**f) for f in files}
            left = [f for f in files if added[f["path"]] is None]
            if sum(len(f["start"] + f["mine"] + f["theirs"]) for f in left) > combine_versions.MAX_CHARS:
                raise Refused(f"{_names(clashes)} are too large for the agents to combine at once. Nothing was changed. {_by_hand(repo)}", "cannot_resolve", files=clashes)
            if files:
                subjects = lambda *range_: "; ".join(c["subject"] for c in gitinfo.commits(folder, *range_, limit=8)) or "(no message)"
                told = f"MINE: {subjects('HEAD', '--not', ref)}\nTHEIRS: {subjects(ref, '--not', 'HEAD')}"
                self._put(folder, {path: text for path, text in added.items() if text is not None})
                if left:
                    by_agents, chosen, written = True, chosen + self._write_combined(folder, provider, project_id, left, told, repo), written + left
                asked.append((files, told))
            if marked := [p for p in clashes if (folder / p).is_file() and MARKS.search((folder / p).read_text(encoding="utf-8", errors="replace"))]:
                raise Refused(f"Git could not take the two versions of {_names(marked)} apart. Nothing was changed. {_by_hand(repo)}", "cannot_resolve", files=marked)
            self._must(folder, "commit", "--allow-empty", "--no-verify", "-q", "-m", _combining(repo, ref))
            if gitinfo.read(folder, "merge-base", "--is-ancestor", ref, "HEAD") is None:  # git never started: an empty commit is not a combination
                raise Refused(f"Git could not put the two versions together on this computer. Nothing was changed. Git says: {_detail(merged)[-200:] or 'nothing'}", "cannot_resolve", detail=_detail(merged))
        checks = self._checks(module, python)
        failing = self._failing(module, checks, python)
        # What the team's version or one's own already fails is not made by combining them: no second call to the model for it.
        before = self._failing_in(project_id, repo, repo.base) if failing else set()
        if failing - before:
            before |= self._failing(repo.path, self._checks(repo.path))
        if failing - before and asked:  # each half worked alone: one more try, told how they fail together
            files, told = asked[-1]
            # Git had no conflict in the test that fails now: "my tab is the last one" was true until a teammate's tab came in (live, 2026-12-29).
            broken = {name.split(" ")[0] for name in failing - before}
            tests = [{"path": path.relative_to(folder).as_posix(), "start": text, "mine": text, "theirs": text} for path in sorted((module / "tests").rglob("*.py"))
                     if test_edits.test_names(text := path.read_text(encoding="utf-8", errors="replace")) & broken]
            tests = [f for f in tests if f["path"] not in {c["path"] for c in files} and len(f["start"]) < 30_000][:4]
            try:
                chosen = [*chosen, *self._write_combined(folder, provider, project_id, [*files, *tests], told, repo, "\n".join([
                    f"To repair: {', '.join(sorted(failing - before))}", *([f"Failing before, leave as it is: {', '.join(sorted(failing & before))}"] if failing & before else []),
                    checks["output"]])[:6_000])]
            except Refused:  # no credit, or an answer that loses something: the first combination stands, and the Builder goes on from it
                return told_of(), checks, by_agents, failing, failing - before
            by_agents = True
            self._put(folder, {f["path"]: f["start"] for f in tests
                               if not combine_versions.same_test(f["start"], (folder / f["path"]).read_text(encoding="utf-8"), broken)})
            self._must(folder, "commit", "-q", "--allow-empty", "--no-verify", "-m", "Make both parts work together")
            checks = self._checks(module, python)
            failing = self._failing(module, checks, python)
        return told_of(), checks, by_agents, failing, failing - before

    def _keep_both(self, folder: Path, path: str, mine: bool, theirs: bool, started: bool, repo: module_repo.Repo, ref: str) -> list[str]:
        """A clash no agent can write a version for: one of the two deleted or renamed the file, or it is a picture or a table that is not
        UTF-8. Nothing is lost, and the people are told what is there now."""
        if not mine and not theirs:  # both gave it another name: git lists the old name and each new one
            self._must(folder, "rm", "-q", "--cached", "--ignore-unmatch", "--", path)
            return []
        if mine and theirs:
            self._must(folder, "checkout", "--ours", "--", path)
            at, who = Path(path), history.slug(self._identity(repo.path) or "mine", 24)
            names = [f"{at.with_suffix('').as_posix()}-{who}{f'-{n}' if n > 1 else ''}{at.suffix}" for n in range(1, 100)]
            ours = next(name for name in names if not (folder / name).exists() or (folder / name).read_bytes() == (folder / path).read_bytes())
            shutil.copyfile(folder / path, folder / ours)
            self._must(folder, "checkout", "--theirs", "--", path)
            self._must(folder, "add", "--", path, ours)
            return [f"{path}: both of you changed it, and it is not a text the agents can combine. The team's is used; yours is beside it as {ours}. Ask the Builder to use the one you want."]
        # From the commit, not from what git noted for the clash: for a file both renamed that is a mixture with conflict marks in it.
        whose = "HEAD" if mine else ref
        self._must(folder, "checkout", *([whose] if gitinfo.read(folder, "rev-parse", "--verify", "-q", f"{whose}:{path}") else ["--ours" if mine else "--theirs"]), "--", path)
        self._must(folder, "add", "--", path)
        if not started:
            return [f"{path}: the two of you moved or renamed the same file differently, so this one is kept too. Ask the Builder to take out the one you do not want."]
        return [f"{path}: {'the team' if mine else 'you'} took it out and {'you' if mine else 'the team'} changed it, so it is kept. Ask the Builder to take it out if you both want that."]

    def _write_combined(self, folder: Path, provider, project_id: str, files: list[dict], told: str, repo: module_repo.Repo, failure: str = "") -> list[str]:
        try:
            combined, choices, errors = combine_versions.ask(provider, project_id, files, told, failure)
        except Exception as error:  # no key, no credit, no connection: the member can still do it by hand
            raise Refused(f"The agents could not be asked: {str(error)[:200].rstrip('.')}. Nothing was changed. {_by_hand(repo)}", "cannot_resolve", files=[f["path"] for f in files]) from error
        if errors:
            raise Refused(f"The agents could not combine both versions without losing something ({errors[0]}). Nothing was changed. {_by_hand(repo)}", "cannot_resolve", files=[f["path"] for f in files])
        self._put(folder, combined)
        return choices

    def _put(self, folder: Path, combined: dict[str, str]) -> None:
        for path, content in combined.items():
            (folder / path).write_text(content, encoding="utf-8", newline="\n")
        if combined:
            self._must(folder, "add", "--", *combined)

    @contextmanager
    def _copy(self, project_id: str, repo: module_repo.Repo, name: str, ref: str):
        """The repository at `ref` in a folder of its own among the platform's records, for as long as it is needed."""
        top = Path(gitinfo.read(repo.path, "rev-parse", "--show-toplevel") or repo.path)
        home = self.orchestrator.workspaces.project_dir(project_id) / name
        folder = home / top.name  # named like the member's folder: the module's entry file is found by it
        self._drop_copy(repo.path, home, folder)
        folder.parent.mkdir(parents=True, exist_ok=True)
        self._must(repo.path, "worktree", "add", "--force", "--detach", str(folder), ref)
        try:
            yield folder
        finally:
            self._drop_copy(repo.path, home, folder)

    def _drop_copy(self, path: Path, home: Path, folder: Path) -> None:
        """Remove such a copy: only the platform's own folder, never another worktree of the member."""
        self._run(path, "worktree", "remove", "--force", "--force", str(folder))  # twice: also one that a stopped git left locked
        _remove_tree(home)
        self._run(path, "worktree", "prune")

    # -- share ---------------------------------------------------------------

    def share(self, project_id: str, message: str, paths: list[str], mode: str = "pull_request", title: str = "", description: str = "",
              share_anyway: bool = False) -> dict:
        """`share_anyway`: the member was told what a build handed over unfinished and shares it all the same. It covers
        nothing else: a failure nobody was told about is still refused."""
        if mode not in ("pull_request", "direct"):
            raise ValueError("mode must be pull_request or direct")
        if not isinstance(paths, list) or not all(isinstance(p, str) for p in paths):
            raise ValueError("paths must be a list of files")
        message = str(message or "").strip()[:5_000] or " ".join(title.split())
        with self._held(project_id):
            repo = module_repo.look(self.orchestrator.module_dir(project_id))
            if repo.remote and not repo.in_progress:  # is the pull request merged, did a teammate push? Offline, the push will say so
                self._fetch(repo, project_id)
                repo = module_repo.look(repo.path)
            state = self._describe(project_id, repo=repo)
            self._refuse_unless(state, "share")
            self._free(repo)
            changes = {c["path"]: c for c in state["changes"]}
            unknown = [p for p in paths if p not in changes]
            if unknown and not changes and repo.unpushed and not repo.merged:
                raise Refused("These files are already saved as a commit on this computer, but not sent yet. Send it again.", "nothing_to_share", saved=True)
            if unknown:
                raise Refused(f"{_names(unknown)} {'has' if len(unknown) == 1 else 'have'} no change to share any more. Choose again from the list as it is now.", "nothing_to_share")
            self._refuse_blocked([(p, changes[p]["blocked"]) for p in paths if changes[p]["blocked"]])
            if paths and not message:
                raise ValueError("say in one line what you changed")
            if not paths and (repo.merged or not repo.unpushed):
                raise Refused("Choose at least one file to share.", "nothing_to_share")
            if repo.has_commit:  # commits made elsewhere (an editor, a terminal) go out with this push
                outgoing = gitinfo.changed_between(repo.path, f"{repo.base}...HEAD") if repo.base else [f["path"] for f in module_files(repo.path)]
                self._refuse_blocked([(p, f"{why} and is in a commit that was not sent yet") for p in outgoing if p not in changes and (why := unshareable.reason(repo.path, p))])
            checks = self._checks(repo.path)
            failing = self._failing(repo.path, checks)
            before_us = failing & self._failing_in(project_id, repo, self._started_from(repo)) if failing and repo.base else set()
            points = self._open_points(project_id, checks, failing, before_us)
            ours = sorted(name for name in failing - before_us if not any(_about(point, name) for point in points))
            if ours:
                raise Refused(f"The module's checks fail with your changes, so nothing was shared: {_names(ours)}. Ask the Builder to fix them, or undo the change "
                              f"that broke them.{_already(before_us)}", "checks_failed", checks=checks, failing=ours)
            if points and not share_anyway:
                raise Refused(f"The last build handed the module over with {_plural(len(points), 'open point')}: {_names([_point(p) for p in points]).rstrip('.')}. Share it as it is and "
                              "your team reads there what is open, or ask the Builder to finish it first.", "open_points", checks=checks, open=points)
            notes = "\n".join(_list(title, lines) for title, lines in (("Still open when this was shared", [_point(p) for p in points]),
                                                                       ("Already failing in the team's version, before this change", sorted(before_us))) if lines)
            # Straight to `main` only from `main`: on a work branch it went to that branch, and the answer said "shared with the team".
            # The first commit of an empty repository has nothing to be compared with.
            direct = (mode == "direct" and repo.on_default) or repo.base is None
            branch, started = repo.branch, None
            if not direct and (repo.on_default or self._finished(project_id, repo)):
                branch = started = self._start_branch(repo, title or message or gitinfo.commits(repo.path, "HEAD", limit=1)[0]["subject"])
            if paths:
                try:
                    self._commit(repo.path, paths, f"{message}\n\n{notes}".strip())
                except Refused:
                    if started and gitinfo.read(repo.path, "rev-parse", started) == gitinfo.read(repo.path, "rev-parse", repo.branch):
                        self._must(repo.path, "switch", repo.branch)  # the same commit: the files stay as they are
                        self._must(repo.path, "branch", "-d", started)
                    raise
            self._log(project_id, "share", {"branch": branch, "commit": gitinfo.head(repo.path), "paths": paths, "mode": "direct" if direct else mode})
            known, had = bool(repo.own) and not started, self._records(project_id).get(branch, {}).get("url")
            if not direct:
                self._remember(project_id, branch, title=" ".join(title.split()) or None, description=description.strip() or None, message=message or None, notes=notes)
            self._push(repo, branch)
            request = self._open_pull_request(project_id, module_repo.look(repo.path)) if not direct else None
            left = len(changes) - len(paths)
        told = "Your changes are shared with the team." if direct else (
            "Your pull request is up to date." if request["created"] and known and had in (None, request["url"]) else "Your pull request is open." if request["created"] else
            "Your changes are on GitHub, in the branch you shared before." if request["url"] and known else "Your changes are on GitHub. Open the pull request there: its text is filled in." if request["url"] else request["message"])
        told += f" {_plural(left, 'change')} you did not choose {'stays' if left == 1 else 'stay'} on this computer." if left else ""
        told += (f" Still open: {_names([_point(p) for p in points])}." if points else "") + _already(before_us)
        if notes and request and request["created"] and known:
            told += " The pull request keeps the text it was opened with, so tell your teammates."
        return self._answer(project_id, "share", told, files=paths, checks=checks, commit=gitinfo.head(repo.path), branch=branch)

    @staticmethod
    def _started_from(repo: module_repo.Repo) -> str:
        """The team's version this work was made on. The newest one may be repaired, or broken, since."""
        start = gitinfo.read(repo.path, "merge-base", "HEAD", repo.base) if repo.has_commit else None
        merged = repo.merged or not repo.ahead  # by a squash, which leaves the two apart: the team's version has this work
        return repo.base if not start or (merged and start != gitinfo.head(repo.path)) else start

    def _open_points(self, project_id: str, checks: dict | None, failing: set[str], before_us: set[str]) -> list[dict]:
        """What the last finished build or change left open and is still open: its test does not pass now, and it is not the team's."""
        finished = [e for run in self.orchestrator.store.list() if run.project_id == project_id for e in run.events
                    if e.type in ("build.completed", "revision.completed")]
        last = sorted(finished, key=lambda e: e.created_at)[-1] if finished else None  # of two with the same time (a coarse clock), the later one
        passing = {t["name"] for t in (checks or {}).get("tests") or [] if t["status"] == "ok"} - {name.split(" ")[0] for name in failing}
        return [{"test": str(p.get("test") or ""), "says": " ".join(str(p.get("says") or "").split())[:300]} for p in (last.data.get("open") or [] if last else [])
                if not any(_about(p, name) for name in passing | before_us)]

    def _finished(self, project_id: str, repo: module_repo.Repo) -> bool:
        """The branch's pull request was merged: what comes now belongs in a new one."""
        return repo.merged and bool(repo.own or repo.branch in self._records(project_id))

    def _start_branch(self, repo: module_repo.Repo, title: str) -> str:
        who = history.slug(self._identity(repo.path) or "work", 24)
        name = wanted = f"{who}/{history.slug(title)}"
        taken = set((gitinfo.read(repo.path, "for-each-ref", "--format=%(refname)", "refs/heads", f"refs/remotes/{repo.remote}") or "").splitlines())
        taken = {re.sub(r"^refs/(heads|remotes/[^/]+)/", "", ref) for ref in taken}
        if who in taken:  # git cannot have both `bob` and `bob/...`
            name = wanted = wanted.replace("/", "-")
        for n in range(2, 100):
            if name not in taken:
                break
            name = f"{wanted}-{n}"
        # After a merge the new branch starts at the team's version, so the pull request shows only what is new. Git takes the
        # uncommitted files along, or refuses without touching them; then it starts from the folder as it is.
        if not repo.on_default and self._run(repo.path, "switch", "--no-track", "-c", name, repo.base).returncode == 0:
            return name
        self._must(repo.path, "switch", "-c", name)
        return name

    def _commit(self, folder: Path, paths: list[str], message: str) -> None:
        """A commit of exactly these files, whatever else is changed or staged. They are listed in a file: a first version
        can have more names than a Windows command line takes."""
        listed = tempfile.NamedTemporaryFile("wb", suffix=".paths", delete=False)
        try:
            with listed:
                listed.write("\0".join(paths).encode("utf-8"))
            chosen = (f"--pathspec-from-file={listed.name}", "--pathspec-file-nul")
            self._must(folder, "add", "-A", *chosen)
            self._must(folder, "commit", "-q", "--only", *chosen, "-F", "-", stdin=message + "\n")
        finally:
            Path(listed.name).unlink(missing_ok=True)

    def _push(self, repo: module_repo.Repo, branch: str) -> None:
        """`saved` in the refusals: the commit is made, so the file list a member still has open no longer holds."""
        url = gitinfo.read(repo.path, "config", f"remote.{repo.remote}.url") or ""
        saved = "Your changes are saved as a commit on this computer, but not sent yet"
        try:
            done = self._run(repo.path, "push", "--porcelain", "-u", repo.remote, f"HEAD:refs/heads/{branch}", timeout=NETWORK_TIMEOUT, network=url)
        except Refused as error:
            raise Refused(f"{saved}. {error}", error.code, saved=True) from error
        if done.returncode == 0:
            return
        if not self._fetch(repo):  # the remote answers, so it was not the connection: did someone push first?
            if gitinfo.read(repo.path, "rev-parse", "--verify", "-q", f"refs/remotes/{repo.remote}/{branch}") == gitinfo.head(repo.path):
                return  # it had arrived; only the answer was lost
            now = module_repo.look(repo.path)
            if now.own_behind or (now.on_default and now.behind):
                raise Refused(f"A teammate shared first. {saved}: combine their work with yours, then share again.", "teammate_first", saved=True)
            said = _remote_says(done)
            raise Refused(f"{saved}: GitHub did not accept them. " + (f"It says: \u201c{said}\u201d. " if said else "")
                          + f"The branch may be protected (then use a pull request), or you may not have write access. {SIGN_IN}",
                          "push_refused", detail=_detail(done), saved=True)
        failure = self._no_answer(url, done)
        raise Refused(f"{saved}. {failure} Then share again.", failure.code, **failure.data, saved=True)

    # -- pull requests -------------------------------------------------------

    def share_draft(self, project_id: str) -> dict:
        """Commit and pull request text, by code, from the finished runs behind the changes in the folder."""
        state = self._describe(project_id)
        record = self._records(project_id).get(state.get("work_branch") or "") or {}
        if not state["changes"] and state.get("unpushed") and record.get("title"):  # committed but never sent: the text it was given then
            return {"message": record["title"], "title": record["title"], "description": record.get("description") or "", "paths": []}
        runs = [r for r in self.orchestrator.store.list() if r.project_id == project_id
                and any(e.type in ("build.completed", "revision.completed") for e in r.events)]
        last = max((entry["at"] for entry in self._read(project_id, "team.json", {}).get("log", []) if entry["action"] == "share"), default="")
        recent = [r for r in runs if any(e.created_at > last for e in r.events if e.type in ("build.completed", "revision.completed"))]
        changed = {c["path"] for c in state["changes"]}
        wrote = [r for r in sorted(runs, key=lambda r: r.updated_at) if set(history.summary(r)["files"]) & changed]
        # Only edits by hand since the last share: an old run's text would describe something else.
        return history.draft([r for r in wrote if r in recent], state["changes"])

    def _pull_request(self, project_id: str, repo: module_repo.Repo) -> dict | None:
        """The pull request of the work branch that is checked out; None before the branch is on the remote."""
        record = self._records(project_id).get(repo.branch)
        if not record and not repo.own:
            return None
        record = record or {}
        page = module_repo.github_page(repo.remote_url)
        url = record.get("url") or (self._compare_url(page, repo, record) if page else None)
        return {"branch": repo.branch, "url": url, "created": bool(record.get("url")), "merged": repo.merged, "empty": repo.empty, "pushed": bool(repo.own),
                "message": None if page else "The branch is pushed. Open a pull request for it on your git host."}

    def _notice_pull_request(self, project_id: str, repo: module_repo.Repo) -> None:
        """Without GitHub's tool the person opens the pull request on GitHub's page, and nothing says so here. GitHub lists every
        pull request as a ref of the repository: the newest one that holds what the branch holds there is this branch's own."""
        page = module_repo.github_page(repo.remote_url)
        if not page or repo.on_default or not repo.own or self._records(project_id).get(repo.branch, {}).get("url"):
            return
        try:
            listed = self._run(repo.path, "ls-remote", repo.remote, "refs/pull/*/head", timeout=NETWORK_TIMEOUT, network=repo.remote_url or "")
        except Refused:
            return  # it is asked again next time
        sent = gitinfo.read(repo.path, "rev-parse", repo.own)
        numbers = [int(ref.split("/")[2]) for commit, _, ref in (line.partition("\t") for line in (listed.stdout or "").splitlines()) if commit == sent]
        if listed.returncode == 0 and numbers:
            self._remember(project_id, repo.branch, url=f"{page}/pull/{max(numbers)}")

    @staticmethod
    def _compare_url(page: str, repo: module_repo.Repo, record: dict) -> str:
        """GitHub's own "open a pull request" page with the text filled in, so no token is needed."""
        title = record.get("title") or (record.get("message") or "").split("\n")[0]
        base = f"{page}/compare/{quote(repo.default, safe='/')}...{quote(repo.branch, safe='/')}?expand=1" + (f"&title={quote(title[:200], safe='')}" if title else "")
        body, room = _body(record), URL_LIMIT - len(base) - len("&body=")
        if len(quote(body, safe="")) > room:
            low, high = 0, len(body)
            while low < high:
                middle = (low + high + 1) // 2
                low, high = (middle, high) if len(quote(body[:middle] + "\n…", safe="")) <= room else (low, middle - 1)
            body = body[:low] + "\n…"
        return base + (f"&body={quote(body, safe='')}" if body else "")

    def _open_pull_request(self, project_id: str, repo: module_repo.Repo) -> dict:
        """With the GitHub command line tool signed in, the pull request is created right away; else the page that does it."""
        page, record = module_repo.github_page(repo.remote_url), self._records(project_id).get(repo.branch, {})
        if page and shutil.which("gh"):  # asked every time: the one that is known may be closed or merged by now
            url = self._gh(repo.path, "pr", "view", repo.branch, "--repo", page, "--json", "url,state", "--jq", 'select(.state == "OPEN") | .url')
            if url is None and record.get("url"):  # no answer: keep the address that is known
                return self._pull_request(project_id, repo)
            if not url:
                url = self._gh(repo.path, "pr", "create", "--repo", page, "--base", repo.default, "--head", repo.branch, "--title",
                               (record.get("title") or (record.get("message") or repo.branch).split("\n")[0])[:250], "--body-file", "-", stdin=_body(record))
            if url and url.startswith("https://"):
                self._remember(project_id, repo.branch, url=url.splitlines()[-1])
        return self._pull_request(project_id, repo)

    @staticmethod
    def _gh(folder: Path, *args: str, stdin: str = "") -> str | None:
        """GitHub's own tool uses the member's own sign-in; whatever it cannot do, the page in the browser can."""
        try:
            done = subprocess.run(["gh", *args], cwd=folder, input=stdin, capture_output=True, encoding="utf-8", errors="replace", timeout=60,
                                  env=gitinfo.environment(GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", NO_COLOR="1"),
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.strip() if done.returncode == 0 else None

    # -- teammates' branches -------------------------------------------------

    def branches(self, project_id: str, fetch: bool = False) -> list[dict]:
        repo = self._repo_for_review(project_id)
        if fetch and (error := self._fetch(repo, project_id)):
            raise Refused(error, "no_answer")
        if not repo.base:
            return []
        mine = gitinfo.read(repo.path, "config", "user.email")
        items = []
        for ref in (gitinfo.read(repo.path, "for-each-ref", "--sort=-committerdate", "--format=%(refname)", f"refs/remotes/{repo.remote}") or "").splitlines():
            branch = ref.removeprefix(f"refs/remotes/{repo.remote}/")
            if branch == "HEAD" or ref in (repo.base, repo.own):
                continue
            work = gitinfo.commits(repo.path, ref, "--not", repo.base, limit=200)
            authors = set((gitinfo.read(repo.path, "log", "--no-merges", "--format=%ae", ref, "--not", repo.base) or "").split())
            if not work or authors == {mine} or module_repo.is_merged(repo.path, ref, repo.base):
                continue
            items.append({"branch": branch, "author": work[-1]["author"], "subject": work[0]["subject"], "when": work[0]["when"], "ahead": len(work),
                          "files": gitinfo.changed_between(repo.path, f"{repo.base}...{ref}"), "mergeable": module_repo.trial_merge(repo.path, repo.base, ref)[0]})
        return items

    def review(self, project_id: str, branch: str) -> dict:
        """Check out a teammate's branch in a folder of its own among the platform's records, run its checks and start its
        preview. The member's folder, with whatever is unfinished in it, is not involved."""
        repo = self._repo_for_review(project_id)
        ref = f"refs/remotes/{repo.remote}/{branch}"
        with self._locks[str(repo.path)]:
            error = self._fetch(repo, project_id)
            if gitinfo.read(repo.path, "check-ref-format", ref) is None or gitinfo.read(repo.path, "rev-parse", "--verify", "-q", f"{ref}^{{commit}}") is None:
                raise Refused(f"There is no branch '{branch}' on GitHub (it may be merged and deleted). Reload the list.", "no_such_branch")
            self.end_review(project_id)
            # Named like the member's folder: the module's entry file is found by the folder's name.
            top = Path(gitinfo.read(repo.path, "rev-parse", "--show-toplevel") or repo.path)
            folder = self.orchestrator.workspaces.project_dir(project_id) / "review" / top.name
            folder.parent.mkdir(parents=True, exist_ok=True)
            self._must(repo.path, "worktree", "add", "--force", "--detach", str(folder), ref)
            module = folder / repo.prefix
            record = {"branch": branch, "folder": str(folder), "path": str(module), "commit": gitinfo.head(folder)}
            self._write(project_id, "review.json", record)
        checks = self._checks(module)
        preview = self.previews.start(self._review_key(project_id), module, folder.parent / "logs") if module.is_dir() else None
        files = gitinfo.changed_between(module, f"{repo.base}...HEAD") if repo.base else []
        result = {**record, "fetch_error": error, "files": files, "commits": gitinfo.commits(module, "HEAD", *(["--not", repo.base] if repo.base else [])),
                  "checks": checks, "preview": preview}
        self._write(project_id, "review.json", {**record, "checks_passed": checks["passed"] if checks else None})
        self._log(project_id, "review", {"branch": branch, "commit": record["commit"], "checks_passed": checks["passed"] if checks else None})
        return result

    def end_review(self, project_id: str) -> bool:
        """Remove the review's folder: only the one the platform made, never another worktree the member has."""
        project = self.orchestrator.projects.get(project_id)
        record = self._read(project_id, "review.json", None)
        self.previews.stop(self._review_key(project_id))
        home = self.orchestrator.workspaces.project_dir(project_id) / "review"
        if not record and not home.exists():
            return False
        if project.module_path and Path(project.module_path).is_dir():  # without a record: the platform was stopped while it made the copy
            for folder in [Path(record["folder"])] if record else [p for p in home.iterdir() if p.is_dir()]:
                self._drop_copy(Path(project.module_path), home, folder)
        _remove_tree(home)
        (self.orchestrator.workspaces.project_dir(project_id) / "review.json").unlink(missing_ok=True)
        return True

    def _review_state(self, project_id: str) -> dict | None:
        record = self._read(project_id, "review.json", None)
        if not record:
            return None
        return {**record, "preview": self.previews.status(self._review_key(project_id), Path(record["path"]))}

    @staticmethod
    def _review_key(project_id: str) -> str:
        return f"{project_id}:review"

    def _repo_for_review(self, project_id: str) -> module_repo.Repo:
        project = self.orchestrator.projects.get(project_id)
        self._need_git()
        if not self.orchestrator.is_external(project):
            raise Refused("This module lives only on this computer. Publish it to a GitHub repository first.", "not_linked")
        repo = module_repo.look(Path(project.module_path))
        if not repo.repo or not repo.remote:
            raise Refused("This module's folder is not connected to a shared repository.", "no_repository")
        return repo

    # -- steps ---------------------------------------------------------------

    @contextmanager
    def _held(self, project_id: str):
        """The project's write lock, for as long as git changes the folder. Refused while an agent works or a build waits."""
        self.orchestrator.projects.get(project_id)
        busy = self.builder.busy(project_id, wait=True)
        if busy:
            raise Refused(busy, "busy")
        try:
            self.builder.claim_module(project_id)
        except Refused:
            raise
        except ValueError as error:
            raise Refused(str(error), "busy") from error
        try:
            with self._locks[str(self.orchestrator.module_dir(project_id))]:
                yield
        finally:
            self.builder.release_module(project_id)

    def _fresh(self, project_id: str, action: str) -> module_repo.Repo:
        """The folder's state after asking the remote; refused when the action is not possible in that state."""
        path = self.orchestrator.module_dir(project_id)
        repo = module_repo.look(path)
        if repo.remote and not repo.in_progress and (error := self._fetch(repo, project_id)):
            raise Refused(error, "no_answer")
        repo = module_repo.look(path)
        self._refuse_unless(self._describe(project_id, repo=repo), action)
        self._free(repo)
        return repo

    def _allowed(self, project_id: str, action: str) -> None:
        self._refuse_unless(self._describe(project_id), action)

    @staticmethod
    def _refuse_unless(state: dict, action: str) -> None:
        if not state["actions"][action]["ok"]:
            raise Refused(state["actions"][action]["why"], f"cannot_{action}", **({"files": state["conflicts"]} if state["conflicts"] else {}))

    @staticmethod
    def _refuse_blocked(found: list[tuple[str, str]]) -> None:
        if found:
            raise Refused("Not shared: " + "; ".join(f"{path} {why}" for path, why in found[:5]) + ". Take it out of the list"
                          + (", and keep keys in .env, which stays on your computer." if any(unshareable.SECRET in why for _p, why in found) else "."),
                          "blocked_files", files=[path for path, _why in found])

    def _fetch(self, repo: module_repo.Repo, project_id: str | None = None) -> str | None:
        """Ask the remote what is new. Returns what went wrong in plain words, or None."""
        ask = lambda: self._run(repo.path, "fetch", "--prune", "--no-recurse-submodules", repo.remote, timeout=NETWORK_TIMEOUT, network=url)
        url = gitinfo.read(repo.path, "config", f"remote.{repo.remote}.url") or ""
        try:
            with self._locks[str(repo.path)]:
                done = ask()
                if done.returncode != 0 and project_id and self._drop_leftovers(project_id, repo.path):
                    done = ask()
        except Refused as error:
            return str(error)
        if done.returncode == 0:
            return None
        try:  # the remote lists its branches to this member: it is neither the connection nor the sign-in
            here = self._run(repo.path, "ls-remote", "--heads", repo.remote, timeout=NETWORK_TIMEOUT, network=url).returncode == 0
        except Refused:
            here = False
        if here:
            said = _detail(done).splitlines()
            return ("GitHub answered, but this computer could not store the news: the disk may be full, or another git program was stopped halfway."
                    + (f" Git says: \u201c{said[0][:200]}\u201d" if said else ""))
        return str(self._no_answer(url, done))

    def _drop_leftovers(self, project_id: str, path: Path) -> bool:
        """Copies of a platform that was stopped halfway: one without a commit stops every fetch. The caller holds the folder's lock, so none is in use."""
        records = self.orchestrator.workspaces.project_dir(project_id)
        left = [home for name in ("combine", "base", "review") if (home := records / name).is_dir() and not (name == "review" and (records / "review.json").exists())]
        for home in left:
            for folder in [p for p in home.iterdir() if p.is_dir()]:
                self._drop_copy(path, home, folder)
            _remove_tree(home)
        return bool(left)

    def _checks(self, module: Path, python: str | None = None) -> dict | None:
        """The checks a build runs; None for a module without tests (there is nothing to run)."""
        return self.builder._run_checks(module, None, python) if (module / "tests").is_dir() else None

    @staticmethod
    def _failing(module: Path, checks: dict | None, python: str | None = None) -> set[str]:
        """What fails, by name, so two versions can be compared: "test_ten (test_values.Values)", a test file, or the app."""
        if not checks or checks["passed"]:
            return set()
        names, files = failing_names(checks)
        found = {f"{t['name']} ({t['where']})" for t in checks.get("tests") or [] if t["status"] in ("FAIL", "ERROR", "timeout", "unexpected success") and t["name"] not in files}
        found |= names - {name.split(" ")[0] for name in found} | {name for name in files if name.startswith("test")}
        try:  # the checks look at the app only once every test passes, and a failing test must not hide that it no longer opens
            opened = opens(module, python)
        except subprocess.TimeoutExpired:
            opened = {"passed": False}
        if opened and not opened["passed"]:
            found.add(NOT_OPENING)
        if not found and DRAWN_FAIL in checks["output"] and CONTROLS_FAIL not in checks["output"] and "columns of different lengths" not in checks["output"]:
            return set()  # it works; a plot that is hard to read is no reason to keep it from the team
        return found or {NOT_WORKING if CONTROLS_FAIL in checks["output"] else NOT_RUNNING}

    def _failing_in(self, project_id: str, repo: module_repo.Repo, ref: str) -> set[str]:
        """What a version of the team fails, tried in a copy with the Python the member's folder uses."""
        python = python_for(repo.path)
        with self._copy(project_id, repo, "base", ref) as folder:
            return self._failing(folder / repo.prefix, self._checks(folder / repo.prefix, python), python)

    def _after_change(self, project_id: str, files: list[str]) -> None:
        """A running preview keeps the code it loaded, so it is started again on the new files."""
        if files:
            self.previews.refresh(project_id, self.orchestrator.module_dir(project_id), self.orchestrator.workspaces.project_dir(project_id))

    def _answer(self, project_id: str, action: str, message: str, **details) -> dict:
        checks = details.pop("checks", None)
        return {**self._describe(project_id), "done": {"action": action, "message": message, **details, "checks": checks}}

    # -- running git ---------------------------------------------------------

    def _need_git(self) -> None:
        if not gitinfo.installed():
            raise Refused(NO_GIT, "git_missing")

    @staticmethod
    def _run(folder: Path, *args: str, timeout: float = LOCAL_TIMEOUT, stdin: str | None = None, network: str | None = None) -> subprocess.CompletedProcess:
        extra, options = {}, ()
        if network is not None:
            options = ("-c", "http.lowSpeedLimit=1000", "-c", "http.lowSpeedTime=30")
            ssh = os.environ.get("GIT_SSH_COMMAND") or gitinfo.read(folder, "config", "core.sshCommand") or "ssh"
            extra["GIT_SSH_COMMAND"] = f"{ssh} -o BatchMode=yes -o ConnectTimeout=15"
        try:
            return gitinfo.git(folder, *options, *args, timeout=timeout, stdin=stdin, **extra)
        except subprocess.TimeoutExpired as error:
            raise Refused("Git took too long to answer and was stopped. Check your connection and try again.", "timeout") from error
        except gitinfo.GitMissing as error:
            raise Refused(NO_GIT, "git_missing") from error

    def _must(self, folder: Path, *args: str, stdin: str | None = None) -> str:
        done = self._run(folder, *args, stdin=stdin)
        if done.returncode != 0:
            said = _detail(done).splitlines()
            raise Refused(f"Git could not do this step ({args[0]}). Nothing was sent." + (f" It says: \u201c{said[-1][:200]}\u201d" if said else ""),
                          "git_failed", detail=_detail(done))
        return done.stdout.strip()

    @staticmethod
    def _no_answer(url: str, done: subprocess.CompletedProcess) -> Refused:
        """Git gives one exit code for "offline", "no access" and "no such repository": whether the host answers tells them apart."""
        where = module_repo.host(url)
        if where is None:
            return Refused("The shared repository could not be read. Check its address.", "no_answer", detail=_detail(done))
        try:
            socket.create_connection(where, timeout=4).close()
        except OSError:
            return Refused(f"{where[0]} could not be reached. Check your internet connection and try again.", "no_answer", detail=_detail(done))
        return Refused(f"{where[0]} did not let you in: the address may be wrong, or git is not signed in on this computer. {SIGN_IN}", "sign_in", detail=_detail(done))

    # -- records -------------------------------------------------------------

    def _records(self, project_id: str) -> dict:
        return self._read(project_id, "team.json", {}).get("pull_requests", {})

    def _remember(self, project_id: str, branch: str, **facts) -> None:
        data = self._read(project_id, "team.json", {})
        record = data.setdefault("pull_requests", {}).setdefault(branch, {})
        record.update({key: value for key, value in facts.items() if value is not None})
        self._write(project_id, "team.json", data)

    def _log(self, project_id: str, action: str, facts: dict) -> None:
        data = self._read(project_id, "team.json", {})
        data["log"] = (data.get("log", []) + [{"at": datetime.now(timezone.utc).isoformat(), "action": action, **facts}])[-200:]
        self._write(project_id, "team.json", data)

    def _read(self, project_id: str, name: str, default):
        try:
            return json.loads((self.orchestrator.workspaces.project_dir(project_id) / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    def _write(self, project_id: str, name: str, data: dict) -> None:
        path = self.orchestrator.workspaces.project_dir(project_id) / name
        path.with_suffix(".tmp").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        path.with_suffix(".tmp").replace(path)


def _names(paths: list[str], limit: int = 4) -> str:
    return ", ".join(paths[:limit]) + (f" and {len(paths) - limit} more" if len(paths) > limit else "")


def _untracked(folder: Path, paths) -> list[str]:
    """Those of `paths` that are in the folder although git does not have them. Two names that differ only in capitals are one file on a Mac or Windows."""
    if not paths:
        return []
    tracked = {p.lower() for p in (gitinfo.read(folder, "ls-files", "-z") or "").split("\0")}
    here = [p for p in paths if p.lower() not in tracked and ((Path(folder) / p).exists() or (Path(folder) / p).is_symlink())]
    # A folder of the team that became a file: only what git does not have in it is somebody's own.
    return sorted(p for p in here if not (Path(folder) / p).is_dir() or gitinfo.read(folder, "ls-files", "--others", "--", p))


def _one_file(paths: list[str]) -> tuple[str, str] | None:
    """Two paths that are the same but for capitals."""
    seen = {}
    return next(((seen[p.lower()], p) for p in paths if seen.setdefault(p.lower(), p) != p), None)


def _said_twice(twice: dict[str, list[str]]) -> list[str]:
    return [f"{path}: both of you wrote {_names(names)}, and only the later one counts. Ask the Builder to keep both." for path, names in twice.items()]


def _combining(repo: module_repo.Repo, ref: str) -> str:
    return f"Combine with {(repo.base if ref == repo.join else ref).removeprefix('refs/remotes/')}"


def _already(failing: set[str]) -> str:
    return f" Already failing in the team's version, so not because of your changes: {_names(sorted(failing))}." if failing else ""


def _repair(failing: set[str], twice: dict[str, list[str]] | None = None) -> str | None:
    """The change to ask the Builder for, ready to send."""
    tests = sorted(failing - {NOT_OPENING, NOT_RUNNING, NOT_WORKING})
    asks = [f"Make these tests agree with what the module does now: {', '.join(tests)}."] if tests else []
    asks += ["The app does not open. Find out why and make it open again."] if NOT_OPENING in failing else []
    asks += ["The module's checks stop before they are done. Find out why and make them run."] if NOT_RUNNING in failing else []
    asks += ["A learner who presses the buttons and goes from tab to tab meets an error. The module's checks name each place: repair them all."] if NOT_WORKING in failing else []
    asks += [f"In {path} two people each wrote {_names(names)}, and only the later one counts. Keep what both do, under different names, and use the right one in each place."
             for path, names in (twice or {}).items()]
    return " ".join(asks) or None


def _about(point: dict, name: str) -> bool:
    """Whether an open point is about this failing test, however fully the point names it."""
    return name not in (NOT_OPENING, NOT_RUNNING, NOT_WORKING) and name.split(" ")[0] in re.findall(r"\w+", str(point.get("test") or ""))


def _point(point: dict) -> str:
    return ": ".join(part for part in (point["test"], point["says"]) if part)


def _list(title: str, lines: list[str]) -> str:
    return f"## {title}\n\n" + "".join(f"- {line}\n" for line in lines)


def _body(record: dict) -> str:
    """The text of a pull request. What still fails comes first: a long text is cut at its end."""
    return "\n".join(part for part in (record.get("notes"), record.get("description")) if part)


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _detail(done: subprocess.CompletedProcess) -> str:
    """The end of git's own answer, for the details; a name or token in an address is taken out."""
    return re.sub(r"(https?://)[^/@\s]*@", r"\1", (done.stderr or done.stdout).strip())[-600:]


def _remote_says(done: subprocess.CompletedProcess) -> str:
    """The host's own reason for refusing a push: its first "remote:" line with words in it."""
    lines = [re.sub(r"^(?:error|fatal): ", "", line[7:].strip()) for line in _detail(done).splitlines() if line.startswith("remote:")]
    return next((line.rstrip(".")[:200] for line in lines if re.search(r"[A-Za-z]{3}", line)), "")


def _remove_tree(path: Path) -> None:
    """Remove a folder the platform made. Git's object files are read-only, which stops a plain removal on Windows."""
    def writable(function, name, _error):
        os.chmod(name, stat.S_IWRITE)
        function(name)

    if path.exists():
        shutil.rmtree(path, onerror=writable)
