"""Runs a module's own tests, its app and its pages, and turns what they print into something an agent can act on.

No model is called here. `run_checks` is the one way in: {"passed", "command", "output", "tests", "duration_ms"}.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from . import layout
from . import reports
from .environment import LIBRARY_PATH, UTF8_TEXT, module_env

CHECK_TIMEOUT = 180
OUTPUT_TAIL = 3500


def run_checks(module: Path, only: list[str] | None = None, python: str | None = None) -> dict:
    """The module's tests, then its app and pages. `only`: just these tests ("test_file.Class.test"), nothing after them.
    `python`: the module's interpreter, for a copy that has no environment of its own."""
    python = python or layout.python_for(module)
    # -v names every test with its result, so the Tester can cite evidence per case (dots alone left every QA "blocked").
    command = [python, "-m", "unittest", "discover", "-s", "tests", "-t", "tests", "-v"]
    shown = "python -m unittest discover -s tests" + ("" if python == sys.executable else f" (with {python})")
    if only:
        command = [python, "-c", ONLY_THESE, *only]
        shown = f"python -m unittest, first the {len(only)} test(s) that failed"
    started = time.monotonic()
    if not (module / "tests").is_dir():
        return {"passed": False, "command": shown, "output": "tests/ directory is missing", "duration_ms": 0}
    # Plain output: colour codes (FORCE_COLOR in the server's environment) hide the FAIL lines the platform parses.
    env = module_env(**{"PYTHONPATH": os.pathsep.join([str(CHECK_HOOKS), str(module)]), "FOUNDRY_STACK_AFTER": str(CHECK_TIMEOUT - 15)})
    try:
        done = subprocess.run(command, cwd=module, env=env, capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
        output, passed = (done.stdout + done.stderr), done.returncode == 0
        tests = test_results(output)
        if passed and UNEVEN_SOURCE in output:
            # Bokeh only warns, but the browser then draws nothing or garbage for that plot.
            where = re.search(r"Current lengths: [^\n]*", output)
            output, passed = output + (f"\n\nFAILED: a ColumnDataSource got columns of different lengths ({where.group(0) if where else 'see the warning above'}). "
                                       "The plot that uses it will not draw correctly in the browser. Assign the whole `source.data = dict(...)` at once "
                                       "with columns of equal length, never one column at a time."), False
        if passed and not only and (opened := opens(module, python)) is not None:
            # Unit tests cannot see Bokeh's own checks (callback signatures, bad properties) or a broken page.
            shown += opened["shown"]
            if not opened["passed"]:
                output, passed = output + "\n" + opened["output"], False
    except subprocess.TimeoutExpired as error:
        output, passed = _timeout_report(error), False
        tests = _finished(error)
    return {"passed": passed, "command": shown, "output": _tail(reports.plain(output).strip()), "tests": tests, "duration_ms": int((time.monotonic() - started) * 1000)}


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
            found.append({"name": m.group(1), "where": m.group(2).rsplit(".", 1)[0],
                          **({"doc": m.group(3).strip()[:160]} if m.group(3) else {}), "status": status.group(1) or status.group(2)})
    return found[:TESTS_READ]


TESTS_READ = 400  # test results kept of one run
# The same names and import path as `unittest discover -s tests -t tests -v`, for a few tests by name.
ONLY_THESE = "import os, sys, unittest; sys.path.insert(0, os.path.abspath('tests')); unittest.main(module=None, argv=['unittest', '-v', *sys.argv[1:]])"
UNEVEN_SOURCE = "ColumnDataSource's columns must be of the same length"
CHECK_HOOKS = Path(__file__).parent / "check_hooks"  # sitecustomize: errors a handler shows in a status Div reach the test output


def _partial(error: subprocess.TimeoutExpired) -> str:
    return reports.plain("".join(part.decode("utf-8", "replace") if isinstance(part, bytes) else (part or "") for part in (error.stdout, error.stderr)))


def _finished(error: subprocess.TimeoutExpired) -> list[dict]:
    """The tests of a suite that ran out of time: those that finished, and the one it was in (status "timeout")."""
    partial = _partial(error)
    done = test_results(partial)
    running = next(((name, where) for name, where in reversed(re.findall(r"^(test\w*) \(([\w.]+)\)", partial, re.M))
                    if name not in {t["name"] for t in done}), None)
    return done + ([{"name": running[0], "where": running[1].rsplit(".", 1)[0], "status": "timeout"}] if running else [])


def _timeout_report(error: subprocess.TimeoutExpired) -> str:
    """A suite that ran out of time: which test was running when it stopped and which had finished (from the -v output so far)."""
    partial = _partial(error)
    done = test_results(partial)
    started = re.findall(r"^(test\w*) \(([\w.]+)\)", partial, re.M)
    running = next((f"{name} ({where})" for name, where in reversed(started) if name not in {t["name"] for t in done}), None)
    stack = slow_stack(partial)
    return (f"tests timed out after {CHECK_TIMEOUT}s" + (f" while running {running}" if running else "") + f"; {len(done)} test(s) had finished. "
            "Every test must finish in seconds: make the slow test and the code it calls fast (fewer iterations, a smaller grid or "
            "sample, a cached result, a warm start), without weakening what it asserts."
            + (f"\n\nWhere the time was going when it stopped (most recent call first):\n{stack}" if stack else "")
            + "\n\n" + partial.split("Timeout (", 1)[0][-2500:])


def slow_stack(output: str, limit: int = 10) -> str:
    """The main thread's stack from the check hook's faulthandler dump: the module's own frames, plus the library call
    it was inside (the first frame), so the Builder sees which line spent the time."""
    dump = output.split("Timeout (", 1)
    if len(dump) < 2:
        return ""
    thread = re.split(r"\n\s*\n|\nThread 0x", dump[1].split("most recent call first):", 1)[-1])[0]
    frames = re.findall(r'File "([^"]+)", line (\d+) in (\w+)', thread)
    kept = [f for index, f in enumerate(frames) if index == 0 or not LIBRARY_PATH.search(f[0])]
    return "\n".join(f"  {path.rsplit('/', 2)[-2] + '/' + path.rsplit('/', 1)[-1] if '/' in path else path}:{line} in {name}"
                     for path, line, name in kept[:limit])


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


def failing_set(result: dict) -> frozenset:
    """What fails: each failing test with its kind of error, or the first line of the output when nothing is named
    (a timeout, a load error)."""
    output = reports.plain(str(result.get("output", "")))
    found = set()
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+)", block)
        if head:
            error = re.findall(r"^(\w+(?:Error|Exception))\b", block, re.M)
            found.add((head.group(2), error[-1] if error else head.group(1)))
    return frozenset(found) or frozenset([output.strip()[:160]])


def failure_digest(output: str) -> str:
    """One line per failing test: the test, the error, and the deepest line of the module's own code in its traceback.
    The tail alone shows only the last traceback, so repairs fixed one failure per round."""
    lines = []
    for block in re.split(r"\n={60,}\n", output)[1:]:
        head = re.match(r"(FAIL|ERROR): (\w+) \(([\w.]+)\)", block)
        if not head:
            continue
        body = block.split("\n" + "-" * 70, 1)[-1]
        frames = [f for f in re.findall(r'File "([^"]+)", line (\d+), in (\w+)(?:\n    (?!File ")\s*(\S[^\n]*))?', body)
                  if not LIBRARY_PATH.search(f[0])]
        error = next((l.strip() for l in reversed(body.strip().splitlines()) if re.match(r"\s*\w+(\.\w+)*(Error|Exception|Warning)?:|\s*\w+Error\b", l)), "")
        where = f" [at {Path(frames[-1][0]).name}:{frames[-1][1]} in {frames[-1][2]}]" if frames else ""
        code = frames[-1][3][:160] if frames else ""
        if code:
            where += f" at the line `{code}`"
        # "unexpected attribute 'text' to Button" reads like Button(text=...), but on a line that only reads `.text` it is
        # the wrong object (a live Haiku build rewrote the tab's buttons six times; the test had picked the wrong child).
        wrong = re.search(r"unexpected attribute '(\w+)' to (\w+)", error)
        if wrong and code and f"{wrong.group(2)}(" not in code and f".{wrong.group(1)}" in code:
            where += f" (this line reads .{wrong.group(1)} on a {wrong.group(2)}: it holds the wrong widget, so fix how it is looked up)"
        lines.append(f"- {head.group(1)} {head.group(2)} ({head.group(3).rsplit('.', 1)[0]}): {error[:200]}{where}")
    return f"{len(lines)} failing test(s):\n" + "\n".join(lines[:20]) if len(lines) > 1 else ""


def _tail(output: str) -> str:
    """The end of the output, where a failure's traceback is; with -v the long list of passing tests is cut first.
    With several failures a digest of all of them comes first."""
    digest = "\n\n".join(part for part in (failure_digest(output), hook_reports(output)) if part)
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
    """Load the app the way `bokeh serve` does, then render every page of the Flask app: {"passed", "output", "shown"}, None for a
    module without an entry. On its own it answers whether there is something to hand over, whatever the tests say."""
    entry, python = layout.find_entry(module), python or layout.python_for(module)
    if not entry:
        return None
    env = module_env(**{"PYTHONPATH": os.pathsep.join([str(CHECK_HOOKS), str(module)])})
    loaded = subprocess.run([python, "-c", layout.APP_LOAD_CHECK, str(module), entry], cwd=module, env=env,
                            capture_output=True, timeout=CHECK_TIMEOUT, **UTF8_TEXT)
    return {"passed": loaded.returncode == 0, "output": loaded.stdout + loaded.stderr,
            "shown": f" + load {entry} as a Bokeh app" + (" + render the Flask pages" if (module / "flask_app.py").is_file() else "")}
