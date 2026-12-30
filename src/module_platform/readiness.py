"""Is this computer ready? What building modules and working as a team need, looked at before anyone starts.

Each of these used to show up in the middle of work: a run that stopped at its first call, team buttons that were off, a pull
request GitHub refused. Every item says in plain words what is missing and how to get it. Reading only, except `sign_in`,
which opens GitHub's own sign-in page in the browser when the developer presses the button. No password, token or key is
read, stored or shown here: only whether git's own helper knows an account.
"""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
from pathlib import Path

from . import gitinfo, module_repo, visual
from .native import refused

NEEDED = ("numpy", "bokeh", "anthropic")  # refused by the computer, these leave nothing to build with
GIT_PAGE, GH_PAGE = "https://git-scm.com/downloads", "https://cli.github.com"


UPDATED = "The platform was updated while it was running, so the agents still work with the old version. Stop it and start it again to use the new one."


def platform_version(root: Path) -> str:
    """The platform's code and settings on disk: by content, so a file that was only touched changes nothing."""
    found = hashlib.sha256()
    for path in sorted(path for folder in ("src/module_platform", "config") for path in (Path(root) / folder).rglob("*")
                       if path.suffix in (".py", ".md", ".json") and "__pycache__" not in path.parts):
        try:
            found.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
        except OSError:  # being replaced right now
            continue
    return found.hexdigest()


def _quiet(*command: str, timeout: float = 15) -> bool:
    """Whether a program exists and ended well. Its output is not kept."""
    try:
        return subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _manager(*arguments: str, timeout: float = 15, **env: str) -> subprocess.CompletedProcess | None:
    """Git Credential Manager, which comes with Git for Windows; None where there is none."""
    try:
        done = gitinfo.git(Path.home(), "credential-manager", *arguments, timeout=timeout, **env)
    except (OSError, subprocess.SubprocessError):
        return None
    return done if done.returncode == 0 else None


def signed_in() -> bool:
    """Git on this computer can answer GitHub: an account in git's own helper, or GitHub's command line tool."""
    listed = _manager("github", "list")
    if listed and listed.stdout.strip():
        return True
    if _quiet("gh", "auth", "status", "--hostname", "github.com"):
        return True
    # Whether the keychain has an entry for github.com; without -g or -w, `security` does not give the password out.
    return sys.platform == "darwin" and _quiet("security", "find-internet-password", "-s", "github.com")


def sign_in() -> bool:
    """GitHub's page opens in the browser; this returns when the developer is done there, or after five minutes."""
    return _manager("github", "login", "--browser", timeout=300, GCM_INTERACTIVE="true") is not None and signed_in()


def _item(name: str, purpose: str, title: str, ok: bool, text: str, **fix) -> dict:
    """`needed`: without it this purpose does not work at all; the others are advice."""
    return {"id": name, "for": purpose, "title": title, "ok": ok, "text": text, "needed": fix.pop("needed", True), **({} if ok else fix)}


def look(key_notice: str | None, provider: str = "claude") -> dict:
    blocked = refused()
    stopped = [name for name in blocked if name in NEEDED]
    items = [
        _item("packages", "build", "Python packages", not blocked,
              f"Windows refuses to load {', '.join(sorted(blocked))}: {next(iter(blocked.values()))}" if blocked else f"Python {sys.version_info[0]}.{sys.version_info[1]} loads all of them.",
              needed=bool(stopped), fix=("No module can run without it. " if stopped else "The agents build without it. ")
              + "This is a security rule of this computer. See \"When Windows blocks a file\" in docs/user-guide.md."),
        _item("key", "build", "API key for the agents", not key_notice, key_notice or ("Not needed: the recorded demo is chosen in .env." if provider == "replay" else "Set in .env.")),
        _item("browser", "build", "Browser for the check after a build", visual.available(),
              "Found." if visual.available() else "No Chrome, Edge or Chromium, so a module is built but nobody looks at the page.", needed=False,
              fix="Install Google Chrome, then check again. Or type this in the platform's folder:", commands=[f"{'.venv\\Scripts\\python' if sys.platform == 'win32' else '.venv/bin/python'} -m playwright install chromium"],
              link="https://www.google.com/chrome/"),
    ]
    if not gitinfo.installed():
        after = " Two short steps are left after that, and this page shows them: your name, and signing in to GitHub."
        how = {"win32": "Install Git for Windows (keep every suggestion of the installer), then check again." + after,
               "darwin": "Type this in Terminal and press Install in the window that opens. Then check again." + after}.get(sys.platform, "Install git with your system's package manager, then check again." + after)
        items.append(_item("git", "team", "Git", False, "Not installed. GitHub Desktop alone is not enough: it keeps its git to itself.", fix=how,
                           **({"commands": ["xcode-select --install"]} if sys.platform == "darwin" else {"link": GIT_PAGE})))
        return _told(items)
    enough = module_repo.can_try_merges()
    items.append(_item("git", "team", "Git", enough, "Installed." if enough else "Older than 2.38, so work of two people cannot be combined safely.", fix="Install the newest one, then check again.", link=GIT_PAGE))
    name, email = (gitinfo.read(Path.home(), "config", key) or os.environ.get(variable) for key, variable in (("user.name", "GIT_AUTHOR_NAME"), ("user.email", "GIT_AUTHOR_EMAIL")))
    items.append(_item("name", "team", "Your name in Git", bool(name and email), f"Your work carries the name {name}." if name and email else "Git does not know who you are, and all shared work carries a name.",
                       fix="Type these two lines in a terminal, with your own name and the e-mail of your GitHub account:",
                       commands=['git config --global user.name "Your Name"', "git config --global user.email you@example.com"]))
    known = signed_in()
    here = not known and _manager("--version") is not None
    items.append(_item("github", "team", "Signed in to GitHub", known, "Yes." if known else "No account found, so GitHub will refuse a pull request. Being signed in to GitHub Desktop or in the browser does not count for git.",
                       fix="Sign in once; GitHub's own page opens in your browser." if here else "Install GitHub's command line tool, type this in a new terminal, and choose GitHub.com, HTTPS, Yes, and Login with a web browser:",
                       **({"action": "sign_in"} if here else {"commands": ["gh auth login"], "link": GH_PAGE}), needed=False))
    return _told(items)


def _told(items: list[dict]) -> dict:
    return {"items": items, "ready": {purpose: all(i["ok"] or not i["needed"] for i in items if i["for"] == purpose) for purpose in ("build", "team")},
            "missing": [i["id"] for i in items if not i["ok"]]}
