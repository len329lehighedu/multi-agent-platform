"""A private copy of a module on which the Builder repairs it the way a person does: read, change a few lines, run, look again.

Until 2026-12-28 a repair was one answer written blind: the Builder got the end of the test output and some files, returned
whole files, could run nothing, and the next repair was a new conversation that knew little of the last one. One wrong test
took 26 such answers and $3. With these tools the same small model finds the cause in a few steps of one conversation.

The copy lies under the data root. The module itself changes only when the finished work is written by the same guarded
step as every other answer (referee, comparison with what teammates changed, rollback snapshot).
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path
from typing import Callable

from .artifacts import ALLOWED_SUFFIXES, WRITABLE_SUFFIXES, safe_relative_path
from .environment import UTF8_TEXT

SKIPPED = {".git", ".venv", "venv", "env", "node_modules", "__pycache__", ".pytest_cache", ".mypy_cache"}
READ_CHARS = 30_000  # of one file in one answer
OUTPUT_CHARS = 6_000
TRY_SECONDS = 60  # a short program the Builder runs to measure something
BIG = 1_000_000  # a text file above this is data, not source: not searched


def _tool(name: str, description: str, required: tuple[str, ...] = (), **fields) -> dict:
    return {"name": name, "description": description, "input_schema": {"type": "object", "properties": fields, "required": list(required)}}


TEXT, NUMBER = {"type": "string"}, {"type": "integer"}
TOOLS = (
    _tool("read_file", "Read a file of the module, or its lines `start` to `end`.", ("path",), path=TEXT, start=NUMBER, end=NUMBER),
    _tool("search", "Find a text (plain, not a pattern) in all files of the module. Returns path:line: text.", ("text",), text=TEXT),
    _tool("edit_file", "Replace `old` by `new` in a file. `old` must occur exactly once: include enough of the lines around it. Prefer this to write_file.",
          ("path", "old", "new"), path=TEXT, old=TEXT, new=TEXT),
    _tool("write_file", "Write a whole file: a new one, or one you change almost everywhere.", ("path", "content"), path=TEXT, content=TEXT),
    _tool("delete_file", "Delete a file of the module.", ("path",), path=TEXT),
    _tool("run_tests", "Run the module's tests. `only`: just these (test_file.Class.test_name). Without `only` it also loads the app and renders its pages.",
          only={"type": "array", "items": TEXT}),
    _tool("run_python", f"Run a short Python program in the module's folder (at most {TRY_SECONDS} s) to measure something: call the engine, build a tab, "
          "press its button, print the values. Files it writes are not kept.", ("code",), code=TEXT),
    _tool("ask_colleague", "Ask the one who decided it when you are not sure what is right, instead of guessing: the researcher (science, formulas, tolerances), the "
          "designer (what the learner sees), the tester (what a test or a criterion means, before you change a test), the project_manager (what the user wants). "
          "Say what you found and what you propose. A few questions at most.", ("to", "question"), to=TEXT, question=TEXT),
    _tool("finish", "Hand the work over: all tests pass, or you are sure they cannot. `notes`: what was wrong and what you changed, in two or three "
          "plain sentences for the user.", ("notes",), notes=TEXT),
)


def copied(module: Path, to: Path) -> Path:
    """A copy of the module to try something in, without its environment and git."""
    return shutil.copytree(module, to, ignore=lambda _, names: [n for n in names if n in SKIPPED])


class Workbench:
    """`run_checks(folder, only)` is the platform's own check of a module; `python` and `env` are what the module runs with."""

    def __init__(self, module: Path, folder: Path, run_checks: Callable[[Path, list[str] | None], dict], python: str, env: dict):
        self.dir, self.run_checks, self.python, self.env = Path(folder), run_checks, python, env
        shutil.rmtree(self.dir, ignore_errors=True)
        copied(module, self.dir)
        self.before: dict[str, str | None] = {}  # what each file the Builder touched held at the start (None: it was not there)
        self.used: list[dict] = []
        self.roots = {p.as_posix() for folder in (self.dir, Path(module)) for p in (folder, folder.absolute(), folder.resolve())}

    def close(self) -> None:
        shutil.rmtree(self.dir, ignore_errors=True)

    def file_set(self, notes: str) -> dict:
        """What the Builder changed, as the file_set every other answer is."""
        files, gone = [], []
        for path, before in sorted(self.before.items()):
            now = self._text(path)
            if now is None:
                gone += [path] if before is not None else []
            elif now != before:
                files.append({"path": path, "content": now})
        return {"files": files, "delete": gone, "notes": notes}

    def call(self, name: str, given: dict) -> str:
        """The answer to one tool call, always as text: a mistake in a call is something the Builder reads and corrects."""
        if isinstance(given.get("path"), str):
            given = {**given, "path": self._inside(given["path"])}
        try:
            answer = self._call(name, given)
        except subprocess.TimeoutExpired:
            answer = f"Stopped: it ran longer than {TRY_SECONDS} s."
        except (OSError, ValueError, KeyError, TypeError) as error:
            answer = f"NOT DONE: {f'{error.args[0]!r} is missing' if isinstance(error, KeyError) else error}"
        about = given.get("path") or given.get("text") or ", ".join(map(str, given.get("only") or [])) or given.get("code") or ""
        self.used.append({"tool": name, **({"about": str(about)[:160]} if about else {}), "answer": answer.split("\n", 1)[0][:160]})
        return answer

    # -- the tools -----------------------------------------------------------

    def _call(self, name: str, given: dict) -> str:
        if name == "read_file":
            lines = self._file(given["path"]).read_text(encoding="utf-8", errors="replace").splitlines()
            start, end = max(1, int(given.get("start") or 1)), min(len(lines), int(given.get("end") or len(lines)))
            text = "\n".join(f"{n}\t{lines[n - 1]}" for n in range(start, end + 1))
            return (text[:READ_CHARS] + "\n(cut off: read the rest with `start`)" if len(text) > READ_CHARS else text) or "(nothing in these lines)"
        if name == "search":
            hits = [f"{path}:{n}: {line.strip()[:200]}" for path, text in self._sources() for n, line in enumerate(text.splitlines(), 1)
                    if given["text"].lower() in line.lower()]
            return "\n".join(hits[:60]) + (f"\n({len(hits) - 60} more)" if len(hits) > 60 else "") or "Nothing found."
        if name == "edit_file":
            text, old = self._file(given["path"]).read_text(encoding="utf-8"), given["old"]
            count = text.count(old) if old else 0
            if count != 1:
                return f"NOT CHANGED: `old` occurs {count} times in {given['path']}. It must be there exactly once, character for character."
            self._write(given["path"], text.replace(old, given["new"], 1))
            return "Changed."
        if name == "write_file":
            self._write(given["path"], given["content"])
            return "Written."
        if name == "delete_file":
            file = self._file(given["path"])
            self._remember(given["path"])
            file.unlink()
            return "Deleted."
        if name == "run_tests":
            only = [self._test_name(t) for t in given.get("only") or []]
            result = self.run_checks(self.dir, only or None)
            if result["passed"]:
                return f"These {len(only)} passed. Run all tests before you finish." if only else "ALL PASSED: every test, the app and its pages."
            return "FAILED\n" + str(result.get("output", ""))[-OUTPUT_CHARS:]
        if name == "run_python":
            done = subprocess.run([self.python, "-c", given["code"]], cwd=self.dir, env=self.env, capture_output=True, timeout=TRY_SECONDS, **UTF8_TEXT)
            return (done.stdout + done.stderr).strip()[-OUTPUT_CHARS:] or "(it printed nothing)"
        return f"There is no tool {name!r}."

    @staticmethod
    def _test_name(text: str) -> str:
        """tests/test_x.py::Case::test_y, tests.test_x.Case.test_y -> test_x.Case.test_y"""
        return re.sub(r"^tests\.", "", re.sub(r"\.py(?=\.|$)", "", str(text).strip().replace("\\", "/").replace("::", ".").replace("/", ".")))

    def _inside(self, path: str) -> str:
        """A full path into the module, as test output shows them, is as good as the path inside it."""
        path = path.strip().replace("\\", "/").removeprefix("./")
        for root in self.roots:
            if path.lower().startswith(root.lower() + "/"):
                return path[len(root) + 1:]
        return path

    def _file(self, path: str) -> Path:
        path = str(path).replace("\\", "/").removeprefix("./")
        if not safe_relative_path(path):
            raise ValueError(f"{path}: use a path inside the module")
        file = self.dir / path
        if not file.resolve().is_relative_to(self.dir.resolve()):  # a link that leads out of the module
            raise ValueError(f"{path}: use a path inside the module")
        return file

    def _text(self, path: str) -> str | None:
        file = self.dir / path
        return file.read_text(encoding="utf-8", errors="replace") if file.is_file() else None

    def _remember(self, path: str) -> None:
        path = self._file(path).relative_to(self.dir).as_posix()
        self.before.setdefault(path, self._text(path))

    def _write(self, path: str, content: str) -> None:
        file = self._file(path)
        if not isinstance(content, str):
            raise ValueError("the content must be text")
        if file.suffix not in WRITABLE_SUFFIXES:
            raise ValueError(f"{path}: only {', '.join(sorted(WRITABLE_SUFFIXES))} files can be written")
        self._remember(path)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8", newline="\n")

    def _sources(self):
        for file in sorted(self.dir.rglob("*")):
            parts = file.relative_to(self.dir).parts
            if file.suffix in ALLOWED_SUFFIXES and file.is_file() and not SKIPPED & set(parts) and file.stat().st_size < BIG:
                yield "/".join(parts), file.read_text(encoding="utf-8", errors="replace")
