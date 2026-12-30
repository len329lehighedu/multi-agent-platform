"""Runs a module's tests the way `python -m unittest -v` does, and writes the result of each test to a file as soon as it is known.

The platform used to read the results from the printed text, where a progress counter without a line end hid a passing
test, a skipped class left no trace, and a crash or a time-out gave no reason. Used only while the platform checks a
module (see check_results); it never goes into one. Arguments: the file to write, then the tests to run (none: all).

One JSON object a line: first {"name", "where", "doc", "status": "running", "at"}, then the same with its result,
"seconds" and "error"; {"done": true} once unittest has finished.
"""

import json
import os
import re
import sys
import time
import traceback
import unittest

RANK = ("running", "ok", "skipped", "expected failure", "unexpected success", "FAIL", "ERROR")  # the worst one counts
now = None  # the record of the test that is running; the warning hook in sitecustomize names it
_file = None


def _write(record):
    _file.write(json.dumps(record) + "\n")


def _record(test):
    kind = type(test)
    doc = (test.shortDescription() or "").strip()
    # unittest shows the first line only: the IDs of the cases and criteria that stand below it belong to the test as well.
    more = [name for name in re.findall(r"\b[A-Z][\w-]*\d\w*", (getattr(test, "_testMethodDoc", None) or "").strip().partition("\n")[2]) if name not in doc[:160]]
    doc = doc[:160] + (f" ({', '.join(dict.fromkeys(more))})"[:80] if doc and more else "")
    return {"name": getattr(test, "_testMethodName", str(test)), "where": kind.__module__ + "." + kind.__qualname__, **({"doc": doc} if doc else {})}


def _one_line(error):
    """The exception as one line. An import or syntax error says what is wrong at its end, any other one at its start."""
    lines = [line.strip() for line in "".join(traceback.format_exception_only(error[0], error[1])).splitlines() if line.strip()]
    if not lines:
        return error[0].__name__
    if issubclass(error[0], SyntaxError) or "Failed to import test module" in lines[0]:
        return lines[-1]
    return " ".join(lines[:4]) if lines[0].endswith(":") else lines[0]


def _tests(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from _tests(item)
        elif item is not None:
            yield item


def _holds(test, trace):
    """What is on the page a failing test looked at: repairs guessed at the title of a slider, the columns of a plot or a shared name again and again."""
    if "bokeh.models" not in sys.modules:
        return ""
    from bokeh.document import Document
    from bokeh.models import ColumnDataSource, LayoutDOM, Plot, Widget
    places, found, shared = [vars(type(test)), vars(test)], {}, set()
    while trace:
        if os.path.basename(os.path.dirname(trace.tb_frame.f_code.co_filename)) == "tests":
            places.append(trace.tb_frame.f_locals)
        trace = trace.tb_next
    for name, value in [pair for place in places for pair in list(place.items())]:
        if name.strip("_") in ("storage", "store", "shared") and isinstance(value, dict):
            shared |= {str(key) for key in value}
        for item in value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple)) else [value]:
            for root in item.roots if isinstance(item, Document) else [item] if isinstance(item, LayoutDOM) else []:
                found.update({model.id: model for model in root.references()})
    lines = []
    for model in sorted(found.values(), key=lambda model: (len(model.id), model.id)):
        kind, has = type(model).__name__, model.properties_with_values()  # reading `.value` of a file input that has none raises
        title, value = has.get("title") or has.get("label") or has.get("labels"), has.get("value", has.get("active"))
        if isinstance(model, Plot):
            lines.append(f"{kind} titled {getattr(model.title, 'text', '')!r}")
        elif isinstance(model, ColumnDataSource):
            lines.append("data source with the columns " + ", ".join(f"{key} ({len(column)})" for key, column in model.data.items())[:300])
        elif isinstance(model, Widget) and (title or has.get("text")):
            text = re.sub(r"<[^>]+>|\s+", " ", str(title or has["text"])).strip()
            lines.append(f"{kind} {text[:80]!r}" + (f" = {str(value)[:40]}" if title and value is not None else ""))
    lines = list(dict.fromkeys(lines))[:39] + ([f"names in the shared storage: {', '.join(sorted(shared))[:300]}"] if shared else [])
    return f"What the page in {test._testMethodName} holds:\n" + "\n".join(f"- {line}" for line in lines) if found and lines else ""


class Result(unittest.TextTestResult):
    waiting = []  # tests not started yet
    looked = False  # said once: most tests of a tab fail on the same page

    def startTest(self, test):
        global now
        if test in self.waiting:
            self.waiting.remove(test)
        now = dict(_record(test), status="running", at=time.time())
        self.began = time.perf_counter()
        _write(now)
        super().startTest(test)

    def stopTest(self, test):
        global now
        super().stopTest(test)
        now["seconds"] = round(time.perf_counter() - self.began, 3)
        _write(now)
        now = None

    def note(self, test, status, error="", trace=None):
        test = getattr(test, "test_case", test)  # a subTest counts for its test
        if isinstance(test, unittest.TestCase):
            if now and RANK.index(status) > RANK.index(now["status"]):
                now["status"] = status
            if now and error:
                now.setdefault("error", error)
            if now and trace and not Result.looked:
                try:
                    now["holds"] = _holds(test, trace)
                except Exception:  # a help, never a reason to stop
                    now["holds"] = ""
                Result.looked = bool(now["holds"])
            return
        # "setUpClass (test_x.T)" or "setUpModule (test_x)": unittest then runs none of its tests and does not name them.
        what, _, where = str(test).partition(" (")
        for left in [t for t in self.waiting if what.startswith("setUp") and where[:-1] in (type(t).__module__, _record(t)["where"])]:
            self.waiting.remove(left)
            _write(dict(_record(left), status=status, error=what + ": " + error))

    def addSuccess(self, test):
        super().addSuccess(test)
        self.note(test, "ok")

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.note(test, "FAIL", _one_line(err), err[2])

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, "ERROR", _one_line(err), err[2])

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.note(test, "skipped", str(reason))

    def addExpectedFailure(self, test, err):
        super().addExpectedFailure(test, err)
        self.note(test, "expected failure", _one_line(err))

    def addUnexpectedSuccess(self, test):
        super().addUnexpectedSuccess(test)
        self.note(test, "unexpected success")

    def addSubTest(self, test, subtest, err):
        super().addSubTest(test, subtest, err)
        if err is not None:
            self.note(test, "FAIL" if issubclass(err[0], test.failureException) else "ERROR", _one_line(err), err[2])


class Runner(unittest.TextTestRunner):
    resultclass = Result

    def run(self, test):
        Result.waiting = list(_tests(test))
        result = super().run(test)
        _write({"done": True})
        return result


def other_seeds():
    """Runs each test named with every fixed seed moved on, several times, and prints how often it passed. Arguments: how many times, the tests."""
    import random

    import numpy as np
    shift = 0
    move = lambda seed: seed + shift if isinstance(seed, (int, np.integer)) and not isinstance(seed, bool) else seed
    generator, seed_numpy, seed_python, State = np.random.default_rng, np.random.seed, random.seed, np.random.RandomState

    class Moved(State):  # scikit-learn asks whether something is a RandomState
        def __init__(self, seed=None):
            super().__init__(move(seed))

    np.random.default_rng, np.random.RandomState = lambda seed=None: generator(move(seed)), Moved
    np.random.mtrand._rand = Moved()  # what scikit-learn takes without a seed, and then asks the same of
    np.random.seed, random.seed = lambda seed=None: seed_numpy(move(seed)), lambda seed=None, *more: seed_python(move(seed), *more)
    sys.path.insert(0, os.path.abspath("tests"))
    for name in sys.argv[2:]:
        passed = 0
        for shift in range(101, 101 + int(sys.argv[1])):
            result = unittest.TestResult()
            unittest.defaultTestLoader.loadTestsFromName(name).run(result)
            passed += result.testsRun == 1 and result.wasSuccessful() and not result.skipped
        print(f"\n[platform seeds] {name.rpartition('.')[2]} {passed}", flush=True)


def main():
    global _file
    names = sys.argv[2:]
    with open(sys.argv[1], "a", encoding="utf-8", buffering=1) as _file:
        if names:  # the same names and import path as the discovery below
            sys.path.insert(0, os.path.abspath("tests"))
        sys.argv = ["unittest", "-v", *names] if names else ["unittest", "discover", "-s", "tests", "-t", "tests", "-v"]
        unittest.main(module=None, argv=sys.argv, testRunner=Runner)
