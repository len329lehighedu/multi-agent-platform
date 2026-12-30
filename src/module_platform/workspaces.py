"""Module folders and the platform's own per-run and per-project records.

A project's module lives in its own folder, usually outside the platform (chosen when the
project is created). The platform keeps only its records under the data root: run artifacts,
logs, preview logs and the snapshots used to roll back a failed change. Nothing the platform
needs for itself is ever written into the module folder.
"""

import ast
import csv
import re
import shutil
from collections import Counter
from pathlib import Path

# Folders that are never module source: environments, caches, build output.
SKIPPED_DIRS = {"__pycache__", "venv", "env", "node_modules", "dist", "build"}
TEXT_SUFFIXES = {".py", ".html", ".css", ".js", ".txt", ".md", ".json", ".sh", ".cfg", ".toml"}


def _visible(relative: Path) -> bool:
    return not any(part.startswith(".") or part in SKIPPED_DIRS for part in relative.parts)


def module_files(root: Path) -> list[dict]:
    """Files of a module, without hidden folders, environments and caches."""
    root = Path(root)
    if not root.is_dir():
        return []
    found = []
    for path in sorted(root.rglob("*")):
        relative = path.relative_to(root)
        if path.is_file() and _visible(relative):
            found.append({"path": relative.as_posix(), "bytes": path.stat().st_size})
    return found


def provided_files(run) -> list[str]:
    """Files that were in a new module's folder when its run was created, and those put there while it was planned (`run.created`, `plan.approved`)."""
    return list(dict.fromkeys(path for e in run.events if e.type in ("run.created", "plan.approved") for path in e.data.get("provided") or []))


def provided_files_note(root: Path, only: list[str], limit: int = 20) -> str:
    """For a new module whose folder already holds files (a dataset the developer uploaded): what is there.

    CSV files show their columns, row count and first rows, so agents design around the real data instead
    of guessing its shape. Empty when the folder is empty."""
    wanted = set(only)
    files = [item for item in module_files(root) if item["path"] in wanted]
    if not files:
        return ""
    lines = []
    for item in files[:limit]:
        path = Path(root) / item["path"]
        line = f"- {item['path']} ({item['bytes']:,} B)"
        if path.suffix.lower() in (".csv", ".tsv", ".txt") and item["bytes"] > 0:
            try:
                with path.open(encoding="utf-8", errors="replace") as handle:
                    head = [next(handle, "").rstrip("\n") for _ in range(3)]
                    rows = sum(1 for _ in handle) + len([h for h in head[1:] if h])
                line += f": {rows:,} data rows; header: {head[0][:600]}; first row: {head[1][:300]}"
            except OSError:
                pass
        lines.append(line)
    if len(files) > limit:
        lines.append(f"- … and {len(files) - limit} more file(s)")
    return ("The module folder already holds these files, provided by the developer (usually data). Build the module "
            "around them: read them by their relative path from the module folder, keep them, never list them in the "
            "design or rewrite them, and test against them.\n" + "\n".join(lines) + "\n\n")


ID_COLUMN = re.compile(r"(?i:(?:^|[_ .-])(?:id|nr|no)$|^(?:patient|subject|participant|person|user|customer|batch|group)s?(?:[_ .-]|$))|[a-z]I[Dd]$")


def repeated_rows_note(root: Path, most: int = 1_000_000) -> str:
    """For the Researcher: names in the module's tables that fill many rows each. A random split puts rows of one catalyst in training and in
    test: a live random forest scored 0.80 that way, and 0.21 on catalysts it had not seen. `most`: the cells read of one table."""
    lines = []
    for path in [item["path"] for item in module_files(root) if item["path"].lower().endswith((".csv", ".tsv"))][:5]:
        try:
            with (Path(root) / path).open(encoding="utf-8-sig", errors="replace", newline="") as handle:
                first = handle.readline()
                split = max(",;\t", key=first.count)
                names, columns = next(csv.reader([first], delimiter=split), []), []
                for number, row in enumerate(csv.reader(handle, delimiter=split)):
                    if number * len(names) >= most:
                        break
                    columns = columns or [Counter() for _ in names]
                    for column, value in zip(columns, row):
                        column[value.strip()] += 1
        except (OSError, csv.Error):
            continue
        found = []
        for name, column in zip(names, columns):
            del column[""]
            text = sum(not re.fullmatch(r"[-+\d.,eE:/ TZ]+", value) for value in column) > len(column) / 2  # neither numbers nor times
            if len(column) >= 10 and column.total() >= 3 * len(column) and (text or ID_COLUMN.search(name.strip())):
                found.append((len(column), column.total() / len(column), name.strip()))
        if found:  # the finest one: a catalyst rather than its metal
            values, rows, name = max(found)
            lines.append(f"- {path}: each of the {values} values of `{name}` fills {rows:.0f} rows on average")
    return ("Rows that may belong together:\n" + "\n".join(lines) + "\nThis counts when the module tests a model on rows it did not learn from, and rows with one such "
            "value were measured on the same thing (one catalyst, one patient): a random split puts them in training and in test, and the score looks better than it "
            "is for a new one. Then split by that column, or show both scores. A plain category (a district, a make of car) and the column the model predicts are "
            "not meant.\n\n") if lines else ""


def file_index(root: Path, limit: int = 120) -> str:
    """A cheap map of the module for the Builder: each text file with its size and what it defines.

    The Builder chooses from this map which files to read, instead of reading the whole module."""
    lines = []
    for item in module_files(root)[:limit * 3]:
        path = Path(root) / item["path"]
        suffix = path.suffix
        if suffix not in TEXT_SUFFIXES or item["path"].startswith("docs/history/"):  # the team's notes are given on their own
            continue
        summary = ""
        if suffix == ".py":
            summary = _python_summary(path)
        elif suffix == ".html":
            summary = _html_summary(path)
        lines.append(f"- {item['path']} ({item['bytes']} B){': ' + summary if summary else ''}")
        if len(lines) >= limit:
            lines.append("- … (more files not listed)")
            break
    data = [item["path"] for item in module_files(root) if Path(item["path"]).suffix not in TEXT_SUFFIXES]
    if data:
        lines.append(f"- data and images (not readable): {len(data)} file(s), e.g. {', '.join(data[:4])}")
    return "\n".join(lines)


def local_imports(root: Path, path: str) -> set[str]:
    """The module's own .py files that `path` imports (`from tabs.train_tab import x`, `import engine.model`).

    Third-party and standard-library imports are ignored: only files that exist in the module count."""
    root = Path(root)
    try:
        tree = ast.parse((root / path).read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError, ValueError):
        return set()
    dotted = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            dotted += [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            dotted.append(node.module)
            dotted += [f"{node.module}.{alias.name}" for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level:  # relative: from .helpers import x
            base = Path(path).parent
            for _ in range(node.level - 1):
                base = base.parent
            prefix = ".".join(base.parts)
            module = ".".join(p for p in (prefix, node.module or "") if p)
            dotted += [module] + [f"{module}.{alias.name}".lstrip(".") for alias in node.names]
    found = set()
    for name in dotted:
        relative = name.replace(".", "/")
        for candidate in (f"{relative}.py", f"{relative}/__init__.py"):
            if (root / candidate).is_file() and candidate != path:
                found.add(candidate)
    return found


def related_files(root: Path, paths, depth: int = 2) -> set[str]:
    """`paths` plus the module files they import, following imports `depth` levels deep.

    A failing test names only itself in an assertion failure; the code it exercises is found through its imports."""
    seen = {p for p in paths if (Path(root) / p).is_file()}
    frontier = set(seen)
    for _ in range(depth):
        frontier = {i for p in frontier if p.endswith(".py") for i in local_imports(root, p)} - seen
        seen |= frontier
    return seen


def importers(root: Path, targets) -> set[str]:
    """Module .py files that import any of `targets` (the callers a change to them can break)."""
    targets = set(targets)
    return {item["path"] for item in module_files(root)
            if item["path"].endswith(".py") and item["path"] not in targets and local_imports(root, item["path"]) & targets}


def _python_summary(path: Path) -> str:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (SyntaxError, ValueError):
        return "does not parse"
    doc = (ast.get_docstring(tree) or "").strip().splitlines()
    names = [node.name for node in tree.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))]
    parts = ([doc[0][:90]] if doc else []) + ([f"defines {', '.join(names[:8])}{'…' if len(names) > 8 else ''}"] if names else [])
    return "; ".join(parts)


def _html_summary(path: Path) -> str:
    import re
    text = path.read_text(encoding="utf-8", errors="replace")
    heading = re.search(r"<(?:title|h1|h2)[^>]*>(.*?)</", text, re.S | re.I)
    return re.sub(r"<[^>]+>|\s+", " ", heading.group(1)).strip()[:80] if heading else ""


def resolve_module_path(raw: str, forbidden: list[Path]) -> tuple[Path, bool]:
    """Check a module folder chosen by the user. Returns the absolute path and whether it already has files.

    The folder may be new (its parent must exist) or an existing module. It must not be inside the platform
    or its data root, and it cannot be the home folder or the file system root."""
    text = str(raw or "").strip()
    if not text:
        raise ValueError("module folder is required")
    path = Path(text).expanduser()
    if not path.is_absolute():
        raise ValueError("module folder must be an absolute path, for example /Users/me/modules/Gas_Laws")
    path = path.resolve()
    if path == Path(path.anchor) or path == Path.home().resolve():
        raise ValueError("choose a folder for this one module, not the home folder or the disk root")
    for root in forbidden:
        root = Path(root).resolve()
        if path == root or root in path.parents or path in root.parents:
            raise ValueError("the module folder must be outside the platform and its data folder")
    if path.exists() and not path.is_dir():
        raise ValueError("the module path is a file, not a folder")
    if not path.exists() and not path.parent.is_dir():
        raise ValueError(f"the parent folder does not exist: {path.parent}")
    return path, bool(module_files(path)) if path.exists() else False


class WorkspaceManager:
    def __init__(self, root: Path):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def create(self, run_id: str, with_module: bool = True) -> Path:
        workspace = self.root / run_id
        if workspace.exists():
            raise ValueError(f"workspace already exists: {run_id}")
        for child in ("module", "artifacts", "logs") if with_module else ("artifacts", "logs"):
            (workspace / child).mkdir(parents=True, exist_ok=False)
        return workspace.resolve()

    def project_dir(self, project_id: str) -> Path:
        """The platform's own records for a project (preview logs); never the module itself for external folders."""
        path = self.root / "projects" / project_id
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def project_module(self, project_id: str) -> Path:
        """The module folder of a project created without its own folder (the earlier layout)."""
        path = self.project_dir(project_id) / "module"
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def delete_run(self, run_id: str) -> None:
        shutil.rmtree(self.root / run_id, ignore_errors=True)

    def delete_project(self, project_id: str) -> None:
        """Remove the platform's records. An external module folder is outside this tree and is never touched."""
        shutil.rmtree(self.root / "projects" / project_id, ignore_errors=True)


class Snapshot:
    """Copies of the files a change is about to touch, kept in the platform's records, so the change can be undone.

    Only touched files are copied (copy on first write), so a large module costs nothing extra, and an
    undo never touches a file the change did not write. Files the change created are removed on undo."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._manifest = self.folder / "manifest.json"

    def begin(self, meta: dict | None = None) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)
        (self.folder / "files").mkdir(parents=True)
        self._write({"files": {}, "meta": meta or {}})

    def _write(self, data: dict) -> None:
        """In one step: a platform closed half way must not leave a manifest that cannot be read, and with it no way back."""
        import json
        temporary = self._manifest.with_suffix(".tmp")
        temporary.write_text(json.dumps(data), encoding="utf-8")
        temporary.replace(self._manifest)

    @property
    def active(self) -> bool:
        return self._manifest.is_file()

    def _read(self) -> dict:
        import json
        return json.loads(self._manifest.read_text(encoding="utf-8"))

    def meta(self) -> dict:
        return self._read().get("meta", {}) if self.active else {}

    def record(self, module: Path, paths) -> None:
        """Keep the original of each path before its first change (or note that it did not exist)."""
        if not self.active:
            return
        data = self._read()
        for path in paths:
            if path in data["files"]:
                # Written before, and no longer as it was written: someone else's work is in it now (a git pull, an
                # editor), and the kept original is older than that work, so an undo must leave the file alone.
                if not self._ours(Path(module), path, data):
                    data["foreign"] = sorted({*data.get("foreign", []), path})
                continue
            source = Path(module) / path
            if source.is_file():
                copy = self.folder / "files" / path
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, copy)
                data["files"][path] = "present"
            else:
                data["files"][path] = "absent"
        self._write(data)

    def wrote(self, module: Path, paths) -> None:
        """Note what the platform itself just left in these files, so an undo can tell its own work from anyone else's."""
        import json
        if not self.active:
            return
        data = self._read()
        for path in paths:
            if path in data["files"]:
                data.setdefault("wrote", {})[path] = fingerprint(Path(module) / path)
        self._manifest.write_text(json.dumps(data), encoding="utf-8")

    def _ours(self, module: Path, path: str, data: dict) -> bool:
        """The file is as the platform last wrote it, or as it was before the change."""
        if path not in data.get("wrote", {}):
            return True  # recorded and not written (or a snapshot from before this was noted)
        original = fingerprint(self.folder / "files" / path) if data["files"][path] == "present" else None
        return fingerprint(module / path) in (data["wrote"][path], original)

    def foreign(self, module: Path) -> list[str]:
        """Recorded files that someone other than the platform changed since: an undo leaves them as they are."""
        if not self.active:
            return []
        data = self._read()
        return sorted(p for p in data["files"] if p in data.get("foreign", []) or not self._ours(Path(module), p, data))

    def keep_attempt(self, module: Path, dest: Path) -> list[str]:
        """Copy what the change wrote (the current content of every recorded file) to `dest`, before an undo.

        A rolled-back change is otherwise lost, and with it the evidence of why it failed."""
        if not self.active:
            return []
        kept = []
        for path in self._read()["files"]:
            source = Path(module) / path
            if source.is_file():
                target = Path(dest) / path
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, target)
                kept.append(path)
        return sorted(kept)

    def restore(self, module: Path) -> list[str]:
        """Put every recorded file back as it was, then forget the snapshot. Returns the paths restored; files
        changed by someone else in the meantime (`foreign`) are not touched."""
        if not self.active:
            return []
        kept = set(self.foreign(module))
        files = {path: state for path, state in self._read()["files"].items() if path not in kept}
        for path, state in files.items():
            target = Path(module) / path
            if state == "present":
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(self.folder / "files" / path, target)
            else:
                target.unlink(missing_ok=True)
        self.clear()
        return sorted(files)

    def clear(self) -> None:
        shutil.rmtree(self.folder, ignore_errors=True)

    def hand_to(self, other: "Snapshot") -> None:
        """Move what this snapshot holds into `other`, which keeps its own, older originals: undoing `other` then undoes both."""
        if not self.active:
            return
        if not other.active:
            shutil.rmtree(other.folder, ignore_errors=True)
            other.folder.parent.mkdir(parents=True, exist_ok=True)
            self.folder.replace(other.folder)
            return
        mine, kept = self._read(), other._read()
        for path, state in mine["files"].items():
            if path not in kept["files"]:
                kept["files"][path] = state
                if state == "present":
                    copy = other.folder / "files" / path
                    copy.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(self.folder / "files" / path, copy)
        kept["wrote"] = {**kept.get("wrote", {}), **mine.get("wrote", {})}
        kept["foreign"] = sorted({*kept.get("foreign", []), *mine.get("foreign", [])})
        other._write(kept)
        self.clear()

    def recorded(self) -> set[str]:
        return set(self._read()["files"]) if self.active else set()

    def changed(self, module: Path) -> list[str]:
        """Recorded files that are not as they were before the change."""
        files = self._read()["files"] if self.active else {}
        return sorted(p for p, state in files.items()
                      if fingerprint(Path(module) / p) != (fingerprint(self.folder / "files" / p) if state == "present" else None))


class Baseline:
    """The module as it was uploaded, or as its first build left it: what "changed" is measured against.

    Text files are copied so a diff can be shown; every file is fingerprinted so changed data files are
    still listed. Lives in the platform's records, like snapshots."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self._manifest = self.folder / "manifest.json"

    @property
    def active(self) -> bool:
        return self._manifest.is_file()

    def take(self, module: Path, label: str) -> None:
        import json
        shutil.rmtree(self.folder, ignore_errors=True)
        (self.folder / "files").mkdir(parents=True)
        hashes = {}
        for item in module_files(module):
            source = Path(module) / item["path"]
            hashes[item["path"]] = _digest(source)
            if source.suffix in TEXT_SUFFIXES:
                copy = self.folder / "files" / item["path"]
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, copy)
        self._manifest.write_text(json.dumps({"label": label, "files": hashes}), encoding="utf-8")

    def label(self) -> str | None:
        import json
        return json.loads(self._manifest.read_text(encoding="utf-8"))["label"] if self.active else None

    def changes(self, module: Path) -> list[dict]:
        import json
        if not self.active:
            return []
        before = json.loads(self._manifest.read_text(encoding="utf-8"))["files"]
        now = {item["path"]: _digest(Path(module) / item["path"]) for item in module_files(module)}
        changed = [{"path": p, "status": "added" if p not in before else "modified"} for p in sorted(now) if before.get(p) != now[p]]
        return changed + [{"path": p, "status": "deleted"} for p in sorted(before) if p not in now]

    def diff(self, module: Path, path: str) -> str:
        import difflib
        old_file, new_file = self.folder / "files" / path, Path(module) / path
        if Path(path).suffix not in TEXT_SUFFIXES:
            return "Binary or data file: no text diff."
        old = old_file.read_text(encoding="utf-8", errors="replace").splitlines() if old_file.is_file() else []
        new = new_file.read_text(encoding="utf-8", errors="replace").splitlines() if new_file.is_file() else []
        return "\n".join(difflib.unified_diff(old, new, f"a/{path}", f"b/{path}", lineterm=""))[:60_000]


def fingerprint(path: Path) -> str | None:
    """What identifies a file's content, or None when there is no such file."""
    return _digest(path) if Path(path).is_file() else None


def _digest(path: Path) -> str:
    import hashlib
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()
