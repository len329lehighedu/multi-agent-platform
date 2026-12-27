"""Walk the folders of this computer, so a module can be opened by clicking instead of typing its path.

Only names of folders are read, never files, and nothing is changed. Hidden folders and the inside of applications are
left out. The page asks for one folder at a time."""

from __future__ import annotations

import os
import string
import sys
from pathlib import Path

from .layout import find_entry

LIMIT = 500  # folders shown at once; a folder with more is not where somebody keeps a module
SKIP = {"node_modules", "__pycache__", "$RECYCLE.BIN", "System Volume Information", "Recovery"}


def looks_like_module(path: Path) -> bool:
    try:
        return (path / "flask_app.py").is_file() or (path / f"{path.name}.py").is_file()
    except OSError:
        return False


def disks() -> list[Path]:
    """External and other disks, by the names people see in Finder or Explorer."""
    if sys.platform == "win32":
        return [Path(f"{letter}:\\") for letter in string.ascii_uppercase if os.path.exists(f"{letter}:\\")]
    roots = [Path("/Volumes")] if sys.platform == "darwin" else [Path("/media") / Path.home().name, Path("/run/media") / Path.home().name, Path("/mnt")]
    found = []
    for root in roots:
        try:
            found += sorted(p for p in root.iterdir() if p.is_dir() and not p.name.startswith(".") and p.name not in SKIP)
        except OSError:
            continue
    return found


def places(modules_root: Path) -> list[dict]:
    """Where to start looking: the modules folder, the usual folders of the person, and the disks."""
    home = Path.home()
    found = [("Modules", modules_root), ("Home", home)] + [(name, home / name) for name in ("Desktop", "Documents", "Downloads")]
    found += [(disk.name or str(disk), disk) for disk in disks()]
    return [{"name": name, "path": str(path)} for name, path in found if path.is_dir()]


def browse(raw: str, modules_root: Path) -> dict:
    """The folders inside one folder: {"path", "name", "parent", "entry", "empty", "items": [{"name", "path", "module"}], "more"}.

    Without a path it starts in the modules folder, or in the home folder when there is none yet."""
    text = str(raw or "").strip()
    path = Path(text).expanduser() if text else (modules_root if modules_root.is_dir() else Path.home())
    if not path.is_absolute():
        raise ValueError("type the whole path of the folder, for example /Users/me/modules/Gas_Laws")
    path = path.resolve()
    if not path.is_dir():
        raise ValueError(f"there is no folder {path}")
    home = Path.home().resolve()
    try:
        inside = list(os.scandir(path))
    except OSError:
        raise ValueError(f"this computer does not let the platform look inside {path.name or path}. "
                         "On a Mac, allow it under System Settings, Privacy & Security, Files and Folders") from None
    items = []
    for item in inside:
        if item.name.startswith(".") or item.name in SKIP or item.name.endswith(".app") or (path == home and item.name in ("Library", "AppData")):
            continue
        try:
            if not item.is_dir():
                continue
        except OSError:
            continue
        # Not from the home folder: looking into Desktop or Documents makes macOS ask for permission nobody needs yet.
        items.append({"name": item.name, "path": str(path / item.name), "module": path != home and looks_like_module(path / item.name)})
    items.sort(key=lambda item: (not item["module"], item["name"].lower()))
    entry = find_entry(path) if path not in (home, Path(path.anchor)) else None
    return {"path": str(path), "name": path.name or str(path), "parent": str(path.parent) if path.parent != path else None,
            "entry": entry, "empty": not any(not item.name.startswith(".") for item in inside),
            "items": items[:LIMIT], "more": max(0, len(items) - LIMIT)}
