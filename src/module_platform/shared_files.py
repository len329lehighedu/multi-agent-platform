"""Files the agents were shown, compared with the files on disk just before they are overwritten.

A linked module is a folder people also work in: a `git pull` or an editor can change a file while the Builder is writing
its new version of it. Writing that answer would silently undo a teammate's work, so it is compared first.
"""

from __future__ import annotations

from pathlib import Path

from . import design_kit
from .workflow import ArtifactRejected
from .workspaces import fingerprint, module_files

ASK_AGAIN = 2  # times the Builder is shown the new files and asked again before the step stops


class ModuleChanged(ArtifactRejected):
    """The module kept changing under a step, or its folder is gone: nothing was written."""


def shown(module: Path, context: str) -> dict[str, str | None]:
    """Fingerprint of every module file as the agent saw it. A file that already differs from its text in `context`
    (it changed while the context was put together) gets a fingerprint nothing matches."""
    seen: dict[str, str | None] = {}
    for item in module_files(module):
        path = item["path"]
        file, mark = Path(module) / path, f"--- {path}\n"
        try:
            seen[path] = fingerprint(file)
            at = context.rfind(mark)
            if at >= 0 and not context.startswith(design_kit.shown_text(module, path), at + len(mark)):
                seen[path] = "changed while it was read"
        except OSError:
            seen[path] = "changed while it was read"
    return seen


def touched(file_set: dict) -> list[str]:
    return [item["path"] for item in file_set.get("files", [])] + list(file_set.get("delete", []) or [])


def changed(module: Path, seen: dict[str, str | None], paths) -> list[str]:
    """Those of `paths` that are no longer what the agent was shown (a file it was not shown must still not exist)."""
    return sorted(p for p in set(paths) if fingerprint(Path(module) / p) != seen.get(p))


def note(module: Path, paths: list[str]) -> str:
    """The new versions, for the agent that is asked again."""
    parts = []
    for path in paths:
        file = Path(module) / path
        parts.append(f"--- {path}\n{file.read_text(encoding='utf-8', errors='replace')}" if file.is_file() else f"(deleted: {path})")
    return ("Someone else changed these files while you were writing (for example a teammate's update was pulled in). Their work must "
            "be kept: start from the versions below, which replace the ones shown above, and return your answer again with your "
            "change made on top of them.\n" + "\n".join(parts))


def stopped(paths: list[str]) -> str:
    return (f"{', '.join(paths[:4])}{'…' if len(paths) > 4 else ''} changed while the agents were working (someone pulled or edited the "
            "module), so nothing was written over it. Let that update finish, then keep going.")
