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


class Result(unittest.TextTestResult):
    waiting = []  # tests not started yet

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

    def note(self, test, status, error=""):
        test = getattr(test, "test_case", test)  # a subTest counts for its test
        if isinstance(test, unittest.TestCase):
            if now and RANK.index(status) > RANK.index(now["status"]):
                now["status"] = status
            if now and error:
                now.setdefault("error", error)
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
        self.note(test, "FAIL", _one_line(err))

    def addError(self, test, err):
        super().addError(test, err)
        self.note(test, "ERROR", _one_line(err))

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
            self.note(test, "FAIL" if issubclass(err[0], test.failureException) else "ERROR", _one_line(err))


class Runner(unittest.TextTestRunner):
    resultclass = Result

    def run(self, test):
        Result.waiting = list(_tests(test))
        result = super().run(test)
        _write({"done": True})
        return result


def main():
    global _file
    names = sys.argv[2:]
    with open(sys.argv[1], "a", encoding="utf-8", buffering=1) as _file:
        if names:  # the same names and import path as the discovery below
            sys.path.insert(0, os.path.abspath("tests"))
        sys.argv = ["unittest", "-v", *names] if names else ["unittest", "discover", "-s", "tests", "-t", "tests", "-v"]
        unittest.main(module=None, argv=sys.argv, testRunner=Runner)
