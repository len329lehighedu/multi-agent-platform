"""Names that are not there, found by reading a module's files before anything runs.

A file that imports a name another file does not define, `Panel` or `plot_width` of an old Bokeh, `import pytest`: each of these
stopped the tests or the app at its first line and cost a repair with tools, although the answer that had it could simply be asked
again for that file (21 of 85 failed first checks, records of December 2026).

The module's own names are read from the syntax trees. What a library has is asked of the interpreter that runs the module, in one
short process. Whatever cannot be decided by reading (a name bound twice, an import inside try) is left to the tests.
"""
from __future__ import annotations

import ast
import difflib
import json
import os
import re
import subprocess
import time
from functools import lru_cache
from pathlib import Path

from . import design_kit
from .artifacts import PLATFORM_FILES, _names
from .environment import UTF8_TEXT, module_env

SKIP = {"__pycache__", ".git", ".venv", "venv", "env", "node_modules", "docs"}
ASK_SECONDS = 40  # the packages asked about are imported once; the module's tests import them too
GUARDS = {"ImportError", "ModuleNotFoundError", "AttributeError"}
OTHER_WAY = re.compile(r"(?i)(?<![a-z])(platform|version|hasattr|getattr|find_spec|os\.name|TYPE_CHECKING)")  # not `conversion`

# Run by the module's interpreter: which of the questions name something that is not there, and what is there instead.
PROBE = r"""
import difflib, importlib, importlib.util, inspect, json, sys, warnings
sys.path = [p for p in sys.path if p]
warnings.filterwarnings("ignore")
RENAMED = {"Panel": "TabPanel", "plot_width": "width", "plot_height": "height", "clicks": "on_click"}

def there(module):
    try:
        return importlib.util.find_spec(module) is not None
    except ModuleNotFoundError as error:
        return not (error.name and (module + ".").startswith(error.name + "."))
    except Exception:
        return True

def close(name, names):
    names = sorted(n for n in names if not n.startswith("_"))
    if RENAMED.get(name) in names:
        return RENAMED[name]
    return ", ".join(difflib.get_close_matches(name, names, 2, 0.75))

def has(module, name):
    if hasattr(module, name):
        return True
    return hasattr(module, "__path__") and there(module.__name__ + "." + name)

def model(module, name):
    from bokeh.core.has_props import HasProps
    found = getattr(importlib.import_module(module), name)
    return found if inspect.isclass(found) and issubclass(found, HasProps) else None

def properties(cls):
    from bokeh.plotting import figure
    from bokeh.plotting._figure import FigureOptions
    return set(cls.properties()) | (set(FigureOptions.properties()) if issubclass(cls, figure) else set())

def takes(module, name):
    found, cls = getattr(importlib.import_module(module), name), model(module, name)
    given = inspect.signature(found.__init__ if cls else found).parameters
    if cls is None and (inspect.isclass(found) or any(p.kind == p.VAR_KEYWORD for p in given.values())):
        return None
    return (properties(cls) if cls else set()) | set(given) | {"id"}

def drawn_with(method):
    # `p.vbar(...)`: the glyph's own properties, the renderer's, the legend's, and colours for a state (hover_color)
    from bokeh.models import GlyphRenderer, glyphs
    from bokeh.plotting import figure
    plain = method.replace("_", "").lower()
    kinds = [c for n, c in vars(glyphs).items() if inspect.isclass(c) and issubclass(c, glyphs.Glyph) and n.lower() == plain]
    if not kinds:
        return None
    own = set().union(*(c.properties() for c in kinds + {"circle": [glyphs.Scatter], "scatter": [glyphs.Circle]}.get(method, [])))
    looks = {n for n in own if n.split("_")[0] in ("line", "fill", "hatch", "text", "global")}
    looks |= {n.split("_", 1)[1] for n in looks if "_" in n}
    return (own | looks | {state + n for state in ("hover_", "muted_", "selection_", "nonselection_") for n in looks} | set(GlyphRenderer.properties())
            | {"source", "legend", "legend_label", "legend_field", "legend_group"} | set(inspect.signature(getattr(figure, method)).parameters))

def wrong(kind, *given):
    # None: nothing to say. Otherwise what is there instead, possibly "".
    if kind == "module":
        return None if there(given[0]) else ""
    if kind == "name":
        path, names = given
        found = importlib.import_module(path)
        for name in names:
            if not inspect.ismodule(found):
                return None
            if not has(found, name):
                return close(name, dir(found))
            if not hasattr(found, name):
                return None
            found = getattr(found, name)
        return None
    if kind == "keyword":
        module, name, word = given
        names = takes(module, name)
        if name == "Panel" and word in ("child", "title"):  # the name came back in Bokeh 3.8, for something else
            return None if word in names else "TabPanel(child=..., title=...) for a tab"
    elif kind == "drawn":
        method, word = given
        names = drawn_with(method)
    elif kind == "member":
        module, name, word = given
        cls = model(module, name)
        names = properties(cls) | set(dir(cls)) if cls else None
    elif kind == "shown":  # select() of a layout or a document; that of a plot takes a class and gives a list
        module, name = given
        from bokeh.models import LayoutDOM
        cls = model(module, name)
        return "" if cls is not None and issubclass(cls, LayoutDOM) else None
    return None if names is None or word in names else close(word, names)

answers = []
for number, question in enumerate(json.load(sys.stdin)):
    try:
        said = wrong(*question)
    except Exception:
        continue
    if said is not None:
        answers.append([number, said])
print("\n" + json.dumps(answers))
"""


@lru_cache(maxsize=64)
def _ask(python: str, questions: tuple, _when: int) -> dict:
    """{question: what is there instead} for what the interpreter `python` does not have; empty when it cannot be asked."""
    if not questions:
        return {}
    try:
        done = subprocess.run([python, "-c", PROBE], input=json.dumps(questions), capture_output=True, timeout=ASK_SECONDS, env=module_env(PYTHONPATH=""), **UTF8_TEXT)
        return {questions[number]: said for number, said in json.loads(done.stdout.strip().rsplit("\n", 1)[-1])}
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


def files_of(module: Path) -> list[Path]:
    """The module's own files; its virtual environment, with tens of thousands of others, is not even listed."""
    found = []
    for folder, inside, names in os.walk(module):
        inside[:] = [name for name in inside if name not in SKIP]
        found += [Path(folder, name) for name in names]
    return sorted(path for path in found if path.is_file())


def sources(module: Path, file_set: dict | None = None) -> dict[str, str]:
    """The module's Python files as they will be once `file_set` is written."""
    module, found = Path(module), {}
    for path in files_of(module):
        if path.suffix == ".py":
            found[path.relative_to(module).as_posix()] = path.read_text(encoding="utf-8", errors="replace")
    if file_set is not None:
        # The platform adds these when they are used, and brings an earlier plot style up to date (see build._apply).
        kit = {path: text for path, text in design_kit.KIT_FILES.items() if path.endswith(".py")}
        found = {**kit, **found, **({"module_theme.py": kit["module_theme.py"]} if design_kit.newer_theme(module) else {})}
        found.update({f["path"]: f["content"] for f in file_set.get("files", []) if f["path"].endswith(".py")})
        for path in file_set.get("delete") or []:
            found.pop(path, None)
    return found


class _File(ast.NodeVisitor):
    """One file: what its names stand for, and every use of a name that has to exist somewhere else."""

    def __init__(self, tree: ast.AST):
        self.binds: dict[str, list] = {}  # name -> what it is bound to, once per place: ("module", dotted), ("from", dotted, name), ("near", level, dotted, name), _result of a call, or None
        self.top: set[str] = set()  # the names another file can import: not those inside a function or a class
        self.inner: set[str] = set()  # those inside
        self.scope: list[str] = []
        self.star = False  # it has names that cannot be read
        self.imports: list[tuple] = []  # (dotted, name or None, level, line)
        self.chains: list[tuple] = []  # (["bm", "Panel"], line, whether it is read)
        self.calls: list[ast.Call] = []
        self.listed: list[tuple] = []  # (what is used as a list, line)
        self.guarded = False
        self.visit(tree)

    def _bind(self, name: str | None, what=None) -> None:
        if name:  # an `except` without `as` has none
            if self.scope[-1:] != ["class"]:  # a method `fit` is not what `fit` means elsewhere in the file
                self.binds.setdefault(name, []).append(what)
            (self.inner if self.scope else self.top).add(name)

    def only(self, name: str):
        """What a name stands for, when all of the file agrees on it."""
        found = self.binds.get(name) or [None]
        return found[0] if all(what == found[0] for what in found) else None

    def _under(self, guarded: bool, nodes) -> None:
        before, self.guarded = self.guarded, self.guarded or guarded
        for node in nodes:
            self.visit(node)
        self.guarded = before

    def visit_Try(self, node):
        caught = " ".join(ast.unparse(h.type) if h.type else "ImportError" for h in node.handlers)
        for part in node.body:
            wide = isinstance(part, (ast.Import, ast.ImportFrom)) and "Exception" in caught
            self._under(wide or any(name in caught for name in GUARDS), [part])
        self._under(any(name in caught for name in GUARDS), node.handlers)
        self._under(False, node.orelse + node.finalbody)

    def _choice(self, node):  # one way for this version or computer, another for that
        self._under(bool(OTHER_WAY.search(ast.unparse(node.test))), ast.iter_child_nodes(node))

    visit_If = visit_IfExp = _choice

    def visit_Import(self, node):
        for alias in node.names:
            self._bind(alias.asname or alias.name.split(".")[0], ("module", alias.name if alias.asname else alias.name.split(".")[0]))
            if not self.guarded:
                self.imports.append((alias.name, None, 0, node.lineno))

    def visit_ImportFrom(self, node):
        for alias in node.names:
            self.star = self.star or alias.name == "*"
            self._bind(alias.asname or alias.name, None if self.guarded else ("near", node.level, node.module or "", alias.name) if node.level else ("from", node.module, alias.name))
            if not self.guarded:
                self.imports.append((node.module or "", alias.name, node.level, node.lineno))

    def _named(self, node):
        self._bind(node.name)
        self.generic_visit(node)

    visit_ExceptHandler = visit_MatchAs = visit_MatchStar = _named

    def _within(self, node):
        self._bind(getattr(node, "name", None))
        self.scope.append("class" if isinstance(node, ast.ClassDef) else "function")
        self.generic_visit(node)
        self.scope.pop()

    visit_FunctionDef = visit_AsyncFunctionDef = visit_ClassDef = visit_Lambda = _within

    def visit_Global(self, node):
        self.top |= set(node.names)

    def visit_arg(self, node):
        self._bind(node.arg)
        self.generic_visit(node)

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, ast.Name) and isinstance(node.value, ast.Call):
                self._bind(target.id, _result(node.value))
            else:
                self.visit(target)
        self.visit(node.value)

    def visit_Name(self, node):
        if not isinstance(node.ctx, ast.Load):
            self._bind(node.id)

    def visit_Attribute(self, node):
        chain = _chain(node)
        if chain and not self.guarded:
            self.chains.append((chain, node.lineno, isinstance(node.ctx, ast.Load)))
        if chain is None:
            self.visit(node.value)

    def visit_Subscript(self, node):
        if isinstance(node.ctx, ast.Load):
            self.listed.append((node.value, node.lineno))
        self.generic_visit(node)

    def visit_Call(self, node):
        if not self.guarded:
            self.calls.append(node)
        made = node.func.id if isinstance(node.func, ast.Name) else ""  # names may be made while running
        self.star = self.star or made in ("globals", "exec") or not self.scope and made in ("vars", "locals") and not node.args or made == "setattr" and "sys.modules" in ast.unparse(node)
        if isinstance(node.func, ast.Name) and node.func.id == "len" and node.args:
            self.listed.append((node.args[0], node.lineno))
        self.generic_visit(node)


def _chain(node) -> list[str] | None:
    """`bm.Panel` -> ["bm", "Panel"]"""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return [node.id, *reversed(parts)] if isinstance(node, ast.Name) else None


def _result(call: ast.Call) -> tuple:
    """What a call gives: ("select", "Slider") for `x.select({"type": Slider})`, otherwise ("made", the name that is called)."""
    called = tuple(_chain(call.func) or ())
    if called and called[-1] == "select" and len(call.args) == 1:
        given = call.args[0]
        pairs = zip(given.keys, given.values) if isinstance(given, ast.Dict) else [(ast.Constant(k.arg), k.value) for k in given.keywords] if isinstance(given, ast.Call) and _chain(given.func) == ["dict"] else ()
        for key, value in pairs:
            if isinstance(key, ast.Constant) and key.value == "type" and _chain(value):
                return "select", ast.unparse(value)
    return "made", called


class _Module:
    """The module's files, and which of them an import means."""

    def __init__(self, texts: dict[str, str]):
        self.files: dict[str, _File] = {}
        for path, text in texts.items():
            try:
                self.files[path] = _File(ast.parse(text.removeprefix("\ufeff")))
            except (SyntaxError, ValueError, RecursionError):
                self.files[path] = None  # said elsewhere; nothing can be said about its names
        self.folders = {parent.as_posix() for path in texts for parent in Path(path).parents} - {"."}
        self.tops = {Path(p).stem for p in texts} | {Path(f).name for f in self.folders} | {"engine", "tabs"}

    def place(self, dotted: str, start: str) -> str | None:
        """The file or folder `a.b` means, seen from the folder `start`."""
        path = "/".join(filter(None, [start, *dotted.split(".")]))
        return f"{path}.py" if f"{path}.py" in self.files else path if path in self.folders else None

    def names(self, place: str) -> set[str] | None:
        """What a file or package defines; None when that cannot be told."""
        file = f"{place}/__init__.py" if place in self.folders else place
        if file not in self.files:
            return set()
        found = self.files[file]
        return None if found is None or found.star or "__getattr__" in found.top else found.top


def _padded_means(tree: ast.AST) -> list[int]:
    """Lines where a running average is taken with zeros beside the data: `np.convolve(x, np.ones(20) / 20, mode="same")` starts and ends far too
    low (live, 2026-12-29: 8 steps on average where every episode had 14)."""
    flat = lambda node: isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Div, ast.Mult)) and any(
        isinstance(side, ast.Call) and ast.unparse(side.func).split(".")[-1] == "ones" for side in (node.left, node.right))
    windows = {t.id for n in ast.walk(tree) if isinstance(n, ast.Assign) and flat(n.value) for t in n.targets if isinstance(t, ast.Name)}
    return [n.lineno for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func).split(".")[-1] == "convolve" and len(n.args) > 1
            and (flat(n.args[1]) or isinstance(n.args[1], ast.Name) and n.args[1].id in windows)
            and any(isinstance(v, ast.Constant) and v.value == "same" for v in [*n.args[2:], *(k.value for k in n.keywords)])]


def find(texts: dict[str, str], python: str) -> list[dict]:
    """[{"kind", "name", "path", "line", "text"}]: every use of something that is not there, in files as `sources` gives them."""
    module, found, asked = _Module(texts), [], []
    given = {chain[-1] for f in module.files.values() if f for chain, _, read in f.chains if not read and (f.only(chain[0]) or ("",))[0] in ("module", "from", "near")}  # model.LIMIT = 3

    def say(name, path, line, text):
        found.append({"kind": "missing", "name": name, "path": path, "line": line, "text": f"{path}:{line} {text}"})

    def ask(question, name, path, line, text):
        asked.append((question, name, path, line, text))

    def own(path: str, dotted: str, names: list[str], level: int, line: int) -> bool:
        """Does `dotted` mean a file of the module? If so, say what is missing there."""
        folders, top = Path(path).parts[:-1], dotted.split(".")[0]
        if not level and top not in module.tops:
            return False
        # The module's folder, and those around the file: a test also finds what lies beside it, and an app may lie in a folder of its own.
        # Not the file's own folder when that is the package asked for: `engine` in engine/engine.py is the folder, not the file.
        starts = ["/".join(folders[:len(folders) - level + 1])] if level else ["/".join(folders[:n]) for n in range(len(folders) + (folders[-1:] != (top,)))]
        if not dotted and not starts[0] or not (level or top in ("engine", "tabs") or module.place(top, "") or path.startswith("tests/") and module.place(top, "tests")):
            return True  # beside the start file, or a name that lies elsewhere in the module: how it is found cannot be told
        places = [p for p in dict.fromkeys((module.place(dotted, start) if dotted else start) for start in starts) if p]
        if not places:
            say(dotted, path, line, f'imports from "{dotted}", but the module has no such file: write it, or import from the file that has what you need')
            return True
        gaps = [gap(place, names) for place in places]
        if all(gaps):
            place, name, there = gaps[0]
            say(f"{dotted}.{name}", path, line, f'uses "{name}" from {place}, which does not define it{inner(place, name)}' + (f" (it has {', '.join(there)})" if there else "")
                + (": the platform writes that file, so use a name it has, or define your own in another file" if place in PLATFORM_FILES else ": define it there, or use the name that is there"))
        return True

    def inner(place: str, name: str) -> str:
        file = module.files.get(place)
        return " at its top level, only inside a function or class" if file and name in file.inner else ""

    def gap(place: str, names: list[str]) -> tuple[str, str, list[str]] | None:
        """The first of `names`, each in the one before it, that this file or package does not have."""
        for name in names:
            has = module.names(place)
            if place in module.folders and module.place(name, place):
                place = module.place(name, place)
            elif has is None or name in has or name in given or name.startswith("__"):
                return None
            else:
                return place, name, difflib.get_close_matches(name, [n for n in _names(texts.get(place, "")) if not n.startswith("_")], 12, 0.0)
        return None

    for path, file in module.files.items():
        if file is None or path in PLATFORM_FILES:
            continue
        for line in _padded_means(ast.parse(texts[path].removeprefix("\ufeff"))) if not path.startswith("tests/") else []:
            say("convolve", path, line, "takes a running average with mode=\"same\", which counts zeros before the first and after the last value: "
                "divide by how many values each window really holds (`np.convolve(x, np.ones(k), \"same\") / np.convolve(np.ones(len(x)), np.ones(k), \"same\")`)")
        for dotted, name, level, line in file.imports:
            if own(path, dotted, [name] if name and name != "*" else [], level, line):
                continue
            top = dotted.split(".")[0]
            ask(("module", dotted), dotted, path, line, f'imports "{dotted}", which is not installed where this module runs: use an installed package'
                + (" (tests are written with unittest)" if top == "pytest" else ""))
            if name and name != "*":
                ask(("name", dotted, (name,)), f"{dotted}.{name}", path, line, f'imports "{name}" from {dotted}, which has no such name')

        def library(chain: list[str]) -> tuple[str, str] | None:
            """("bokeh.models", "Slider") for the name or dotted name of something a library has."""
            what = file.only(chain[0])
            if what and what[0] == "from" and len(chain) == 1:
                return what[1:] if what[1].split(".")[0] not in module.tops else None
            if what and what[0] == "module" and len(chain) > 1 and what[1].split(".")[0] not in module.tops:
                return ".".join([what[1], *chain[1:-1]]), chain[-1]
            return None

        def widget(name: str) -> tuple[str, str] | None:
            """The Bokeh class a variable holds an object of."""
            what = file.only(name)
            made = library(list(what[1])) if what and what[0] == "made" and what[1] else None
            return made if made and made[0].split(".")[0] == "bokeh" else None

        for chain, line, read in file.chains:
            what = file.only(chain[0])
            if what and what[0] in ("module", "from"):  # `import engine.x as m`, `from engine import x`: m.fit, x.fit
                names = [*what[2:], *chain[1:]]
                if read and not own(path, what[1], names, 0, line):
                    ask(("name", what[1], tuple(names)), ".".join([what[1], *names]), path, line, f'uses "{".".join(chain)}", which {what[1].split(".")[0]} does not have')
            elif what and what[0] == "near" and read:  # `from . import x`: x.fit
                own(path, what[2], [what[3], *chain[1:]], what[1], line)
            elif (made := widget(chain[0])) and not chain[1].startswith("_"):
                ask(("member", *made, chain[1]), f"{made[1]}.{chain[1]}", path, line, f'uses "{chain[0]}.{chain[1]}", but a {made[1]} has no "{chain[1]}"')
        for call in file.calls:
            chain, words = _chain(call.func), [k.arg for k in call.keywords if k.arg]
            made = library(chain) if chain else None
            if made and made[0].split(".")[0] == "bokeh":
                for word in words:
                    ask(("keyword", *made, word), f"{made[1]}({word}=)", path, call.lineno, f'gives {made[1]}() the keyword "{word}", which it does not have')
            if not chain or len(chain) < 2:
                continue
            holds = widget(chain[0]) if len(chain) == 2 else None
            if holds and holds[1] == "figure":
                for word in words:
                    ask(("drawn", chain[1], word), f"{chain[1]}({word}=)", path, call.lineno, f'gives {chain[1]}() the keyword "{word}", which it does not have')
            elif chain[-1] in ("select", "select_one") and (given := call.args or [k.value for k in call.keywords if k.arg == "type"]) and (kind := _chain(given[0])) and (cls := library(kind)):
                ask(("shown", *cls), f"select({kind[-1]})", path, call.lineno, f'gives {chain[-1]}() a class, but it takes a dictionary: {chain[-1]}({{"type": {".".join(kind)}}})')
        for node, line in file.listed:
            what = _result(node) if isinstance(node, ast.Call) else file.only(node.id) if isinstance(node, ast.Name) else None
            chosen = what[1] if what and what[0] == "select" else ""
            if chosen and (cls := library(chosen.split("."))):
                ask(("shown", *cls), f"list of select({chosen})", path, line, "uses what select() gives as a list, but it is a generator: write list(...) around it, or use select_one")
    answers = _ask(python, tuple(dict.fromkeys(question for question, *_ in asked)), int(time.time() // 300))  # not kept for long: a package may be installed
    absent = {question[1] for question in answers if question[0] == "module"}
    for question, name, path, line, text in asked:
        if question in answers and not (question[0] == "name" and question[1] in absent):
            say(name, path, line, text + (f" (there is {answers[question]})" if answers[question] else ""))
    kept, seen = [], set()
    for end in sorted(found, key=lambda e: (e["path"], e["line"])):
        if (end["path"], end["name"].rsplit(".", 1)[-1]) not in seen:  # an import and each use of it: once
            seen.add((end["path"], end["name"].rsplit(".", 1)[-1]))
            kept.append(end)
    return kept


def added(before: list[dict], now: list[dict]) -> list[dict]:
    """Those that were not there before this work: what the developer's own module already had is not this work's."""
    old = {(e["kind"], e["name"]) for e in before}
    return [e for e in now if (e["kind"], e["name"]) not in old]


def slips(file_set: dict, module: Path, python: str) -> list[dict]:
    """What the files of `file_set` name that is not there, or no longer there for the files beside them."""
    changed = [f["path"] for f in file_set.get("files", [])] + list(file_set.get("delete") or [])
    now = find(sources(module, file_set), python) if any(path.endswith(".py") for path in changed) else []
    return added(find(sources(module), python), now) if now else []
