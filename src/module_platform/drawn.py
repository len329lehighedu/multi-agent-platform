"""What a module's plots draw and what its controls start at, read from the source without running it.

A fix for the look of a page must not change what a plot computes. Live (2026-12-27): with every test passing, a visual fix
replaced the reference line a criterion defined (through the quartiles) by another formula; the tests checked the engine's
line, not the drawn one, and still passed. The same change started an existing slider and table at new values, and the
summary did not say so."""

from __future__ import annotations

import ast
import re
from pathlib import Path

CONTROLS = {"Slider", "RangeSlider", "Select", "MultiSelect", "MultiChoice", "AutocompleteInput", "Button", "Toggle", "Checkbox", "Switch", "Spinner",
            "NumericInput", "TextInput", "TextAreaInput", "FileInput", "DatePicker", "Dropdown", "ColorPicker", "TabPanel"}
STARTS = ("value", "active", "date")  # what a Bokeh control starts at
DEPTH = 4  # local names followed back from a plotted column


def _parse(source: str) -> ast.Module | None:
    try:
        return ast.parse(source or "")
    except (SyntaxError, ValueError):
        return None


def _literal(node, constants: dict):
    """The value of a literal or of a module constant (or `list(CONSTANT)`), or None when it is computed."""
    if isinstance(node, ast.Name):
        return constants.get(node.id)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in ("list", "tuple") and len(node.args) == 1:
        return _literal(node.args[0], constants)
    if isinstance(node, ast.Dict) and all(isinstance(k, ast.Constant) for k in node.keys):
        values = {k.value: _literal(v, constants) for k, v in zip(node.keys, node.values)}
        return None if any(v is None for v in values.values()) else values
    try:
        value = ast.literal_eval(node)
    except (ValueError, TypeError, SyntaxError, MemoryError, RecursionError):
        return None
    return list(value) if isinstance(value, tuple) else value


def _constants(tree: ast.Module) -> dict:
    found: dict = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = _literal(node.value, found)
            if value is not None:
                found[node.targets[0].id] = value
    return found


def _own_nodes(function):
    """The nodes of a function (or module), without those of the functions defined inside it."""
    todo = list(function.body)
    while todo:
        node = todo.pop(0)
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            todo += list(ast.iter_child_nodes(node))


def _called(node) -> str:
    return node.func.id if isinstance(node.func, ast.Name) else node.func.attr if isinstance(node.func, ast.Attribute) else ""


def _columns(node):
    """(column, expression) of a data dict; one unnamed column when it is built some other way."""
    if isinstance(node, ast.Dict) and all(isinstance(k, ast.Constant) for k in node.keys):
        return [(str(k.value), v) for k, v in zip(node.keys, node.values)]
    if isinstance(node, ast.Call) and _called(node) == "dict" and not node.args:
        return [(k.arg or "**", k.value) for k in node.keywords]
    return [("", node)]


def plotted(source: str) -> dict[str, str] | None:
    """{"qq_line.y": "how it is computed"}: what each callback writes into each data source, with the local names it uses
    followed back to where the function computes them. None when the source does not parse."""
    tree = _parse(source)
    if tree is None:
        return None
    found: dict[str, list[str]] = {}
    for function in [tree] + [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]:
        local: dict[str, list[ast.expr]] = {}
        writes = []
        for node in _own_nodes(function):
            if not isinstance(node, ast.Assign):
                continue
            for target in node.targets:
                if isinstance(target, ast.Attribute) and target.attr == "data":
                    writes.append((ast.unparse(target.value), node.value))
                elif isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) and len(target.elts) == len(node.value.elts):
                    for name, value in zip(target.elts, node.value.elts):
                        if isinstance(name, ast.Name):
                            local.setdefault(name.id, []).append(value)
                else:
                    for name in ast.walk(target):
                        if isinstance(name, ast.Name) and function is not tree:
                            local.setdefault(name.id, []).append(node.value)
        for owner, data in writes:
            for column, expression in _columns(data):
                lines, seen, todo = [ast.unparse(expression)], set(), [(expression, 0)]
                while todo:
                    node, depth = todo.pop(0)
                    for name in ast.walk(node):
                        if isinstance(name, ast.Name) and name.id in local and name.id not in seen and depth < DEPTH:
                            seen.add(name.id)
                            for value in local[name.id]:
                                lines.append(f"{name.id} = {ast.unparse(value)}")
                                todo.append((value, depth + 1))
                found.setdefault(f"{owner}.{column}".rstrip("."), []).append("; ".join([lines[0], *sorted(set(lines[1:]))]))
    return {key: " | ".join(sorted(set(ways))) for key, ways in found.items()}


LOOK = re.compile(r"(?:\w+_)?(?:colou?r|palette|alpha|dash|radius|location|orientation|title|label|text|visible)|(?:min_|max_|line_)?(?:width|height)|size|margin|padding|spacing"
                  r"|\w*font\w*|styles?|stylesheets|css_classes|sizing_mode|button_type|description|placeholder|toolbar\w*")


class _Plain(ast.NodeTransformer):
    """Leaves out how a page looks. In `engine/` only words are left out: a `size` given to a function there is a part of the calculation."""

    def __init__(self, page: bool):
        self.page = page

    def looks(self, name: str | None, value) -> bool:
        """What is computed and then shown (`text=f"R2 {score}"`) is more than look."""
        return self.page and bool(LOOK.fullmatch(name or "")) and not any(isinstance(n, ast.Call) or isinstance(n, ast.Name) and not n.id.isupper() for n in ast.walk(value))

    def visit_Constant(self, node):
        return ast.Constant("") if isinstance(node.value, str) and (" " in node.value or node.value.startswith("#")) else node  # "ridge" may be a method, "x" a column

    def visit_Call(self, node):
        node.keywords = [k for k in node.keywords if not self.looks(k.arg, k.value)]
        return self.generic_visit(node)

    def visit_Assign(self, node):
        return None if all(isinstance(t, ast.Attribute) and self.looks(t.attr, node.value) for t in node.targets) else self.generic_visit(node)

    def visit_Expr(self, node):
        return None if isinstance(node.value, ast.Constant) else self.generic_visit(node)


def only_look(before: str, after: str, page: bool = True) -> bool:
    """Two versions of a file differ in nothing but words, colours and sizes, which no test has to follow. `page`: it draws one (a tab)."""
    trees = [_parse(before), _parse(after)]
    return None not in trees and len({ast.dump(_Plain(page).visit(tree)) for tree in trees}) == 1


def recomputed(before: str, after: str) -> list[dict]:
    """The plotted columns both versions have and compute differently: [{"plotted", "before", "after"}]. New columns are no change
    of what was drawn; a column that is gone is, unless its source is gone too (a plot removed is seen in the browser)."""
    old, new = plotted(before), plotted(after)
    if old is None or new is None:
        return []
    owners = {key.rsplit(".", 1)[0] for key in new}
    return [{"plotted": key, "before": way, "after": new.get(key, "(not drawn any more)")} for key, way in old.items()
            if new.get(key) != way and (key in new or key.rsplit(".", 1)[0] in owners)]


def _pairs(old: list, new: list, name, same=lambda part, other: False) -> list[tuple]:
    """(old, new) of the parts that are the same one: those with the `same` content, then by name, and the rest by their place when as many are left."""
    left, found = list(new), []
    rest, open_ = [], []
    for part in old:
        match = next((other for other in left if same(part, other)), None)
        if match is None:
            open_.append(part)
        else:
            left.remove(match)
            found.append((part, match))
    for part in open_:
        match = next((other for other in left if name(part) and name(other) == name(part)), None)
        if match is None:
            rest.append(part)
        else:
            left.remove(match)
            found.append((part, match))
    return found + (list(zip(rest, left)) if len(rest) == len(left) else [])


def _drawn_alike(one, other) -> bool:
    """A series that is still there under another name, or behind a new one: a guide line drawn before it was taken for it."""
    (_, (_, old)), (_, (_, new)) = one, other
    return any(old.values()) and old.keys() == new.keys() and all(_same(old[column], new[column]) for column in old)


def _same(one: list[float], other: list[float]) -> bool:
    size = max((abs(v) for v in one), default=0.0)
    return len(one) == len(other) and all(abs(a - b) <= 1e-9 * max(abs(a), size * 1e-3) for a, b in zip(one, other))


def moved_numbers(before: list[dict], after: dict) -> list[dict]:
    """The series that were drawn and now have other numbers: [{"plotted", "before", "after"}]. `before`: two readings of the module as it was
    (check_results.drawn_numbers); what differs between them is left out, since it changes by itself. A series with nothing in it
    before, a new one, other colours and another order of the rows are no change."""
    if len(before) != 2 or not all(before) or not after:
        return []
    found = []
    for when, plots in before[0].items():
        for plot, new in _pairs(plots, after.get(when, []), lambda p: p["title"]):
            again = dict(enumerate(before[1].get(when, [])[plots.index(plot)]["series"])) if len(before[1].get(when, [])) == len(plots) else {}
            series = list(enumerate(plot["series"]))
            for (at, (name, columns)), (_, (_, now)) in _pairs(series, list(enumerate(new["series"])), lambda s: s[1][0], _drawn_alike):
                if len(again) != len(series) or not any(columns.values()):
                    continue
                for column, values in columns.items():
                    if column in now and not _same(values, now[column]) and _same(values, again[at][1].get(column, [])):
                        found.append({"plotted": f"{name}.{column} in the plot '{plot['title'] or 'without a title'}' of the tab {when}", "before": _numbers(values), "after": _numbers(now[column])})
    return found


def _numbers(values: list[float]) -> str:
    """For a reader: how many numbers, and a few of them from the smallest to the largest."""
    some = values if len(values) <= 12 else [values[round(at * (len(values) - 1) / 11)] for at in range(12)]
    return f"{len(values)} number(s), from the smallest to the largest: {', '.join(f'{v:.6g}' for v in some)}" if values else "nothing"


def starts(source: str) -> dict[str, object]:
    """{"slider title": what it starts at} for controls with a title, and {"table_src": data} for sources that start with data."""
    tree = _parse(source)
    if tree is None:
        return {}
    constants, found = _constants(tree), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and _called(node.value) == "ColumnDataSource":
            data = next((k.value for k in node.value.keywords if k.arg == "data"), node.value.args[0] if node.value.args else None)
            value = _literal(data, constants) if data is not None else None
            if isinstance(value, dict) and any(isinstance(v, list) and v for v in value.values()):
                found[ast.unparse(node.targets[0])] = value
        if isinstance(node, ast.Call):
            words = {k.arg: k.value for k in node.keywords}
            title = _literal(words["title"], constants) if "title" in words else None
            start = next((_literal(words[k], constants) for k in STARTS if k in words), None)
            if isinstance(title, str) and start is not None:
                found[title] = start
    return found


def _say(value) -> str:
    if isinstance(value, dict):
        rows = max((len(v) for v in value.values() if isinstance(v, list)), default=0)
        return f"{rows} rows"
    return str(value)


def moved_starts(before: str, after: str) -> list[str]:
    """One line for every control or table of the earlier version that now starts at something else."""
    old, new = starts(before), starts(after)
    lines = []
    for name, value in old.items():
        if name in new and new[name] != value:
            was, now = _say(value), _say(new[name])
            lines.append(f"{name}: other example data ({was} before, {now} now)" if isinstance(value, dict) else f"{name}: starts at {now}, was {was}")
    return lines


def _words(title: str) -> set[str]:
    """What a title says, without its unit: "First angle (°)" and "First angle, throw A (°)" name the same slider."""
    return set(re.findall(r"\w+", re.sub(r"\([^)]*\)", " ", title).lower())) or {title}


def controls(module: Path) -> dict[str, tuple[str, str]]:
    """{title: (kind, file)} of the controls and tabs a module's own code creates with a written title."""
    found = {}
    for file in sorted(Path(module).rglob("*.py")):
        inside = file.relative_to(module)
        tree = _parse(file.read_text(encoding="utf-8", errors="replace")) if inside.parts[0] != "tests" and "venv" not in inside.parts[0] else None
        for node in ast.walk(tree) if tree else []:
            if isinstance(node, ast.Call) and _called(node) in CONTROLS:
                title = next((_literal(k.value, _constants(tree)) for k in node.keywords if k.arg in ("title", "label")), None)
                if isinstance(title, str) and title.strip():
                    found[title] = (_called(node), inside.as_posix())
    return found


def gone(before: dict[str, tuple[str, str]], module: Path) -> list[str]:
    """One line for every control of the earlier version that the module no longer has, under its name or a longer one.

    Live (projectile motion, 2026-12-28): the plan of a feature listed only its new controls, the Builder built "exactly"
    that, and a button that had nothing to do with the request was gone without a word."""
    if not before:
        return []
    now = controls(module)
    written = {node.value for file in Path(module).rglob("*.py") if file.relative_to(module).parts[0] != "tests"
               for node in ast.walk(_parse(file.read_text(encoding="utf-8", errors="replace")) or ast.Module([], []))
               if isinstance(node, ast.Constant) and isinstance(node.value, str)}  # a title handed to a helper that makes the slider
    return [f'{kind} "{title}" ({path})' for title, (kind, path) in before.items()
            if title not in written and not any(kind == other_kind and _words(title) <= _words(other) for other, (other_kind, _) in now.items())]
