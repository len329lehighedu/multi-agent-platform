"""A problem report a person can send to someone who can help.

A student who hits an error does not know where it lies or which log matters. One button gives a short text file:
what was asked, where the run stopped and why in plain words, the last steps, the failing output, and the versions
involved. It never holds an API key, and the home folder is shortened to `~`.
"""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import recovery
from .environment import available_packages
from .native import refused

SECRETS = re.compile(r"sk-[A-Za-z0-9_\-]{8,}|gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,}"
                     r"|(?i:(?:api[_-]?key|token|secret|password)[\"']?\s*[:=]\s*[\"']?)[^\s\"',}]{8,}|https?://[^/\s:@]+:[^/\s@]+@")
EVENTS, OUTPUT = 60, 6_000
DETAILS = ("agent_id", "step", "label", "round", "attempt", "passed", "counts", "verdict", "reason", "why", "error", "errors", "message",
           "files", "tests", "cause", "fix", "at_fault", "to")


def redact(text: str) -> str:
    """Keys, tokens and passwords out; the person's home folder shortened."""
    text = SECRETS.sub("[removed]", text)
    home = str(Path.home())
    return re.sub(re.escape(home) + r"(?=[/\\\s\"':]|$)", "~", text) if len(home) > 3 else text


def _version(root: Path) -> str:
    try:
        done = subprocess.run(["git", "log", "-1", "--format=%h %cs"], cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5)
        return done.stdout.strip() if done.returncode == 0 and done.stdout.strip() else "unknown (not a git clone)"
    except (OSError, subprocess.SubprocessError):
        return "unknown (git is not installed)"


def _short(value, limit: int = 400) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, default=str)
    return text if len(text) <= limit else text[:limit] + "…"


def report(run, root: Path, can_retry: bool, provider: str, browser: bool, changes: dict | None = None) -> str:
    """The report for one run, as Markdown. `changes` is the module folder's git status, when it is a repository."""
    card = recovery.explain(run, can_retry)
    lines = ["# Module Foundry problem report", "",
             f"Made {datetime.now(timezone.utc):%Y-%m-%d %H:%M} UTC. Send this file to whoever helps you. It holds no API key.", "",
             "## What was asked", "", _short(run.goal, 1_500), "", "## Where it stands", "",
             f"- Run `{run.id}` ({run.kind}): {run.status}, stage {run.stage}"]
    if card:
        lines += [f"- **{card['title']}**: {card['reason']}", *([f"- Detail: {_short(card['detail'], 800)}"] if card.get("detail") else [])]
    if run.events:
        lines.append(f"- Last step: {run.events[-1].type} at {run.events[-1].created_at}")
    failed = next((e for e in reversed(run.events) if e.type == "build.checks" and not e.data.get("passed")), None)
    passed_later = failed and any(e.type == "build.checks" and e.data.get("passed") for e in run.events[run.events.index(failed):])
    if failed and not passed_later:
        lines += ["", "## Last failing checks", "", "```text", str(failed.data.get("output", ""))[:OUTPUT], "```"]
    lines += ["", f"## Last {min(EVENTS, len(run.events))} of {len(run.events)} steps", ""]
    for event in run.events[-EVENTS:]:
        details = "; ".join(f"{key}={_short(event.data[key], 160)}" for key in DETAILS if event.data.get(key) not in (None, "", [], {}))
        lines.append(f"- {event.created_at[11:19]} {event.type}" + (f": {details}" if details else ""))
    if changes and changes.get("repo"):
        listed = [f"  - {c['status']}: {c['path']}" for c in changes.get("changes", [])[:30]]
        lines += ["", "## Module folder", "", f"- Branch: {changes.get('branch') or 'none'}; files not committed: {len(changes.get('changes', []))}", *listed]
    packages = ", ".join(f"{name} {version}" for name, version in available_packages().items())
    lines += ["", "## This computer", "", f"- Platform version: {_version(root)}", f"- System: {platform.system()} {platform.release()} ({platform.machine()})",
              f"- Python: {platform.python_version()}" + ("" if sys.prefix != sys.base_prefix else " (not in a virtual environment)"),
              f"- Agents: {provider}; browser check: {'on' if browser else 'off'}; key set: {'yes' if os.environ.get('CLAUDE_API_KEY') else 'no'}", f"- Packages: {packages}",
              *[f"- This computer refuses to load {name}: {why}" for name, why in refused().items()]]
    return redact("\n".join(lines) + "\n")
