"""What a module's plots draw and what its controls start at, read from the source without running it.

A fix for the look of a page must not change what a plot computes. Live (2026-12-27): with every test passing, a visual fix
replaced the reference line a criterion defined (through the quartiles) by another formula; the tests checked the engine's
line, not the drawn one, and still passed. The same change started an existing slider and table at new values, and the
summary did not say so."""

from __future__ import annotations

import ast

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


def recomputed(before: str, after: str) -> list[dict]:
    """The plotted columns both versions have and compute differently: [{"plotted", "before", "after"}]. New columns are no change
    of what was drawn; a column that is gone is, unless its source is gone too (a plot removed is seen in the browser)."""
    old, new = plotted(before), plotted(after)
    if old is None or new is None:
        return []
    owners = {key.rsplit(".", 1)[0] for key in new}
    return [{"plotted": key, "before": way, "after": new.get(key, "(not drawn any more)")} for key, way in old.items()
            if new.get(key) != way and (key in new or key.rsplit(".", 1)[0] in owners)]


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
