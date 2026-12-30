"""Runs a module's own tests, its app and its pages, and turns what they print into something an agent can act on.

No model is called here. `run_checks` is the one way in: {"passed", "command", "output", "tests", "duration_ms"}.
The tests run in check_hooks/foundry_run_tests.py, which writes the result of each one to a file; the printed text is for reading.
"""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import layout
from . import reports
from .artifacts import test_functions
from .environment import LIBRARY_PATH, UTF8_TEXT, module_env
from .workbench import copied

CHECK_TIMEOUT = 180
OUTPUT_TAIL = 3500
SLOW_SUITE_MS = 60_000
SEEDS = 5  # other seeds a failing test is tried with


def run_checks(module: Path, only: list[str] | None = None, python: str | None = None) -> dict:
    """The module's tests, then its app and pages. `only`: just these tests ("test_file.Class.test"), nothing after them.
    `python`: the module's interpreter, for a copy that has no environment of its own.

    Each of `tests`: name, where (file.Class), status, and doc, seconds and error (one line) when there are any. What the
    platform itself has to say (out of time, a crash, an app that does not open) is always the first thing in `output`. When there are any,
    `app`: the faults of an app that opens, a line each, `look`: what only somebody who sees the pictures can judge, and `page`: what the page a
    failing test looked at holds (apart from `output`, whose end is what most readers are shown)."""
    python = python or layout.python_for(module)
    shown = "python -m unittest discover -s tests" + ("" if python == sys.executable else f" (with {python})")
    if only:
        shown = f"python -m unittest, first the {len(only)} test(s) that failed"
    started = time.monotonic()
    if not (module / "tests").is_dir():
        return {"passed": False, "command": shown, "output": "tests/ directory is missing", "tests": [], "duration_ms": 0}
    note = ""
    with tempfile.TemporaryDirectory(prefix="foundry-tests-", ignore_cleanup_errors=True) as folder:
        records = Path(folder) / "results.jsonl"
        try:
            done = subprocess.run([python, "-c", RUN_TESTS, str(records), *(only or [])], cwd=module, env=_check_env(module),
                                  capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
            output = reports.plain(done.stdout + done.stderr)
            tests, finished = _recorded(records, "ERROR")
            passed = done.returncode == 0 and finished
            if not finished or _crash(done.returncode):
                note = _stopped_report(done.returncode, tests, output)
        except subprocess.TimeoutExpired as error:
            output, passed, (tests, _) = _partial(error), False, _recorded(records, "timeout")
            note = _timeout_report(error, tests)
    holds = "".join(t.pop("holds", "") for t in tests)
    seen = {"page": holds} if holds else {}
    if note:
        text = "" if note.startswith("tests timed out") else _tail(output)  # that report has what is worth reading of it
    else:
        text, faults = _tail(output), [_uneven(output)] if passed else []
        opened = opens(module, python) if passed and not only else None
        each = _uneven_lines(output) if passed else []
        if opened is not None:
            # Unit tests cannot see Bokeh's own checks (callback signatures, bad properties) or a broken page.
            shown += opened["shown"]
            faults += [opened["output"], opened["faults"]]
            each = [*each, *opened["each"]] if opened["passed"] else []  # an app that does not open has one fault
            seen |= {"look": opened["look"]} if opened["look"] else {}
        if each:
            seen["app"] = list(dict.fromkeys(each))
        if any(faults):
            note, passed = "\n\n".join(filter(None, [*faults, f"(The {len(tests)} test(s) themselves ran without a failure.)"])), False
            text = hook_reports(output)
    output = "\n\n".join(part for part in (reports.plain(note).strip(), text.strip()) if part)
    return {"passed": passed, "command": shown, "output": output, "tests": tests[:TESTS_READ], "duration_ms": int((time.monotonic() - started) * 1000), **seen}


def slow_tests(result: dict, own: set[str]) -> str:
    """For the Builder, when a whole run takes long: which of its `own` tests the time goes to. It is no failure."""
    slow = sorted((t for t in result.get("tests") or [] if t["name"] in own and t.get("seconds", 0) >= 5), key=lambda t: -t["seconds"])[:4]
    if result.get("partial") or result.get("duration_ms", 0) < SLOW_SUITE_MS or not slow:
        return ""
    return (f"The checks take {result['duration_ms'] / 1000:.0f} s, and they run again after every change. Slowest: "
            + ", ".join(f"{t['name']} ({t['where']}) {t['seconds']:.0f} s" for t in slow)
            + ". Make these fast in the same answer (one result computed in setUpClass and shared, nothing computed twice); seeds, sample sizes and what they assert stay as they are.")


def rerun_alone(module: Path, tests: list[dict], python: str | None = None) -> list[str]:
    """The names of these failed `tests` (records of `run_checks`) that pass when they run once more without the others,
    with nothing changed. Such a test depends on random numbers without a fixed seed, or on what another test left behind.
    One that ran out of time is left out: it may only have been the one running at the end."""
    again = {f"{t['where']}.{t['name']}": t["name"] for t in tests
             if t.get("status") in ("FAIL", "ERROR") and t.get("where") and not t["where"].startswith("unittest.")}
    found = run_checks(module, list(again), python)["tests"] if again else []
    return sorted({t["name"] for t in found if t["status"] == "ok" and f"{t['where']}.{t['name']}" in again})


def other_seeds(module: Path, tests: list[dict], python: str | None = None) -> str:
    """How failing `tests` that name a seed do with SEEDS other ones, for the Builder and the Tester: a 95 % interval that has to hold four times
    on one seed fails one correct method in seven. It decides nothing."""
    names = []
    for test in tests:
        file = Path(module) / "tests" / f"{str(test.get('where', '')).split('.')[0]}.py"
        text = test_functions(file.read_text(encoding="utf-8", errors="replace")).get(test["name"], ("",))[0] if file.is_file() else ""
        if test.get("status") == "FAIL" and test.get("seconds", 9) <= 2 and re.search(r"seed|random_state|default_rng|RandomState", text):
            names.append(f"{test['where']}.{test['name']}")
    if not names:
        return ""
    try:
        done = subprocess.run([python or layout.python_for(module), "-c", "import foundry_run_tests; foundry_run_tests.other_seeds()", str(SEEDS), *names[:2]], cwd=module, env=_check_env(module),
                              capture_output=True, timeout=30, **UTF8_TEXT)
    except (OSError, subprocess.SubprocessError):
        return ""
    return "".join(f"{name}: passes with {passed} of {SEEDS} other seeds, " + ("so with this one it may miss by chance although the method is right" if int(passed) > SEEDS / 2 else
                   "so chance alone does not explain it: look for a fault in the method, or for a limit that is too tight") + ". Another seed is no "
                   "repair: a check over several seeds, or a limit that a correct method meets on nearly every seed, is.\n"
                   for name, passed in re.findall(r"^\[platform seeds\] (\w+) (\d+)$", done.stdout, re.M) if int(passed))


# With what tabs have: a test that every tab has a button or a plot is a fair one.
MATES_TAB = '''"""A tab as a teammate adds it."""

from bokeh.layouts import column
from bokeh.models import Button, Div, Slider
from bokeh.plotting import figure

TAB = {"title": "A teammate's tab", "order": 9990}


def zz_mate_tab_layout(engine, storage):
    plot = figure(title="A teammate's plot", height=300, sizing_mode="stretch_width", x_axis_label="x", y_axis_label="y")
    plot.line([0, 1], [0, 1], legend_label="y = x")
    slider, run, status = Slider(title="x", start=0, end=1, step=0.1, value=0.5), Button(label="Run", button_type="primary"), Div(text="Ready.")
    run.on_click(lambda: None)
    return column(slider, run, status, plot, sizing_mode="stretch_width"), {"run": lambda: None, "refresh": lambda: None}
'''
MATES_SECONDS = 10  # the slowest tests are left out beyond this
WHOLE_APP = re.compile(r"\btabs\b(?!\.\w+_tab\b)|\b(Tabs|TabPanel|titles|build_app|build_tabs|find_tabs)\b")


def _whole_app_tests(source: str) -> set[str]:
    """The tests of a file that look at the whole app, themselves or through setUp or a helper of the file."""
    try:
        tree = ast.parse(source.removeprefix("\ufeff"))
    except (SyntaxError, ValueError):
        return set()
    texts = [(node.name, ast.unparse(node)) for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
    helpers, found = [(name, text) for name, text in texts if not name.startswith("test")], set()
    for test, text in texts:
        if not test.startswith("test"):
            continue
        used = {name for name, _ in helpers if name in ("setUp", "setUpClass", "setUpModule")}
        for _ in range(3):  # a helper that calls a helper
            seen = text + "\n" + "\n".join(body for name, body in helpers if name in used)
            used |= {name for name, _ in helpers if re.search(rf"\b{re.escape(name)}\(", seen)}
        found |= {test} if WHOLE_APP.search(seen) else set()
    return found


def another_tab(module: Path, tests: list[dict], paths: set[str], python: str | None = None) -> dict:
    """The `tests` in these files (records of `run_checks`) that pass, and fail once the module has one more tab: such a test speaks about the
    whole module, and stops the next person who adds a tab. {} when there is none, else a result of `run_checks` with those tests
    only. Only a module whose tabs register themselves is tried, on a copy, with the tests that look at the whole app."""
    module, entry = Path(module), layout.find_entry(module)
    if not entry or "build_tabs(" not in (module / entry).read_text(encoding="utf-8", errors="replace"):
        return {}
    speaks = {name for path in paths if path.startswith("tests/") and path.endswith(".py") and (module / path).is_file()
              for name in _whole_app_tests((module / path).read_text(encoding="utf-8", errors="replace"))}
    files = {Path(path).stem for path in paths}
    chosen, room = [], MATES_SECONDS
    for test in sorted((t for t in tests if t["name"] in speaks and t.get("status") == "ok" and t.get("where", "").split(".")[0] in files), key=lambda t: t.get("seconds") or 0):
        room -= test.get("seconds") or 0
        chosen += [test] if room >= 0 else []
    if not chosen:
        return {}
    with tempfile.TemporaryDirectory(prefix="foundry-tab-", ignore_cleanup_errors=True) as folder:
        copy = copied(module, Path(folder) / module.name)
        (copy / "tabs").mkdir(exist_ok=True)
        (copy / "tabs" / "zz_mate_tab.py").write_text(MATES_TAB, encoding="utf-8")
        python = python or layout.python_for(module)
        result = run_checks(copy, [f"{t['where']}.{t['name']}" for t in chosen], python)
        failing = [t for t in result["tests"] if t["status"] in ("FAIL", "ERROR") and not t["where"].startswith("unittest.")]
        if failing:  # one that fails in the copy without the tab as well has another reason
            (copy / "tabs" / "zz_mate_tab.py").unlink()
            alone = {(t["where"], t["name"]) for t in run_checks(copy, [f"{t['where']}.{t['name']}" for t in failing], python)["tests"] if t["status"] == "ok"}
            failing = [t for t in failing if (t["where"], t["name"]) in alone]
    return {**result, "tests": failing} if failing else {}


DRAWN_SECONDS = 25  # a module that needs longer to open and draw is not compared


def drawn_numbers(module: Path, python: str | None = None) -> dict:
    """What the module's plots draw with its default settings (see check_hooks/foundry_numbers.py); {} when it does not open."""
    entry, python = layout.find_entry(module), python or layout.python_for(module)
    if not entry:
        return {}
    with tempfile.TemporaryDirectory(prefix="foundry-drawn-", ignore_cleanup_errors=True) as folder:
        target = Path(folder) / "drawn.json"
        try:
            subprocess.run([python, "-c", "import foundry_numbers; foundry_numbers.main()", str(module), entry, str(target)], cwd=module, env=_check_env(module),
                           capture_output=True, timeout=DRAWN_SECONDS, **UTF8_TEXT)
            return json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, subprocess.SubprocessError):
            return {}


def _check_env(module: Path, **extra: str) -> dict[str, str]:
    # Plain output: colour codes (FORCE_COLOR in the server's environment) hide the FAIL lines the platform parses.
    return module_env(PYTHONPATH=os.pathsep.join([str(CHECK_HOOKS), str(module)]), FOUNDRY_STACK_AFTER=str(max(1, CHECK_TIMEOUT - STACK_BEFORE)), **extra)


def _recorded(path: Path, unfinished: str) -> tuple[list[dict], bool]:
    """(every test with its result, whether unittest came to its end). The test it was in when it did not: `unfinished`."""
    found, finished = {}, False
    for line in path.read_text(encoding="utf-8").splitlines() if path.is_file() else []:
        try:
            record = json.loads(line)
        except ValueError:  # cut off in the middle of a line
            continue
        if record.get("done"):
            finished = True
        else:
            found[record["where"], record["name"]] = record
    for record in found.values():
        at = record.pop("at", None)
        if record["status"] == "running":
            record |= {"status": unfinished, "seconds": round(max(0.0, time.time() - at), 3), "error": NOT_FINISHED}
        if "error" in record:
            record["error"] = _short(record["error"])
    return list(found.values()), finished


NOT_FINISHED = "it had not finished when the run stopped"


def _running(tests: list[dict]) -> dict | None:
    return next((t for t in reversed(tests) if t["status"] == "timeout" or t.get("error") == NOT_FINISHED), None)


VERBOSE_LINE = re.compile(r"^(test\w*) \(([\w.]+)\)(?:\n(?!test\w* \()([^\n]*?))? \.\.\. ", re.M)
# A test's result follows its " ... ", but whatever the module prints while the test runs comes in between.
VERBOSE_STATUS = re.compile(r"(?:^|(?<=\.\.\. ))(?:(ok|FAIL|ERROR|expected failure|unexpected success)[ \t]*$|(skipped)\b)", re.M)


def test_results(output: str) -> list[dict]:
    """Every test of a `unittest -v` run: name, module.Class, first docstring line and result."""
    text, found = reports.plain(output), []
    heads = list(VERBOSE_LINE.finditer(text))
    for index, m in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else len(text)
        status = VERBOSE_STATUS.search(text, m.end(), end)
        if status:
            found.append({"name": m.group(1), "where": m.group(2).removesuffix("." + m.group(1)),
                          **({"doc": m.group(3).strip()[:160]} if m.group(3) else {}), "status": status.group(1) or status.group(2)})
    return found[:TESTS_READ]


TESTS_READ = 400  # test results kept of one run
RUN_TESTS = "import foundry_run_tests; foundry_run_tests.main()"  # from CHECK_HOOKS
STACK_BEFORE = 15  # seconds before the time limit at which the check hook prints what is running
UNEVEN_SOURCE = "ColumnDataSource's columns must be of the same length"
CHECK_HOOKS = Path(__file__).parent / "check_hooks"  # sitecustomize: errors a handler shows in a status Div reach the test output; the test runner


def _partial(error: subprocess.TimeoutExpired) -> str:
    return reports.plain("".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else (part or "") for part in (error.stdout, error.stderr)))


def _finished(error: subprocess.TimeoutExpired) -> list[dict]:
    """The tests of a suite that ran out of time: those that finished, and the one it was in (status "timeout")."""
    partial = _partial(error)
    done = test_results(partial)
    running = next(((name, where) for name, where in reversed(re.findall(r"^(test\w*) \(([\w.]+)\)", partial, re.M))
                    if name not in {t["name"] for t in done}), None)
    return done + ([{"name": running[0], "where": running[1].rsplit(".", 1)[0], "status": "timeout"}] if running else [])


def _timeout_report(error: subprocess.TimeoutExpired, tests: list[dict] | None = None) -> str:
    """A suite that ran out of time: which test was running when it stopped, where the time went, and what had failed before."""
    partial = _partial(error)
    tests = _finished(error) if tests is None else tests
    running, stack = _running(tests), slow_stack(partial)
    timed = sorted((t for t in tests if t.get("seconds")), key=lambda t: -t["seconds"])
    total = sum(t["seconds"] for t in timed)
    if running is None:
        advice = ("No test was running: the time went to importing a file, or to setUpClass or setUpModule. Nothing slow may run while a file is "
                  "imported; move it into a function and make it fast.")
    elif timed and timed[0]["seconds"] < total / 3:
        advice = (f"No single test is slow: {len(timed)} tests took {total:.0f} s together, and {running['name']} only happened to be the one running. "
                  "Make what they share fast: compute a result once for all tests (setUpClass, a cached function), with fewer iterations or a "
                  "smaller grid or sample, without weakening what they assert.")
    else:
        advice = ("Every test must finish in seconds: make the slow test and the code it calls fast (fewer iterations, a smaller grid or "
                  "sample, a cached result, a warm start), without weakening what it asserts.")
    slowest = "".join(f"\n- {t['name']} ({t['where']}): {t['seconds']:.1f} s{', still running' if t is running else ''}" for t in timed[:5])
    failed = "".join(f"\n- {t['status']} {t['name']} ({t['where']}): {t.get('error', '')}" for t in [t for t in tests if t["status"] in ("FAIL", "ERROR")][:10])
    return (f"tests timed out after {CHECK_TIMEOUT}s" + (f" while running {running['name']} ({running['where']}.{running['name']})" if running else "")
            + f"; {len(tests) - bool(running)} test(s) had finished. {advice}"
            + (f"\n\nThe slowest tests:{slowest}" if slowest else "")
            + (f"\n\nWhere the time was going about {STACK_BEFORE} s before it stopped (most recent call first):\n{stack}" if stack else "")
            + (f"\n\nTests that had failed by then:{failed}" if failed else "")
            + "\n\nThe last lines it printed:\n" + _tail_only(_short_lines(partial.split("Timeout (", 1)[0]), 1000))


# What Windows gives as the exit code of a process that crashed, instead of a signal.
_WINDOWS_CRASH = {0xC0000005: "a segmentation fault", 0xC00000FD: "a stack overflow", 0xC0000409: "a fatal error in a compiled library"}


def _crash(code: int) -> str:
    """What ended a process that crashed, "" for an ordinary exit code."""
    if code == -9:
        return "stopped by the computer, most often because it used too much memory: use smaller arrays"
    if code < 0:
        return {-11: "a segmentation fault"}.get(code) or (signal.Signals(-code).name if -code in set(signal.Signals) else f"signal {-code}")
    return _WINDOWS_CRASH.get(code) or (f"code {code:#x}" if code >= 0xC0000000 else "")


def _stopped_report(code: int, tests: list[dict], output: str) -> str:
    """The Python process ended before unittest did, so no result says why."""
    # A crash that Python itself reports can end with a plain exit code (3 on Windows).
    fatal = re.search(r"Fatal Python error: ([^\n]+)", output)
    crash = _crash(code) or (fatal and f"a fatal error: {fatal[1].strip()}")
    running, stack = _running(tests), slow_stack(output)
    where = f"while running {running['name']} ({running['where']}.{running['name']})" if running else "after the last test it ran" if tests else "before the first test"
    return ((f"Python crashed ({crash})" if crash else f"Python ended early (exit code {code})") + f" {where}; {len(tests) - bool(running)} test(s) had finished. "
            + ("This is no failed assertion: the whole process died, in a call into a compiled library." if crash else
               "The output below may say why; if not, something ended the process itself (os._exit, for example).")
            + (f"\n\nWhere it was (most recent call first):\n{stack}" if stack else ""))


def _uneven_lines(output: str) -> list[str]:
    where = list(dict.fromkeys(re.findall(r"^\[platform uneven columns\] (.*)", output, re.M))) or re.findall(r"Current lengths: ([^\n]*)", output) or [""]
    return [f"Columns of different lengths: {line}" for line in where[:4]] if UNEVEN_SOURCE in output else []


def _uneven(output: str) -> str:
    """Bokeh only warns about it, but the browser then draws nothing or garbage for that plot."""
    where = [line.split(": ", 1)[1] for line in _uneven_lines(output)]
    if not where:
        return ""
    return ("FAILED: a ColumnDataSource got columns of different lengths:" + "".join(f"\n- {line}" for line in where) + "\n"
            "The plot that uses it will not draw correctly in the browser. Assign the whole `source.data = dict(...)` at once "
            "with columns of equal length, never one column at a time.")


def slow_stack(output: str, limit: int = 10) -> str:
    """Where Python was, from the check hook's faulthandler dump (a time-out or a crash): the module's own frames, plus the
    library call it was inside (the first frame), so the Builder sees which line spent the time."""
    dump = re.search(r"(?:Timeout \(\d.*?|^Current thread 0x[^\n]*)most recent call first\):", output, re.M | re.S)
    if not dump:
        return ""
    # `<module>`: code that runs on import. Python's import machinery and the platform's own runner are of no use here.
    threads = [[f for f in re.findall(r'File "([^"]+)", line (\d+) in (\S+)', part) if not f[0].startswith("<") and "check_hooks" not in f[0]]
               for part in re.split(r"\n(?:Current t|T)hread 0x", re.split(r"\n\s*\n(?!(?:Current t|T)hread 0x)", output[dump.end():])[0])]
    own = lambda frames: any(not LIBRARY_PATH.search(f[0]) for f in frames)
    frames = next(filter(own, threads), threads[0])  # a thread that runs none of the module's code only waits
    kept = [f for index, f in enumerate(frames) if index == 0 or not LIBRARY_PATH.search(f[0])]
    return "\n".join(f"  {'/'.join(path.replace(chr(92), '/').split('/')[-2:])}:{line} in {name}" for path, line, name in kept[:limit])


def failing_names(result: dict) -> tuple[set[str], set[str]]:
    """(tests that fail, test files that failed as a whole). A suite that ran out of time names the test it was in; an
    import error or a failing setUpClass names no test, so every test of that file counts."""
    output = reports.plain(str(result.get("output", "")))
    names = set().union(*reports.failing_tests(output)) | set(result.get("must_run") or [])
    names |= {t["name"] for t in result.get("tests") or [] if t.get("status") in ("FAIL", "ERROR", "timeout")}
    names |= set(re.findall(r"while running (test\w*)", output))
    loader = set(re.findall(r"^ERROR: (\w+) \(unittest\.loader\._FailedTest", output, re.M))
    fixtures = {part for where in re.findall(r"^ERROR: (?:setUp|tearDown)(?:Class|Module) \(([\w.]+)\)", output, re.M) for part in where.split(".")}
    return names - loader, loader | fixtures


def _counts(tests: list[dict]) -> dict:
    counts: dict[str, int] = {}
    for test in tests:
        counts[test["status"]] = counts.get(test["status"], 0) + 1
    return counts


_MOVES = re.compile(r"\d+\.\d+|(?<=line )\d+|(?<=\.py:)\d+|(?<=', )\d+|(?<=from )-?\d[\d.e+-]*|(?<=to )-?\d[\d.e+-]*")


def app_faults(result: dict) -> set[str]:
    """The faults of the app itself, to compare two results: a line number moves with every edit, a value with the random numbers of a run."""
    return {same_fault(fault) for fault in result.get("app") or []}


def works(result: dict) -> bool:
    """Everything passes, or all that is left is a plot or table that is hard to read: the module opens and does what its tests ask. Such a
    fault is listed, and is no reason to leave the rest of the work unlooked at."""
    output = str(result.get("output", ""))
    return bool(result["passed"] or (result.get("app") and layout.DRAWN_FAIL in output and layout.CONTROLS_FAIL not in output
                                     and "columns of different lengths" not in output and not set().union(*failing_names(result))))


def same_fault(fault: str) -> str:
    return _MOVES.sub("#", re.sub(r"\d+ of \d+", "#", fault))


def failing_set(result: dict) -> frozenset:
    """What fails: each failing test with its kind of error, or the first line of the output when nothing is named
    (a load error). Running out of time is one and the same failure, whichever test it was in."""
    output = reports.plain(str(result.get("output", "")))
    if re.search(r"^tests timed out after", output, re.M):
        return frozenset(["tests timed out"])
    failed = [t for t in result.get("tests") or [] if t.get("status") in ("FAIL", "ERROR")]
    if failed and all(t.get("error") for t in failed):
        return frozenset((t["name"], re.split(r"[:\s]", t["error"], maxsplit=1)[0]) for t in failed)
    found = set()
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+)", block)
        if head:
            error = re.findall(r"^(\w+(?:Error|Exception))\b", block, re.M)
            found.add((head.group(2), error[-1] if error else head.group(1)))
    return frozenset(found) or frozenset(app_faults(result) or [output.strip()[:160]])


def _short(text: str, start: int = 200, end: int = 80) -> str:
    """The start and the end of a long text: an assertion on a page or an array prints all of it."""
    return text if len(text) <= start + end + 40 else f"{text[:start]} ... ({len(text) - start - end} characters cut) ... {text[-end:]}"


def _short_lines(output: str) -> str:
    return "\n".join(_short(line, 260, 120) for line in output.splitlines())


def _error_line(body: str) -> str:
    """The first line of the exception that ends a traceback; its message may go on for many lines that look like another."""
    lines = body.strip().splitlines()
    last = max((i for i, line in enumerate(lines) if re.match(r'\s+File "', line)), default=len(lines))
    after = [line.strip() for line in lines[last + 1:] if line.strip() and not line.startswith((" ", "\t"))]
    if after:
        return " ".join(after[:4]) if after[0].endswith(":") else after[0]
    return next((l.strip() for l in reversed(lines) if re.match(r"\s*\w+(\.\w+)*(Error|Exception|Warning)?:|\s*\w+Error\b", l)), "")


def failure_digest(output: str) -> str:
    """One line per failing test: the test, the error, and the deepest line of the module's own code in its traceback.
    The tail alone shows only the last traceback, so repairs fixed one failure per round, and nothing at all of a failure
    whose message is long (one assertIn on a page: no name, no line, no expected text)."""
    lines = []
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+) \(([\w.]+)\)", block)
        if not head:
            continue
        body = block.split("\n" + "-" * 70, 1)[-1]
        frames = [f for f in re.findall(r'File "([^"]+)", line (\d+), in (\S+)(?:\n    (?!File ")\s*(\S[^\n]*))?', body)
                  if not LIBRARY_PATH.search(f[0]) and not f[0].startswith("<")]
        error = _error_line(body)
        where = f" [at {Path(frames[-1][0]).name}:{frames[-1][1]} in {frames[-1][2]}]" if frames else ""
        code = frames[-1][3][:160] if frames else ""
        if code:
            where += f" at the line `{code}`"
        # "unexpected attribute 'text' to Button" reads like Button(text=...), but on a line that only reads `.text` it is
        # the wrong object (a live Haiku build rewrote the tab's buttons six times; the test had picked the wrong child).
        wrong = re.search(r"unexpected attribute '(\w+)' to (\w+)", error)
        if wrong and code and f"{wrong.group(2)}(" not in code and f".{wrong.group(1)}" in code:
            where += f" (this line reads .{wrong.group(1)} on a {wrong.group(2)}: it holds the wrong widget, so fix how it is looked up)"
        if "'generator' object is not subscriptable" in error and "select(" in code:
            where += " (Bokeh's select() gives a generator: use list(...)[0], or select_one)"
        elif (given := re.search(r"type object '(\w+)' has no attribute 'items'", error)):
            where += f" (Bokeh's select() takes a dictionary: select({{'type': {given.group(1)}}}))"
        name, full = head.group(2), head.group(3)  # Python 3.10 leaves the test's name out of the second
        lines.append(f"- {head.group(1)} {name} ({full.removesuffix('.' + name)}): {_short(error)}{where}")
    return f"{len(lines)} failing test(s):\n" + "\n".join(lines[:20]) if lines else ""


def _tail(output: str) -> str:
    """The end of the output, where a failure's traceback is; with -v the long list of passing tests is cut first.
    A digest of every failure comes first."""
    digest, output = "\n\n".join(part for part in (failure_digest(output), hook_reports(output)) if part), _short_lines(output)
    if digest:
        room = max(OUTPUT_TAIL - len(digest) - 2, 1200)
        return digest + "\n\n" + _tail_only(output, room)
    return _tail_only(output, OUTPUT_TAIL)


HOOK_LINE = "[platform check hook]"


def hook_reports(output: str, limit: int = 1800) -> str:
    """Errors the app showed in a status text while the tests ran (printed by check_hooks), each once, with the end of
    its traceback. They sit among the passing tests, which the tail cuts, so they are lifted out here."""
    blocks, seen = [], set()
    lines = output.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith(HOOK_LINE):
            continue
        message = line[len(HOOK_LINE):].strip()
        if message in seen:
            continue
        seen.add(message)
        block, rest = [message], lines[index + 1:index + 40]
        if rest and rest[0].startswith("Traceback"):
            frames = []
            for follow in rest[1:]:
                frames.append(follow)
                if not follow.startswith(" "):
                    break
            block += frames[-5:]
        blocks.append("\n".join(block))
    if not blocks:
        return ""
    return ("Errors the app caught and showed in a status text while the tests ran (printed by the platform):\n"
            + "\n\n".join(blocks))[:limit]


def _tail_only(output: str, limit: int) -> str:
    if len(output) <= limit:
        return output
    details = output.find("\n" + "=" * 70)
    if 0 <= details and len(output) - details <= limit:
        return "(passing tests listed above cut)" + output[details:]
    return output[-limit:]


def opens(module: Path, python: str | None = None) -> dict | None:
    """Load the app the way `bokeh serve` does, then render every page of the Flask app: {"passed", "output", "shown", "faults", "each", "look"},
    None for a module without an entry. `passed` answers whether there is something to hand over, whatever the tests say.
    `faults`: what is wrong in an app that does open (a slider whose callback raises, a plot that stays empty), "" for none;
    `each`: the same, a line each. `look`: what may be meant as it is, for the Designer."""
    entry, python = layout.find_entry(module), python or layout.python_for(module)
    if not entry:
        return None
    result = {"passed": True, "output": "", "faults": "", "each": [], "look": [],
              "shown": f" + load {entry} as a Bokeh app" + (" + render the Flask pages" if (module / "flask_app.py").is_file() else "")}
    # FLASK_RUN_FROM_CLI: a page that calls app.run() without `if __name__ == "__main__"` works, but would never come back from the import.
    env = _check_env(module, FOUNDRY_OPEN_SECONDS=str(layout.OPEN_SECONDS), FOUNDRY_WORK_SECONDS=str(layout.work_seconds()), FLASK_RUN_FROM_CLI="true")
    try:
        loaded = subprocess.run([python, "-c", layout.APP_LOAD_CHECK, str(module), entry], cwd=module, env=env,
                                capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
        output, code = reports.plain(loaded.stdout + "\n" + loaded.stderr), loaded.returncode
    except subprocess.TimeoutExpired as error:
        output, code = _partial(error), None
    steps = re.findall(r"^\[platform step\] (.*)", output, re.M)
    step, stack = steps[-1] if steps else entry, slow_stack(output)
    output = re.sub(r"^\[platform step\] .*\n?", "", output, flags=re.M).strip()
    if step in layout.CONTROLS_STEP and code not in (0, layout.OPENS_WITH_FAULTS):
        return result  # the app and its pages were drawn before; trying the controls is an extra and never a reason to fail
    if code is None or _crash(code):
        said = f"{step} did not finish loading within {CHECK_TIMEOUT} s" if code is None else f"Python crashed ({_crash(code)}) while loading {step}"
        advice = (" Nothing may wait or compute for long while it loads: compute the default result once and keep it, or only when a button is pressed."
                  if code is None else "")
        return {**result, "passed": False, "output": f"The app cannot be opened: {said}.{advice}"
                + (f"\n\nWhere it was (most recent call first):\n{stack}" if stack else "") + ("\n\n" + _tail_only(_short_lines(output.split("Timeout (", 1)[0]), 1000)).rstrip()}
    if code not in (0, layout.OPENS_WITH_FAULTS):
        return {**result, "passed": False, "output": _tail_only(_short_lines(output), OUTPUT_TAIL)}
    said = lambda mark: [line.removeprefix(mark) for line in loaded.stdout.splitlines() if line.startswith(mark)]
    if left := said(layout.LEFT_LINE):
        result["shown"] += f" (not tried: {left[0]})"
    starts = [at for at in map(loaded.stdout.rfind, (layout.CONTROLS_FAIL, layout.DRAWN_FAIL)) if at >= 0]
    told = loaded.stdout[min(starts):].split(layout.FAULT_LINE)[0].strip() if starts and code == layout.OPENS_WITH_FAULTS else ""
    return {**result, "each": [*said(layout.FAULT_LINE), *_uneven_lines(output)], "look": said(layout.LOOK_LINE), "faults": "\n\n".join(part for part in (told, _uneven(output)) if part)}
