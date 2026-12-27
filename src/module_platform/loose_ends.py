"""What a change leaves unconnected: data that is read but that nothing stores, and a control whose value nothing uses.

Both come from a live change (2026-12-27). "Enable ensemble on uploaded data" made the E-SINDy tab read
base["observed_full"], which no file ever stored, so the feature failed for every upload while all 70 tests passed. The
same tab passed ensemble_seed and aggregation to an engine that never looked at either.

Read from the syntax tree, without running anything. Only a name with no other trace in the module is reported: one that
is written in any way, or appears in a data file, or could be put together from pieces ("data%d"), is left alone, and so is
a read that has its own default.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .artifacts import PLATFORM_FILES

DATA_SUFFIXES = (".csv", ".tsv", ".json", ".yaml", ".yml", ".toml")
DATA_LIMIT = 200_000
SKIP = {"__pycache__", ".git", ".venv", "venv", "node_modules", "docs"}
NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}\Z")


class _Uses(ast.NodeVisitor):
    """Every string of one file, sorted by what it does: read as a key, or anything else (which may store it)."""

    def __init__(self, path: str):
        self.path = path
        self.reads: list[tuple[str, int, str]] = []  # key, line, how it is written
        self.optional: set[str] = set()  # read with a default of its own: never missing, but it does use a setting
        self.other: set[str] = set()
        self.made: list[str] = []  # patterns of names made while running: "data%d", f"pred_{k}", "x" + str(k)
        self.settings: list[tuple[str, int]] = []  # keys whose value comes straight from a control
        self._keys: set[int] = set()

    def _read(self, node, key, text: str) -> None:
        self.reads.append((key.value, node.lineno, text))
        self._keys.add(id(key))

    def visit_Subscript(self, node):
        key = node.slice
        if isinstance(node.ctx, ast.Load) and isinstance(key, ast.Constant) and isinstance(key.value, str):
            self._read(node, key, f'{ast.unparse(node.value)[:40]}["{key.value}"]')
        self.generic_visit(node)

    def visit_Call(self, node):
        if isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args and isinstance(node.args[0], ast.Constant) \
                and isinstance(node.args[0].value, str) \
                and not ast.unparse(node.func.value).endswith("environ"):
            self.optional |= {node.args[0].value} if len(node.args) > 1 else set()
            self._keys.add(id(node.args[0]))
            if len(node.args) == 1:
                self._read(node, node.args[0], f'{ast.unparse(node.func.value)[:40]}.get("{node.args[0].value}")')
        is_dict = isinstance(node.func, ast.Name) and node.func.id == "dict"
        for word in node.keywords:
            if word.arg and is_dict and _from_control(word.value):
                self.settings.append((word.arg, word.value.lineno))
            elif word.arg:
                self.other.add(word.arg)
        self.generic_visit(node)

    def visit_Dict(self, node):
        for key, value in zip(node.keys, node.values):
            if isinstance(key, ast.Constant) and isinstance(key.value, str) and _from_control(value):
                self.settings.append((key.value, key.lineno))
                self._keys.add(id(key))
        self.generic_visit(node)

    def visit_BinOp(self, node):
        left, right = ([n.value] if isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"\w", n.value) else []
                       for n in (node.left, node.right))
        if isinstance(node.op, ast.Mod):
            self.made += [_pattern(re.split(r"%[-+#0 ]*[\d.]*[a-z]", text)) for text in left]
        elif isinstance(node.op, ast.Add):
            self.made += [_pattern([text, ""]) for text in left] + [_pattern(["", text]) for text in right]
        self.generic_visit(node)

    def visit_JoinedStr(self, node):
        fixed = [""]
        for part in node.values:
            if isinstance(part, ast.Constant):
                fixed[-1] += str(part.value)
            else:
                fixed.append("")
        self.made.append(_pattern(fixed))
        self.generic_visit(node)

    def visit_Constant(self, node):
        if isinstance(node.value, str) and id(node) not in self._keys:
            self.other.add(node.value)

    def visit_arg(self, node):
        self.other.add(node.arg)

    def visit_Attribute(self, node):
        self.other.add(node.attr)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):  # a dataclass field
        if isinstance(node.target, ast.Name):
            self.other.add(node.target.id)
        self.generic_visit(node)


def _from_control(value: ast.AST) -> bool:
    """`slider.value`, also inside float(), int(round()) or a parser of its text."""
    return any(isinstance(n, ast.Attribute) and n.attr in ("value", "active") and isinstance(n.value, ast.Name) for n in ast.walk(value))


def _pattern(fixed: list[str]) -> str:
    """A regular expression for the names these fixed parts can make; none for a sentence or a bare "%s"."""
    return r"\w+".join(re.escape(part) for part in fixed) if re.fullmatch(r"\w+", "".join(fixed)) else ""


def find(module: Path) -> list[dict]:
    """[{"kind": "unstored" | "unused", "name", "path", "line", "text"}], for the module's own code (its tests do not count:
    a test that stores the key by hand is how such a gap stays hidden)."""
    module, uses, data = Path(module), [], ""
    for file in sorted(module.rglob("*")):
        inside = file.relative_to(module)
        if set(inside.parts[:-1]) & SKIP or inside.parts[0] == "tests" or not file.is_file():
            continue
        if file.suffix == ".py":
            try:
                tree = ast.parse(file.read_text(encoding="utf-8", errors="replace"))
            except SyntaxError:
                continue
            seen = _Uses(inside.as_posix())
            seen.visit(tree)
            uses.append(seen)
        elif file.suffix in DATA_SUFFIXES:
            data += file.read_text(encoding="utf-8", errors="replace")[:DATA_LIMIT] + "\n"
    elsewhere, made = set().union(*(u.other for u in uses)), {p for u in uses for p in u.made if p}
    read = {key for u in uses for key, _, _ in u.reads}.union(*(u.optional for u in uses))
    passed = {key for u in uses for key, _ in u.settings}

    def traced(name: str) -> bool:
        return not NAME.match(name) or name in elsewhere or any(re.fullmatch(p, name) for p in made)

    found, done = [], set()
    for u in uses:
        if u.path in PLATFORM_FILES:  # they count as places that store a name; the platform answers for what they read
            continue
        for key, line, how in u.reads:
            if key not in passed and not traced(key) and not re.search(rf"\b{re.escape(key)}\b", data) and (u.path, key) not in done:
                done.add((u.path, key))
                found.append({"kind": "unstored", "name": key, "path": u.path, "line": line, "text": how})
        for key, line in u.settings:
            if key not in read and not traced(key) and (u.path, key) not in done:
                done.add((u.path, key))
                found.append({"kind": "unused", "name": key, "path": u.path, "line": line, "text": key})
    return found


def added(before: list[dict], module: Path) -> list[dict]:
    """The loose ends this work left: those not there `before` it."""
    old = {(e["kind"], e["name"]) for e in before}
    return [e for e in find(module) if (e["kind"], e["name"]) not in old]


def line(end: dict) -> str:
    where = f"{end['path']}:{end['line']}"
    if end["kind"] == "unstored":
        return f"{where} reads {end['text']}, but no file of the module ever stores \"{end['name']}\", so this part cannot work"
    return f"{where} passes the control's value on as \"{end['name']}\", but no file of the module reads it, so the control does nothing"
