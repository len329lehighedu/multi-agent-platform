"""What a change leaves unconnected: data that is read but that nothing stores, and a control whose value nothing uses.

Both come from a live change (2026-12-27). "Enable ensemble on uploaded data" made the E-SINDy tab read
base["observed_full"], which no file ever stored, so the feature failed for every upload while all 70 tests passed. The
same tab passed ensemble_seed and aggregation to an engine that never looked at either.

Read from the syntax tree, without running anything. Only a name with no other trace in the module is reported: one that
is written in any way, or appears in a data file, or could be put together from pieces ("data%d"), is left alone, and so is
a read that has its own default.

Two rules are stricter, because their names are certain. The dictionary the tabs share is always called `storage`, so an entry
that a tab reads and that no file stores there is missing, also with a default and whatever else carries that name. And a control
that lies on the page while its variable is used nowhere else cannot do anything.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .artifacts import PLATFORM_FILES
from .static_pass import SKIP, sources

DATA_SUFFIXES = (".csv", ".tsv", ".json", ".yaml", ".yml", ".toml")
DATA_LIMIT = 200_000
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
        self._inside: list[str] = []  # the functions around the place that is read
        self.within: dict[int, list[str]] = {}  # line of a read -> the functions around it

    def visit_FunctionDef(self, node):
        self._inside.append(node.name)
        self.generic_visit(node)
        self._inside.pop()

    def _read(self, node, key, text: str) -> None:
        self.reads.append((key.value, node.lineno, text))
        self.within[node.lineno] = list(self._inside)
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


class _Shared(ast.NodeVisitor):
    """What one file reads from the shared dictionary `storage`, and what it stores there. A function that gets it under another
    name stores for it too; what it reads there is not judged."""

    def __init__(self, path: str, texts: dict[str, str]):
        self.path, self.texts = path, texts  # texts: names that stand for a fixed text (`RUN = "latest_run"`)
        self.reads: list[tuple[str, int, str, bool]] = []  # key, line, how it is written, whether it has a default
        self.stores: list[tuple[str, str]] = []  # (the dictionary's name here, key)
        self.unknown: list[str] = []  # dictionaries that get a key only known while running
        self.passed: list[tuple[str, int | str, str]] = []  # (function, position or keyword, the dictionary's name here)
        self.takes: list[tuple[str, list[str]]] = []  # (function or class, its parameters)

    def _store(self, holder, key) -> None:
        name = _holder(holder)
        text = self._text(key)
        if name and text is not None:
            self.stores.append((name, text))
        elif name and not isinstance(key, ast.Tuple):
            self.unknown.append(name)

    def _text(self, key) -> str | None:
        if isinstance(key, ast.Constant):
            return str(key.value)
        return self.texts.get(key.id) if isinstance(key, ast.Name) else None

    def _filled(self, name: str, value) -> None:
        """`storage = {...}` or `storage.update({...})`; a dictionary that comes from elsewhere may hold anything."""
        if isinstance(value, ast.Dict):
            for key in value.keys:
                self._store(ast.Name(name), key) if key is not None else self.unknown.append(name)
        elif isinstance(value, ast.Call) and _holder(value.func) == "dict" and not value.args:
            for word in value.keywords:
                self._store(ast.Name(name), ast.Constant(word.arg)) if word.arg else self.unknown.append(name)
        elif value is not None and not isinstance(value, ast.Constant):
            self.unknown.append(name)

    def visit_FunctionDef(self, node):
        self.takes.append((node.name, [a.arg for a in (*node.args.posonlyargs, *node.args.args) if a.arg not in ("self", "cls")]))
        self.generic_visit(node)

    def visit_ClassDef(self, node):
        self.generic_visit(node)
        self.takes += [(node.name, given) for name, given in self.takes if name == "__init__"]

    def visit_Assign(self, node):
        for target in node.targets:
            if _holder(target) == "storage" and _holder(node.value) != "storage":
                self._filled("storage", node.value)
            elif _holder(target) and _holder(node.value) == "storage":
                self.passed.append(("=", _holder(target), "storage"))
        self.generic_visit(node)

    def _one(self, node):
        if _holder(node.target) == "storage":
            self._filled("storage", node.value)
        self.generic_visit(node)

    visit_AnnAssign = visit_AugAssign = _one

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Store):
            self._store(node.value, node.slice)
        elif isinstance(node.ctx, ast.Load) and _holder(node.value) == "storage" and self._text(node.slice):
            self.reads.append((self._text(node.slice), node.lineno, f'storage["{self._text(node.slice)}"]', False))
        self.generic_visit(node)

    def visit_Compare(self, node):
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)) and _holder(node.comparators[0]) == "storage" and self._text(node.left):
            self.reads.append((self._text(node.left), node.lineno, f'"{self._text(node.left)}" in storage', True))
        self.generic_visit(node)

    def visit_Call(self, node):
        does, holder = (node.func.attr, node.func.value) if isinstance(node.func, ast.Attribute) else ("", None)
        if node.args and does in ("setdefault", "__setitem__"):
            self._store(holder, node.args[0])
        elif does == "update" and _holder(holder):
            for value in node.args:
                self._filled(_holder(holder), value)
            for word in node.keywords:
                self._store(holder, ast.Constant(word.arg)) if word.arg else self.unknown.append(_holder(holder))
        elif node.args and does == "get" and _holder(holder) == "storage" and self._text(node.args[0]):
            self.reads.append((self._text(node.args[0]), node.lineno, f'storage.get("{self._text(node.args[0])}")', True))
        called = _holder(node.func)
        for at, value in [*enumerate(node.args), *((word.arg, word.value) for word in node.keywords)]:
            if called and _holder(value):
                self.passed.append((called, at, _holder(value)))
            elif called and at == "storage" or called == "build_tabs" and at == 1:  # the dictionary written into the call
                self._filled("storage", value)
        self.generic_visit(node)


def _holder(node) -> str:
    """`storage` for storage and for self.storage"""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _missing_entries(trees: dict[str, ast.AST], elsewhere: set[str], made: set[str]) -> list[dict]:
    texts = {t.id: n.value.value for tree in trees.values() for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
             and isinstance(n.value.value, str) for t in n.targets if isinstance(t, ast.Name)}
    files = [_Shared(path, texts) for path in trees]
    for file in files:
        file.visit(trees[file.path])
    takes, names = [pair for f in files for pair in f.takes], {"storage"}
    for _ in range(4):  # a helper may hand it on to the next one
        for called, at, given in [p for f in files for p in f.passed]:
            if given in names:
                names |= {at} if isinstance(at, str) else {name for function, given in takes if function == called for name in given[at:at + 1]}
    stored = {key for f in files for name, key in f.stores if name in names}
    open_ended = any(name in names for f in files for name in f.unknown)
    return [{"kind": "unstored", "name": key, "path": f.path, "line": line, "text": how, "default": default, "stored": sorted(stored)} for f in files if f.path not in PLATFORM_FILES
            for key, line, how, default in f.reads
            if key not in stored and not any(re.fullmatch(p, key) for p in made) and not (open_ended and key in elsewhere)]


CONTROLS = {"AutocompleteInput", "Button", "Checkbox", "CheckboxButtonGroup", "CheckboxGroup", "ColorPicker", "DatePicker", "DateRangeSlider", "DateSlider",
            "Dropdown", "FileInput", "MultiChoice", "MultiSelect", "NumericInput", "PasswordInput", "RadioButtonGroup", "RadioGroup", "RangeSlider", "Select",
            "Slider", "Spinner", "Switch", "TextAreaInput", "TextInput", "Toggle"}
LAYOUTS = {"control_panel", "tab_layout", "column", "row", "layout", "gridplot", "grid", "Column", "Row", "GridBox", "Group", "GroupBox", "TabPanel", "Tabs"}
LOOKS = {"visible", "disabled", "title", "label", "labels", "options", "width", "height", "sizing_mode", "styles", "margin", "stylesheets", "css_classes",
         "description", "name", "tags", "placeholder"}  # of a control; reading them is not using what the learner chose


def _idle_controls(path: str, tree: ast.AST) -> list[dict]:
    """Controls whose variable only appears where the page is laid out: nothing reads the value, nothing listens."""
    above = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    placing = LAYOUTS - {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}  # a `row` of the module's own may do more

    def around(node, kinds):
        while node in above and not isinstance(node, kinds):
            node = above[node]
        return node

    def only_placed(name: ast.Name) -> bool:
        node, parent = name, above[name]
        if isinstance(parent, ast.Attribute):
            return parent.attr in LOOKS or not isinstance(parent.ctx, ast.Load)
        while isinstance(parent, (ast.List, ast.Tuple, ast.Starred, ast.keyword)):
            node, parent = parent, above[parent]
        return isinstance(parent, ast.Call) and node is not parent.func and _holder(parent.func) in placing

    found = []
    for made in ast.walk(tree):
        if not (isinstance(made, ast.Assign) and len(made.targets) == 1 and isinstance(made.targets[0], ast.Name) and isinstance(made.value, ast.Call)
                and _holder(made.value.func) in CONTROLS):
            continue
        given, name = {k.arg: k.value for k in made.value.keywords}, made.targets[0].id
        options = given.get("options")
        if None in given or "disabled" in given or isinstance(options, (ast.List, ast.Tuple)) and len(options.elts) < 2:
            continue  # built from a dictionary, off for now, or with nothing to choose
        within = around(above[made], (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module))
        uses = [n for n in ast.walk(within) if isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)]
        if uses and all(only_placed(n) for n in uses) and any(not isinstance(above[n], ast.Attribute) for n in uses):
            title = given.get("title") or given.get("label")
            title = title.value if isinstance(title, ast.Constant) else name
            found.append({"kind": "idle", "name": str(title), "path": path, "line": made.lineno, "text": _holder(made.value.func)})
    return found


def find(module: Path, file_set: dict | None = None) -> list[dict]:
    """[{"kind": "unstored" | "unused" | "idle", "name", "path", "line", "text"}], for the module's own code as it is, or as it
    will be with `file_set` written (its tests do not count: a test that stores the key by hand is how such a gap stays hidden)."""
    module, uses, data, trees, handed = Path(module), [], "", {}, set()
    for path, text in sources(module, file_set).items():
        try:
            tree = ast.parse(text.removeprefix("\ufeff"))
        except (SyntaxError, ValueError):
            continue
        if path.startswith("tests/"):
            handed |= {(_holder(call.func), key.value) for call in ast.walk(tree) if isinstance(call, ast.Call)
                       for given in (*call.args, *(word.value for word in call.keywords)) if isinstance(given, ast.Dict)
                       for key in given.keys if isinstance(key, ast.Constant)}
            continue
        trees[path] = tree
        seen = _Uses(path)
        seen.visit(trees[path])
        uses.append(seen)
    for file in sorted(module.rglob("*")):
        inside = file.relative_to(module)
        if file.suffix in DATA_SUFFIXES and not set(inside.parts[:-1]) & SKIP and inside.parts[0] != "tests" and file.is_file():
            data += file.read_text(encoding="utf-8", errors="replace")[:DATA_LIMIT] + "\n"
    data += "\n".join(f["content"][:DATA_LIMIT] for f in (file_set or {}).get("files", []) if Path(f["path"]).suffix in DATA_SUFFIXES)
    elsewhere, made = set().union(*(u.other for u in uses)), {p for u in uses for p in u.made if p}
    read = {key for u in uses for key, _, _ in u.reads}.union(*(u.optional for u in uses))
    passed = {key for u in uses for key, _ in u.settings}

    def traced(name: str) -> bool:
        return not NAME.match(name) or name in elsewhere or any(re.fullmatch(p, name) for p in made)

    found = list({(e["path"], e["name"]): e for e in reversed(_missing_entries(trees, elsewhere, made))}.values())[::-1]  # the first place of each
    done = {(e["path"], e["name"]) for e in found}
    for u in uses:
        if u.path in PLATFORM_FILES:  # they count as places that store a name; the platform answers for what they read
            continue
        for key, line, how in u.reads:
            if key not in passed and not traced(key) and not re.search(rf"\b{re.escape(key)}\b", data) and (u.path, key) not in done \
                    and (u.path.startswith("tabs/") or not any((name, key) in handed for name in u.within[line])):  # an argument the tests write out
                done.add((u.path, key))
                found.append({"kind": "unstored", "name": key, "path": u.path, "line": line, "text": how})
        for key, line in u.settings:
            if key not in read and not traced(key) and (u.path, key) not in done:
                done.add((u.path, key))
                found.append({"kind": "unused", "name": key, "path": u.path, "line": line, "text": key})
        found += _idle_controls(u.path, trees[u.path])
    return found


def added(before: list[dict], module: Path, file_set: dict | None = None) -> list[dict]:
    """The loose ends this work left: those not there `before` it."""
    old = {(e["kind"], e["name"]) for e in before}
    return [e for e in find(module, file_set) if (e["kind"], e["name"]) not in old]


def line(end: dict) -> str:
    where = f"{end['path']}:{end['line']}"
    if end["kind"] == "idle":
        return (f"{where} puts the {end['text']} \"{end['name']}\" on the page, but nothing in that file reads its value or listens to it, so it does nothing: "
                "use it where it belongs")
    if "stored" in end:
        return (f"{where} {'looks for' if end['default'] else 'reads'} {end['text']}, but no file of the module ever stores \"{end['name']}\" there, "
                f"so {'it is never found' if end['default'] else 'this part cannot work'}: store it where it is made, or read the entry that has it"
                + (f" (stored there: {', '.join(end['stored'][:12])})" if end["stored"] else ""))
    if end["kind"] == "unstored":
        return f"{where} reads {end['text']}, but no file of the module ever stores \"{end['name']}\", so this part cannot work"
    return f"{where} passes the control's value on as \"{end['name']}\", but no file of the module reads it, so the control does nothing"
