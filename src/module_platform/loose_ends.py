"""What a change leaves unconnected: data that is read but that nothing stores, and a control whose value nothing uses.

Both come from a live change (2026-12-27). "Enable ensemble on uploaded data" made the E-SINDy tab read
base["observed_full"], which no file ever stored, so the feature failed for every upload while all 70 tests passed. The
same tab passed ensemble_seed and aggregation to an engine that never looked at either.

Read from the syntax tree, without running anything. Only a name with no other trace in the module is reported: one that
is written in any way, or appears in a data file, or could be put together from pieces ("data%d"), is left alone, and so is
a read that has its own default.

Three rules are stricter, because their names are certain. The dictionary the tabs share is always called `storage`, so an entry
that a tab reads and that no file stores there is missing, also with a default and whatever else carries that name; and a setting
that a control stores there and that no file looks at again changes nothing in the other tabs. And a control that lies on the page
while its variable is used nowhere else cannot do anything.
"""
from __future__ import annotations

import ast
import re
from pathlib import Path

from .artifacts import PLATFORM_FILES
from .static_pass import files_of, sources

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
        self.words: set[str] = set()  # texts that may name an entry to read: `for name in ("depth", "seed")`
        self.made: list[str] = []  # patterns of names made while running: "data%d", f"pred_{k}", "x" + str(k)
        self.settings: list[tuple[str, int]] = []  # keys whose value comes straight from a control
        self._keys: set[int] = set()
        self._stored: set[int] = set()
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
        if isinstance(node.ctx, ast.Load) and isinstance(key, ast.Constant) and isinstance(key.value, str) and _holder(node.value) != "Literal":
            self._read(node, key, f'{ast.unparse(node.value)[:40]}["{key.value}"]')
        elif isinstance(node.ctx, ast.Store):
            self._stored.add(id(key))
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
            if id(node) not in self._stored:
                self.words.add(node.value)

    def visit_arg(self, node):
        self.other.add(node.arg)

    def visit_ClassDef(self, node):  # list["Run"] names a class
        self.other.add(node.name)
        self.generic_visit(node)

    def visit_alias(self, node):
        self.other.add(node.asname or node.name)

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
    """What one file reads from the shared dictionary `storage`, and what it stores in any dictionary. What goes by another name is
    followed through assignments and calls; `escapes` says that this is not possible everywhere."""

    def __init__(self, path: str, texts: dict[str, str]):
        self.path, self.texts = path, texts  # texts: names that stand for a fixed text (`RUN = "latest_run"`)
        self.reads: list[tuple[str, int, str, bool]] = []  # key, line, how it is written, whether it has a default
        self.stores: list[tuple[str, str]] = []  # (the dictionary's name here, or "", key)
        self.unknown: list[str] = []  # dictionaries that get a key only known while running
        self.same: list[tuple[str, str]] = []  # (another name, the dictionary's name here)
        self.passed: list[tuple[str, int | str, ast.AST]] = []  # (function, position or keyword, what it gets)
        self.takes: list[tuple[str, list[str]]] = []  # (function or class, its parameters)
        self.settings: list[tuple[str, str, int]] = []  # (the dictionary's name here, key, line): what a control writes there
        self.whole: list[str] = []  # dictionaries that are read as a whole (`storage.items()`, `fit(**storage)`), or by a name only known while running
        self._new = ""  # what `def moved(attr, old, new)` calls the value it is given

    def _store(self, name: str, key) -> None:
        text = self._text(key)
        if text is not None:
            self.stores.append((name, text))
        elif not isinstance(key, ast.Tuple):
            self.unknown.append(name)

    def _text(self, key) -> str | None:
        if isinstance(key, ast.Constant):
            return str(key.value)
        return self.texts.get(key.id) if isinstance(key, ast.Name) else None

    def filled(self, name: str, value) -> None:
        """`storage = {...}` or `storage.update({...})`; a dictionary that comes from elsewhere may hold anything."""
        if _holder(value):
            self.same.append((name, _holder(value)))
        elif isinstance(value, ast.Dict):
            for key in value.keys:
                self._store(name, key) if key is not None else self.unknown.append(name)
        elif isinstance(value, ast.Call) and _holder(value.func) == "dict" and not value.args:
            for word in value.keywords:
                self._store(name, ast.Constant(word.arg)) if word.arg else self.unknown.append(name)
        elif value is not None and not isinstance(value, ast.Constant):
            self.unknown.append(name)

    def _setting(self, name: str, key, value) -> None:
        if self._text(key) and (_from_control(value) or any(isinstance(n, ast.Name) and n.id == self._new for n in ast.walk(value))):
            self.settings.append((name, self._text(key), value.lineno))

    def visit_FunctionDef(self, node):
        given, outer = [a.arg for a in (*node.args.posonlyargs, *node.args.args) if a.arg not in ("self", "cls")], self._new
        if not isinstance(node, ast.Lambda):
            self.takes.append((node.name, given))
        if len(given) == 3 and given[1].strip("_") in ("", "o", "old"):
            self._new = given[2]
        self.generic_visit(node)
        self._new = outer

    visit_AsyncFunctionDef = visit_Lambda = visit_FunctionDef

    def visit_ClassDef(self, node):
        self.generic_visit(node)
        self.takes += [(node.name, given) for name, given in self.takes if name == "__init__"]

    def visit_Assign(self, node):
        for target in node.targets:
            if _holder(target):
                self.filled(_holder(target), node.value)
            if isinstance(target, ast.Subscript):
                self._setting(_holder(target.value), target.slice, node.value)
        self.generic_visit(node)

    def visit_Attribute(self, node):
        if node.attr not in ("get", "setdefault", "update", "__setitem__", "pop", "clear"):
            self.whole.append(_holder(node.value))
        self.generic_visit(node)

    def _one(self, node):
        if _holder(node.target):
            self.filled(_holder(node.target), node.value)
        self.generic_visit(node)

    visit_AnnAssign = visit_AugAssign = visit_NamedExpr = _one

    def visit_For(self, node):
        self.whole.append(_holder(node.iter))
        if _holder(node.target):
            self.unknown.append(_holder(node.target))
        self.generic_visit(node)

    visit_comprehension = visit_For

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Store):
            self._store(_holder(node.value), node.slice)
        elif isinstance(node.ctx, ast.Load) and _holder(node.value) == "storage" and self._text(node.slice):
            self.reads.append((self._text(node.slice), node.lineno, f'storage["{self._text(node.slice)}"]', False))
        elif isinstance(node.ctx, ast.Load) and not self._text(node.slice):
            self.whole.append(_holder(node.value))
        self.generic_visit(node)

    def visit_Compare(self, node):
        if len(node.ops) == 1 and isinstance(node.ops[0], (ast.In, ast.NotIn)) and _holder(node.comparators[0]) == "storage" and self._text(node.left):
            self.reads.append((self._text(node.left), node.lineno, f'"{self._text(node.left)}" in storage', True))
        self.generic_visit(node)

    def visit_Call(self, node):
        does, name = (node.func.attr, _holder(node.func.value)) if isinstance(node.func, ast.Attribute) else ("", "")
        if does in ("get", "pop") and node.args and not self._text(node.args[0]):
            self.whole.append(name)
        if node.args and does in ("setdefault", "__setitem__"):
            self._store(name, node.args[0])
        elif does == "update":
            for value in node.args:
                self.filled(name, value)
            for word in node.keywords:
                self._store(name, ast.Constant(word.arg)) if word.arg else self.unknown.append(name)
                self._setting(name, ast.Constant(word.arg), word.value) if word.arg else None
        elif node.args and does == "get" and name == "storage" and self._text(node.args[0]):
            self.reads.append((self._text(node.args[0]), node.lineno, f'storage.get("{self._text(node.args[0])}")', True))
        self.whole += [_holder(word.value) for word in node.keywords if word.arg is None]
        called = _holder(node.func)
        if called in ONLY_READ - {"len", "bool", "isinstance", "id"}:
            self.whole += map(_holder, node.args)
        if called:
            self.passed += [(called, at, value) for at, value in [*enumerate(node.args), *((word.arg, word.value) for word in node.keywords if word.arg)]]
        self.generic_visit(node)


def _holder(node) -> str:
    """`storage` for storage and for self.storage"""
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


ONLY_READ = {"len", "bool", "isinstance", "print", "list", "sorted", "set", "repr", "id"}


def _escapes(tree: ast.AST, names: set[str], functions: set[str]) -> bool:
    """Whether the shared dictionary goes where it cannot be followed: into `partial(keep, storage)`, `args=(storage,)`, a returned value."""
    above = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if _holder(node) not in names or not isinstance(node.ctx, ast.Load) or isinstance(above[node], (ast.Attribute, ast.Compare, ast.UnaryOp, ast.Expr, ast.If, ast.For)):
            continue
        parent = above[above[node]] if isinstance(above[node], ast.keyword) else above[node]
        if isinstance(parent, ast.Subscript) and parent.value is node or isinstance(parent, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            continue
        if not (isinstance(parent, ast.Call) and (_holder(parent.func) in functions | ONLY_READ or _holder(parent.func) == "update")):
            return True
    return False


def _missing_entries(trees: dict[str, ast.AST], elsewhere: set[str], made: set[str], data: str, read: set[str]) -> list[dict]:
    """Entries of the shared dictionary that a tab reads and nobody stores, and settings a control stores there that nobody reads.
    `read`: every name that is a key or a text of its own somewhere."""
    texts = {t.id: n.value.value for tree in trees.values() for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
             and isinstance(n.value.value, str) for t in n.targets if isinstance(t, ast.Name)}
    files = [_Shared(path, texts) for path in trees]
    for file in files:
        file.visit(trees[file.path])
    takes: dict[str, list] = {"build_tabs": [["engine", "storage"]]}
    for function, given in [pair for f in files for pair in f.takes]:
        takes.setdefault(function, []).append(given)
    names = {"storage"} | {given[1] for function in takes for given in takes[function] if function.endswith("_tab_layout") and len(given) > 1}  # the kit hands it to each tab
    for file in files:  # what a call gives a parameter, that parameter holds
        for called, at, value in file.passed:
            for name in {at} if isinstance(at, str) else {name for given in takes.get(called, ()) for name in given[at:at + 1]}:
                file.filled(name, value)
    same = [pair for f in files for pair in f.same]
    for _ in range(4):  # a helper may hand it on to the next one
        names |= {name for pair in same if names & set(pair) for name in pair}
    followed = not any(_escapes(tree, names, set(takes)) for path, tree in trees.items() if path not in PLATFORM_FILES)
    stored = {key for f in files for name, key in f.stores if name in names or not followed}
    open_ended = not followed or any(name in names for f in files for name in f.unknown)
    looked_at = read | {key for f in files for key, _, _, _ in f.reads}
    unread = [] if not followed or any(name in names for f in files for name in f.whole) else [
        {"kind": "unread", "name": key, "path": f.path, "line": line, "text": key} for f in files if f.path not in PLATFORM_FILES
        for name, key, line in f.settings if name in names and key not in looked_at and not any(re.fullmatch(p, key) for p in made)]
    return unread + [{"kind": "unstored", "name": key, "path": f.path, "line": line, "text": how, "default": default, "stored": sorted({key for g in files for name, key in g.stores if name in names})}
            for f in files if f.path not in PLATFORM_FILES for key, line, how, default in f.reads
            if key not in stored and not any(re.fullmatch(p, key) for p in made)
            and not (open_ended and (key in elsewhere or re.search(rf"\b{re.escape(key)}\b", data)))]


CONTROLS = {"AutocompleteInput", "Button", "Checkbox", "CheckboxButtonGroup", "CheckboxGroup", "ColorPicker", "DatePicker", "DateRangeSlider", "DateSlider",
            "Dropdown", "FileInput", "MultiChoice", "MultiSelect", "NumericInput", "PasswordInput", "RadioButtonGroup", "RadioGroup", "RangeSlider", "Select",
            "Slider", "Spinner", "Switch", "TextAreaInput", "TextInput", "Toggle"}
LAYOUTS = {"control_panel", "tab_layout", "column", "row", "layout", "gridplot", "grid", "Column", "Row", "GridBox", "Group", "GroupBox", "TabPanel", "Tabs"}
LOOKS = {"visible", "disabled", "title", "label", "labels", "options", "width", "height", "sizing_mode", "styles", "margin", "stylesheets", "css_classes",
         "description", "name", "tags", "placeholder"}  # of a control; reading them is not using what the learner chose
SHOWS = {"TextInput", "TextAreaInput", "NumericInput"}  # may show a result: what the code writes there is its use


def _looked_up(trees: dict[str, ast.AST]) -> bool:
    """Whether the code takes controls out of a finished layout: `panel.children[0]`, `panel.select({"title": "Seed"})`."""
    for tree in trees.values():
        filled = {node.value for node in ast.walk(tree) if isinstance(node, ast.Subscript) and not isinstance(node.ctx, ast.Load)}  # layout.children[1] = plot
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "children" and isinstance(node.ctx, ast.Load) and node not in filled:
                return True
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in ("select", "select_one", "get_model_by_name") and "Tool" not in ast.unparse(node):
                return True
    return False


def _idle_controls(path: str, tree: ast.AST, beside: set[str]) -> list[dict]:
    """Controls that only appear where the page is laid out: nothing reads the value, nothing listens. `beside`: names other files use."""
    above = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    placing = LAYOUTS - {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}  # a `row` of the module's own may do more

    def around(node, kinds):
        while node in above and not isinstance(node, kinds):
            node = above[node]
        return node

    def only_placed(node, kind: str) -> bool:
        parent = above[node]
        if isinstance(parent, ast.Attribute):
            return parent.attr in LOOKS or not isinstance(parent.ctx, ast.Load) and not (parent.attr == "value" and kind in SHOWS)
        while isinstance(parent, (ast.List, ast.Tuple, ast.Starred, ast.keyword)):
            node, parent = parent, above[parent]
        return isinstance(parent, ast.Call) and node is not parent.func and _holder(parent.func) in placing

    found = []
    for made in ast.walk(tree):
        if not (isinstance(made, ast.Call) and _holder(made.func) in CONTROLS):
            continue
        kind, given, parent = _holder(made.func), {k.arg: k.value for k in made.keywords}, above[made]
        options = given.get("options")
        if None in given or "disabled" in given or any(word.startswith("js_") for word in given) or isinstance(options, (ast.List, ast.Tuple)) and len(options.elts) < 2:
            continue  # built from a dictionary, off for now, connected in the browser, or with nothing to choose
        name = ""
        if isinstance(parent, (ast.Assign, ast.AnnAssign)) and parent.value is made:
            target, *more = parent.targets if isinstance(parent, ast.Assign) else [parent.target]
            within = around(parent, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.Module)) if isinstance(target, ast.Name) else tree
            name = "" if more else _holder(target)
            if not name or within is tree and name in beside:
                continue
            uses = [n for n in ast.walk(within) if type(n) is type(target) and _holder(n) == name and isinstance(n.ctx, ast.Load)]
            if not all(only_placed(n, kind) for n in uses) or all(isinstance(above[n], ast.Attribute) for n in uses):
                continue
        elif not only_placed(made, kind):  # written straight into the layout, no name leads to it
            continue
        title = given.get("title") or given.get("label")
        title = title.value if isinstance(title, ast.Constant) else name or kind
        found.append({"kind": "idle", "name": str(title), "path": path, "line": made.lineno, "text": kind})
    return found


def find(module: Path, file_set: dict | None = None) -> list[dict]:
    """[{"kind": "unstored" | "unused" | "unread" | "idle", "name", "path", "line", "text"}], for the module's own code as it is, or as it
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
    for file in files_of(module):
        if file.suffix in DATA_SUFFIXES and file.relative_to(module).parts[0] != "tests":
            data += file.read_text(encoding="utf-8", errors="replace")[:DATA_LIMIT] + "\n"
    data += "\n".join(f["content"][:DATA_LIMIT] for f in (file_set or {}).get("files", []) if Path(f["path"]).suffix in DATA_SUFFIXES)
    elsewhere, made = set().union(*(u.other for u in uses)), {p for u in uses for p in u.made if p}
    read = {key for u in uses for key, _, _ in u.reads}.union(*(u.optional for u in uses))
    passed = {key for u in uses for key, _ in u.settings}

    def traced(name: str) -> bool:
        return not NAME.match(name) or name in elsewhere or any(re.fullmatch(p, name) for p in made)

    # A dictionary that makes what it does not have: `COLORS["trials"]` gets a colour. It was called missing in a live build (2026-12-29).
    makers = {"defaultdict", "Counter"} | {c.name for tree in trees.values() for c in ast.walk(tree) if isinstance(c, ast.ClassDef)
                                           and any(isinstance(f, ast.FunctionDef) and f.name == "__missing__" for f in c.body)}
    makes = {t.id for tree in trees.values() for n in ast.walk(tree) if isinstance(n, ast.Assign) and isinstance(n.value, ast.Call) and _holder(n.value.func) in makers
             for t in n.targets if isinstance(t, ast.Name)} | (set() if (module / "module_theme.py").is_file() else {"COLORS"})  # the kit is put in with the first files
    makes |= {alias.asname for tree in trees.values() for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for alias in n.names if alias.asname and alias.name in makes}
    found = list({(e["path"], e["name"]): e for e in reversed(_missing_entries(trees, elsewhere, made, data, read.union(*(u.words for u in uses))))}.values())[::-1]  # the first place of each
    done = {(e["path"], e["name"]) for e in found}
    looked_up = _looked_up({path: tree for path, tree in trees.items() if path not in PLATFORM_FILES})
    named = {path: {n.attr if isinstance(n, ast.Attribute) else n.name for n in ast.walk(tree) if isinstance(n, (ast.Attribute, ast.alias))} for path, tree in trees.items()}
    for u in uses:
        if u.path in PLATFORM_FILES:  # they count as places that store a name; the platform answers for what they read
            continue
        for key, line, how in u.reads:
            if key not in passed and not traced(key) and how.split("[")[0].split(".")[-1] not in makes and not re.search(rf"\b{re.escape(key)}\b", data) and (u.path, key) not in done \
                    and (u.path.startswith("tabs/") or not any((name, key) in handed for name in u.within[line])):  # an argument the tests write out
                done.add((u.path, key))
                found.append({"kind": "unstored", "name": key, "path": u.path, "line": line, "text": how})
        for key, line in u.settings:
            if key not in read and not traced(key) and (u.path, key) not in done:
                done.add((u.path, key))
                found.append({"kind": "unused", "name": key, "path": u.path, "line": line, "text": key})
        if not looked_up:
            found += _idle_controls(u.path, trees[u.path], set().union(*(names for path, names in named.items() if path != u.path)))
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
    if end["kind"] == "unread":
        return (f"{where} stores a control's value as storage[\"{end['name']}\"], but no file of the module reads that entry, so the other tabs do not follow the control: "
                "read it where the result is made or drawn, or do not store it")
    if "stored" in end:
        return (f"{where} {'looks for' if end['default'] else 'reads'} {end['text']}, but no file of the module ever stores \"{end['name']}\" there, "
                f"so {'it is never found' if end['default'] else 'this part cannot work'}: store it where it is made, or read the entry that has it"
                + (f" (stored there: {', '.join(end['stored'][:12])})" if end["stored"] else ""))
    if end["kind"] == "unstored":
        return f"{where} reads {end['text']}, but no file of the module ever stores \"{end['name']}\", so this part cannot work"
    return f"{where} passes the control's value on as \"{end['name']}\", but no file of the module reads it, so the control does nothing"
