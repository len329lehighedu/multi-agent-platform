"""What a repair changed in the tests, found by code. The Builder must make the tests pass and also writes them, so every
change to what a failing test checks goes to the Tester (build._judge_tests); this module says which changes those are.

An audit (2026-12-27) got past the earlier rule, which looked for numbers and assertions that were gone: a test could be
deleted, skipped, left early, wrapped in try/except, or given `3 * TOL`. So a test is now compared whole, with what it
uses in its own file (helpers, constants, setUp, decorators), after dropping what plainly does not matter: comments,
docstrings, failure messages, formatting, the name of a constant, and how a widget is looked up.
"""

from __future__ import annotations

import ast
import difflib
import copy
import operator
import re
import textwrap
from collections import Counter
from pathlib import Path

from .artifacts import LAYOUT_LISTS

FINDERS = {"select", "select_one", "references"}  # Bokeh's own ways to find a model
HELD_BY = {"data_source", "child", "glyph"}  # what a found widget, tab or glyph renderer holds
SKIPS = {"skip", "skipIf", "skipUnless", "expectedFailure"}
FIXTURES = {"setUp", "tearDown", "setUpClass", "tearDownClass", "asyncSetUp", "asyncTearDown", "run", "__init__", "__call__"}
MODULE_FIXTURES = {"setUpModule", "tearDownModule", "load_tests"}
ONE = {"assertTrue", "assertFalse", "assertIsNone", "assertIsNotNone"}
THREE = {"assertAlmostEqual", "assertNotAlmostEqual"}  # (first, second, places, msg)
OPERATORS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
             ast.Pow: operator.pow, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}
Functions = (ast.FunctionDef, ast.AsyncFunctionDef)


def _value(node, constants: dict):
    """The number an expression of constants stands for (`3 * TOL`), or None."""
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, (int, float)) and not isinstance(node.value, bool) else None
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in ("self", "cls"):
        return constants.get(f"self.{node.attr}")
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
        value = _value(node.operand, constants)
        return -value if value is not None else None
    if isinstance(node, ast.BinOp) and type(node.op) in OPERATORS:
        left, right = _value(node.left, constants), _value(node.right, constants)
        if left is None or right is None or (isinstance(node.op, ast.Pow) and abs(right) > 64):
            return None
        try:
            return OPERATORS[type(node.op)](left, right)
        except (ArithmeticError, ValueError):
            return None
    return None


def _name(node) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _is_assert(node) -> bool:
    return isinstance(node, ast.Assert) or (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                                            and isinstance(node.value.func, ast.Attribute) and node.value.func.attr.startswith("assert"))


def _is_lookup(node, finders: set[str], found: set[str] = frozenset()) -> bool:
    """An expression that only finds a widget or plot in a layout. `finders`: the file's own search helpers; `found`:
    local names that hold such a result."""
    again = lambda inner: _is_lookup(inner, finders, found)
    if isinstance(node, ast.Name):
        return node.id in found
    if isinstance(node, ast.Subscript):  # children[0]; a slice of data is not a place in the layout
        return not isinstance(node.slice, ast.Slice) and again(node.value)
    if isinstance(node, ast.Attribute):
        return node.attr in LAYOUT_LISTS or (node.attr in HELD_BY and again(node.value))
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute):
            return node.func.attr in FINDERS or (_name(node.func.value) in ("self", "cls") and node.func.attr in finders)
        return isinstance(node.func, ast.Name) and (node.func.id in finders or (
            node.func.id in ("next", "list", "iter") and bool(node.args) and again(node.args[0])))
    if isinstance(node, (ast.GeneratorExp, ast.ListComp)):
        target = {n.id for g in node.generators for n in ast.walk(g.target) if isinstance(n, ast.Name)}
        return all(again(g.iter) for g in node.generators) and (_name(node.elt) in target or _is_lookup(node.elt, finders, target))
    return False


def _is_finder(function) -> bool:
    """A helper that only walks the layout and returns what it finds: it asserts nothing, compares no number, changes nothing."""
    looks = False
    for node in ast.walk(function):
        if isinstance(node, ast.Assert) or (isinstance(node, ast.Attribute) and (node.attr.startswith("assert") or isinstance(node.ctx, ast.Store))):
            return False
        if isinstance(node, ast.Compare) and any(_value(side, {}) is not None for side in (node.left, *node.comparators)):
            return False
        if isinstance(node, ast.Call) and _name(node.func) not in {
                *FINDERS, function.name, "isinstance", "next", "list", "iter", "hasattr", "getattr", "append", "extend", "lower", "strip",
                "AssertionError", "LookupError", "KeyError", "ValueError", "type"}:
            return False
        looks = looks or (isinstance(node, ast.Attribute) and node.attr in LAYOUT_LISTS | FINDERS) \
            or (isinstance(node, ast.Constant) and node.value in LAYOUT_LISTS)
    return looks


class _Plain(ast.NodeTransformer):
    """A test without what plainly does not change what it checks."""

    def __init__(self, constants: dict, finders: set[str], found: set[str] = frozenset()):
        self.constants, self.finders, self.found = constants, finders, found

    def visit(self, node):
        if isinstance(node, ast.expr) and isinstance(getattr(node, "ctx", None) or ast.Load(), ast.Load):
            if _is_lookup(node, self.finders, self.found):
                return ast.Name("<lookup>", ast.Load())
            value = _value(node, self.constants)
            if value is not None:
                try:
                    return ast.Constant(round(float(value), 12))
                except (OverflowError, ValueError):
                    return node
        node = super().visit(node)
        if isinstance(getattr(node, "body", None), list) and not node.body and not isinstance(node, ast.Module):
            node.body = [ast.Pass()]
        return node

    def visit_Expr(self, node):
        if isinstance(node.value, ast.Constant) or (isinstance(node.value, ast.Call) and _name(node.value.func) == "print"):
            return None
        return self.generic_visit(node)

    def visit_Assign(self, node):
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) and node.targets[0].id in self.found:
            return None  # its uses read as the lookup itself
        return self.generic_visit(node)

    def visit_Assert(self, node):
        node.msg = None
        return self.generic_visit(node)

    def visit_Call(self, node):
        name = _name(node.func)
        if name.startswith("assert") and isinstance(node.func, ast.Attribute):
            if "Raises" not in name and "Warns" not in name:
                node.args = node.args[:1 if name in ONE else 3 if name in THREE else 2]
            node.keywords = [k for k in node.keywords if k.arg != "msg"]
        node.keywords = sorted(node.keywords, key=lambda k: k.arg or "")
        return self.generic_visit(node)


class _File:
    """A test file as its tests see it."""

    def __init__(self, source: str):
        self.source, self.tree = source, ast.parse(source)
        self.functions, self.classes, self.assigned, self.imports, self.others = {}, {}, {}, {}, []
        for node in self.tree.body:
            if isinstance(node, Functions):
                self.functions[node.name] = node
            elif isinstance(node, ast.ClassDef):
                self.classes[node.name] = node
            elif isinstance(node, ast.Assign) and all(isinstance(t, ast.Name) for t in node.targets):
                self.assigned.update({t.id: node.value for t in node.targets})
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.value is not None:
                self.assigned[node.target.id] = node.value
            elif isinstance(node, ast.Import):
                self.imports.update({a.asname or a.name.split(".")[0]: a.name if a.asname else a.name.split(".")[0] for a in node.names})
            elif isinstance(node, ast.ImportFrom) and all(a.name != "*" for a in node.names):
                self.imports.update({a.asname or a.name: f"{'.' * node.level}{node.module or ''}.{a.name}" for a in node.names})
            elif not (isinstance(node, ast.If) and "__name__" in ast.dump(node.test)) and not (
                    isinstance(node, ast.Expr) and (isinstance(node.value, ast.Constant) or ast.unparse(node).startswith("sys.path"))):
                self.others.append(node)  # a patch of TestCase, a star import, a try around imports
        self.constants: dict = {}
        for _ in range(3):  # a constant made of constants
            self.constants.update({name: v for name, node in self.assigned.items() if (v := _value(node, self.constants)) is not None})
        self.finders = {name for name, node in self.functions.items() if _is_finder(node)}

    def tests(self) -> list[tuple]:
        """(class name or None, test function) of every test, the last definition when one is written twice."""
        found = {(None, name): node for name, node in self.functions.items()}
        found.update({(cls, name): node for cls in self.classes for name, node in self.methods(self.classes[cls]).items()})
        return [(cls, node) for (cls, name), node in found.items() if name.startswith("test")]

    @staticmethod
    def methods(cls: ast.ClassDef) -> dict:
        return {node.name: node for node in cls.body if isinstance(node, Functions)}

    def family(self, name: str | None) -> list[ast.ClassDef]:
        """A class and its base classes in this file."""
        found, todo = [], [name]
        while todo:
            cls = self.classes.get(todo.pop(0))
            if cls is not None and cls not in found:
                found.append(cls)
                todo += [_name(base) for base in cls.bases]
        return found

    def segment(self, node) -> str:
        """The source of a function or class header with its decorators (which ast leaves out)."""
        first = min([node.lineno, *(d.lineno for d in getattr(node, "decorator_list", []))])
        last = node.body[0].lineno - 1 if isinstance(node, ast.ClassDef) else node.end_lineno
        return "\n".join(self.source.splitlines()[first - 1:max(last, first)])

    def facts(self, cls: str | None, test) -> dict:
        """{"body": statements, "skips", "fixed": what always applies, "uses": what the test reaches in this file}, each
        plain; "shown": the source of those parts, and "values": the constants, for the reader of a change."""
        family = self.family(cls)
        methods, attributes = {}, {}
        for owner in reversed(family):
            methods.update(self.methods(owner))
            attributes.update({t.id: n.value for n in owner.body if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None
                               for t in (n.targets if isinstance(n, ast.Assign) else [n.target]) if isinstance(t, ast.Name)})
        constants = {**self.constants, **{f"self.{k}": v for k, n in attributes.items() if (v := _value(n, self.constants)) is not None}}
        finders = self.finders | {name for name, node in methods.items() if _is_finder(node)}
        fixed, uses, shown, values, reached, todo = {}, {}, {}, {}, set(), []

        def plain(node):
            local = Counter(n.id for n in ast.walk(node) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store))
            arguments = {a.arg for a in ast.walk(node) if isinstance(a, ast.arg)}
            found: set[str] = set()
            for _ in range(4):  # a widget found inside a found container
                found |= {n.targets[0].id for n in ast.walk(node) if isinstance(n, ast.Assign) and len(n.targets) == 1
                          and isinstance(n.targets[0], ast.Name) and local[n.targets[0].id] == 1 and _is_lookup(n.value, finders, found)}
            own = {k: v for k, v in constants.items() if k not in local and k not in arguments}
            for inner in ast.walk(node):  # written into the dump as numbers; the reader still needs to see `TOL = 0.45`
                name = f"self.{inner.attr}" if isinstance(inner, ast.Attribute) and _name(inner.value) in ("self", "cls") else getattr(inner, "id", "")
                if name in own:
                    source = attributes.get(name[5:]) if name.startswith("self.") else self.assigned.get(name)
                    values[name] = shown[name] = f"{name} = {ast.unparse(source)}"
            return _Plain(own, finders, found).visit(copy.deepcopy(node))

        def follow(node):
            for inner in ast.walk(node):
                if isinstance(inner, ast.Name) and inner.id != "<lookup>":
                    todo.append(inner.id)
                elif isinstance(inner, ast.Attribute) and isinstance(inner.value, ast.Name) and inner.value.id in ("self", "cls", *self.classes):
                    todo.append(f"self.{inner.attr}")

        def dump(node):
            node = plain(node)
            follow(node)
            return ast.dump(node)

        def is_skip(node):
            return _name(node.func if isinstance(node, ast.Call) else node) in SKIPS

        skips = {ast.dump(d) for owner in (test, *family) for d in owner.decorator_list if is_skip(d)}
        body = plain(test)
        body.decorator_list = [d for d in body.decorator_list if not is_skip(d)]
        follow(body)
        fixed["decorators"] = [ast.dump(d) for d in body.decorator_list] + [ast.dump(body.args)]
        for owner in family:
            fixed["class"] = fixed.get("class", []) + [ast.dump(n) for n in (*owner.bases, *owner.keywords, *owner.decorator_list) if not is_skip(n)]
        if family:
            shown["class"] = self.segment(family[0])
        for name, node in [*((n, methods[n]) for n in FIXTURES if n in methods), *((n, self.functions[n]) for n in MODULE_FIXTURES if n in self.functions)]:
            fixed[name], shown[name] = dump(node), self.segment(node)
        fixed["file"] = [dump(node) for node in self.others]
        shown["file"] = "\n".join(ast.unparse(node) for node in self.others)
        while todo:
            name = todo.pop()
            if name in reached:
                continue
            reached.add(name)
            node = None
            if name.startswith("self."):
                short = name[5:]
                node = methods.get(short) if short not in finders else None
                if node is None and f"self.{short}" not in constants:
                    node = attributes.get(short)
            elif name in self.functions:
                node = self.functions[name] if name not in finders else None
            elif name in self.classes and name not in {c.name for c in family}:
                node = self.classes[name]
            elif name in self.assigned:
                node = self.assigned[name] if name not in constants else None
            elif name in self.imports:
                uses[f"import {name}"], shown[f"import {name}"] = self.imports[name], f"{name} comes from {self.imports[name]}"
            if node is not None and node is not test:
                uses[name] = dump(node)
                shown[name] = self.segment(node) if isinstance(node, Functions) else ast.unparse(node) if isinstance(node, ast.ClassDef) \
                    else f"{name} = {ast.unparse(node)}"
        return {"body": body.body, "skips": skips, "fixed": fixed, "uses": uses, "shown": shown, "values": values}


def _same(old: dict, new: dict, loaded: bool) -> bool:
    """The test checks what it checked before, or more."""
    def parts(facts):
        uses = {k: v for k, v in facts["uses"].items() if loaded or not k.startswith("import ")}
        others = [d for d in facts["fixed"].get("file", []) if loaded or "Import" not in d]
        return uses, {**facts["fixed"], "file": others}

    (uses, fixed), (now_uses, now_fixed) = parts(old), parts(new)
    if new["skips"] - old["skips"] or fixed != now_fixed:
        return False
    before, after = [ast.dump(n) for n in old["body"]], [ast.dump(n) for n in new["body"]]
    if before == after:
        return uses == now_uses
    # Assertions added next to the ones it had make it stricter.
    kept = [d for d, n in zip(after, new["body"]) if d in before or not _is_assert(n)]
    return before == kept and all(now_uses.get(k) == v for k, v in uses.items()) and not any(
        k.startswith("self.assert") for k in now_uses.keys() - uses.keys())


def parse(source: str) -> _File | None:
    try:
        return _File(source)
    except (SyntaxError, ValueError):
        return None


def test_names(source: str) -> set[str]:
    file = parse(source)
    return {node.name for _, node in file.tests()} if file else set(re.findall(r"^\s*(?:async )?def (test\w*)", source, re.M))


def module_tests(module: Path) -> set[str]:
    """The names of every test in a module's folder."""
    return set().union(*(test_names(path.read_text(encoding="utf-8", errors="replace")) for path in (Path(module) / "tests").rglob("*.py")))


def changed_tests(before: str, after: str | None, names: set[str] | None, elsewhere: tuple = (), loaded: bool = True) -> list[dict]:
    """Tests of one file (`names`, or all) that no longer check what they did: [{"test", "before", "after"}].

    `after` is None when the file is deleted. `elsewhere`: the other files of the same repair, where a test may have
    moved. `loaded`: False when the file could not be imported, so a corrected import is not a change of the test."""
    old, new = parse(before), parse(after) if after is not None else None
    if old is None:  # it never ran: only text can be compared
        matter = lambda text: Counter(line.strip() for line in (text or "").splitlines() if re.search(r"\bassert|def test", line))
        return [{"test": "(whole file)", "before": before, "after": after or "(deleted)"}] if matter(before) - matter(after) else []
    if after is not None and new is None:
        return [{"test": node.name, "before": old.segment(node), "after": "(the new file does not parse)", "broken": True}
                for _, node in old.tests() if names is None or node.name in names]
    places = [file for file in (new, *(parse(text) for text in elsewhere)) if file is not None]
    changed = []
    for cls, test in old.tests():
        if names is not None and test.name not in names:
            continue
        options = [(file, owner, node) for file in places for owner, node in file.tests() if node.name == test.name]
        options.sort(key=lambda o: (o[0] is not new, o[1] != cls))
        facts = old.facts(cls, test)
        renamed = ""
        if not options and new is not None:
            # "returns_four_tabs" became "returns_five_tabs" when a tab was added: a correction, which was refused twice as a removed test (live, 2026-12-28).
            had = {node.name for _, node in old.tests()}
            alike = lambda node: difflib.SequenceMatcher(None, old.segment(test), new.segment(node)).ratio()
            found = max(((alike(node), owner, node) for owner, node in new.tests() if node.name not in had), key=lambda o: o[0], default=(0, None, None))
            if found[0] >= 0.6:
                options, renamed = [(new, found[1], found[2])], f"(renamed to {found[2].name})\n"
        if not options:
            changed.append({"test": test.name, "before": old.segment(test), "after": "(removed)" if after is not None else "(removed: its file is deleted)"})
            continue
        file, owner, node = options[0]
        now = file.facts(owner, node)
        if _same(facts, now, loaded) and not renamed:
            continue
        differ = [k for k in dict.fromkeys((*facts["shown"], *now["shown"]))
                  if any(facts[part].get(k) != now[part].get(k) for part in ("uses", "fixed", "values"))]
        if facts["skips"] != now["skips"] and "class" not in differ:
            differ.append("class")
        text = lambda source, node, shown: "\n\n".join([source.segment(node), *(shown[k] for k in differ if shown.get(k))])
        changed.append({"test": test.name, "before": text(old, test, facts["shown"]), "after": renamed + text(file, node, now["shown"])})
    return changed


def as_worked_out(before: str, after: str, right) -> bool:
    """Only one expected number of a test was changed, and to the value `right` that the Tester worked out, while the old one differs from it:
    such a correction was refused up to four times by a Tester that gave the same value itself (live, 2026-12-28)."""
    numbers = re.findall(r"(?<![\w.])[-+]?\d+(?:\.\d+)?(?:e[-+]?\d+)?(?![\w.]*\w)", str(right), re.I)
    try:
        old, new = (ast.parse("class T:\n" + textwrap.indent(textwrap.dedent(text), "    ")) for text in (before, after))
    except (SyntaxError, ValueError):
        return False
    pairs, found = list(zip(ast.walk(old), ast.walk(new))), []
    for one, other in pairs:
        if isinstance(one, ast.Call) and isinstance(other, ast.Call) and _name(one.func) in ("assertAlmostEqual", "assertEqual") and len(one.args) >= 2:
            for a, b in zip(one.args[:2], other.args[:2]):
                was, now = _value(a, {}), _value(b, {})
                if was is not None and now is not None and was != now:
                    given = {k.arg: _value(k.value, {}) for k in one.keywords} | ({"places": _value(one.args[2], {})} if len(one.args) > 2 else {})
                    room = 0.0 if _name(one.func) == "assertEqual" else given["delta"] if "delta" in given else 0.5 * 10 ** -given["places"] if given.get("places") is not None else 5e-8
                    found.append((was, now, room))
                    other.args[other.args.index(b)] = a  # the rest has to be the same
    if len(found) != 1 or len(set(numbers)) != 1 or ast.dump(old) != ast.dump(new) or found[0][2] is None:
        return False
    (was, now, room), said = found[0], numbers[0]
    # The same number, one of them perhaps rounded ("0.4055"). Being within the test's tolerance is not enough: a value half way to what a wrong module gives is too.
    near = max(1e-9 * abs(float(said)), _rounded(said), _rounded(repr(now)))
    return abs(now - float(said)) <= near and abs(was - float(said)) > max(near, room)


def _rounded(number: str) -> float:
    """Half of the last digit of a number written with two digits or more: what rounding can have taken from it."""
    decimals, digits = len(number.partition(".")[2]), len(re.sub(r"^[-+0.]+|\.", "", number))
    return 0.5 * 10 ** -decimals if "e" not in number.lower() and digits > 1 and decimals + digits > 2 else 0.0


def _name_of_test(node) -> bool:
    """A test, or a class of tests: judged by itself."""
    return isinstance(node, Functions) and node.name.startswith("test") or (
        isinstance(node, ast.ClassDef) and any(isinstance(n, Functions) and n.name.startswith("test") for n in node.body))


def same(before: str, after: str) -> bool:
    """Only comments or formatting differ."""
    old, new = parse(before), parse(after)
    return ast.dump(old.tree) == ast.dump(new.tree) if old and new else before.strip() == after.strip()


def put_back(before: str, after: str, names: set[str], whole: bool = True) -> str | None:
    """`after` with the named tests as they were in `before`, so one refused edit does not cost the right corrections next to
    it. None when that is not possible, or when a refused test still checks something else (its limit sits in a helper the
    edit changed): then the whole file goes back. With `whole` off that last case is left to the caller to rule on.

    Live, 2026-12-27: a file with two wrong expectations lost the approved correction of one with the refused edit of the
    other, round after round, until the build gave up."""
    try:
        old, new = ast.parse(before), ast.parse(after)
    except SyntaxError:
        return None

    def functions(tree) -> dict[str, list]:
        found: dict[str, list] = {}
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                found.setdefault(node.name, []).append(node)
        return found

    def span(node) -> tuple[int, int]:
        return min([node.lineno, *(d.lineno for d in node.decorator_list)]) - 1, node.end_lineno

    was, now = functions(old), functions(new)
    if any(len(was.get(name, [])) != 1 or len(now.get(name, [])) != 1 or was[name][0].col_offset != now[name][0].col_offset for name in names):
        return None
    source, lines = before.splitlines(), after.splitlines()
    for name in sorted(names, key=lambda n: -now[n][0].lineno):
        (start, end), (first, last) = span(was[name][0]), span(now[name][0])
        lines[first:last] = source[start:end]
    merged = "\n".join(lines) + "\n"
    return None if parse(merged) is None or (whole and changed_tests(before, merged, names)) else merged


def support_changed(before: str, after: str) -> bool:
    """What other test files import from this one (a tolerance in tests/helpers.py, or beside its own tests) says something
    else than before. Something new in it changes nothing for them: a file that only gained `import math` was refused with
    two approved corrections in it (live, 2026-12-28)."""
    def says(source: str) -> dict[str, str] | None:
        file = parse(source)
        if file is None:
            return None
        dump = lambda node: ast.dump(_Plain(file.constants, file.finders).visit(copy.deepcopy(node)))
        found = {name: dump(node) for name, node in {**file.functions, **file.classes, **file.assigned}.items() if not _name_of_test(node)}
        return {**found, **file.imports, "<other>": "".join(map(dump, file.others))}

    old, new = says(before), says(after)
    if old is None or new is None:
        return True
    unused = parse(before).imports.keys() - new.keys()  # an import taken out: who needed it fails to load, in plain sight
    return any(new.get(name) != text for name, text in old.items() if name not in unused)
