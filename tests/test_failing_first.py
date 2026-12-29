"""After a repair the tests that failed run first, and everything only once they pass (audit, 2026-12-27: 54 % of the
repair time was the whole suite running again to show the same failure)."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock

from module_platform import build
from test_build import BROKEN, ENGINE, Scripted, reply
from test_criterion import CRITERION_TEST, CriterionScripted, build_with_strict_test, criterion_test, proposal
from test_self_healing import ORIGINAL, broken_build
from test_stopped_runs import StoppedHelpers

SUITE = """import unittest
import pathlib
import value


class T(unittest.TestCase):
    def test_right(self):
        self.assertEqual(value.x, 1)

    def test_other(self):
        pathlib.Path("ran_others").touch()
        self.assertTrue(value.ok)
"""


class CheckedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.module = Path(folder.name)
        (self.module / "tests").mkdir()
        (self.module / "tests" / "test_v.py").write_text(SUITE)
        self.builder = build.ModuleBuilder(mock.Mock())
        self.others = self.module / "ran_others"

    def check(self, value, before=None):
        (self.module / "value.py").write_text(value)
        self.others.unlink(missing_ok=True)
        with mock.patch.object(build, "FULL_AGAIN_MS", 0):  # a suite too slow to run again after every repair
            return self.builder._checked(self.module, {}, before)

    def test_the_whole_suite_waits_for_the_failing_test(self):
        first = self.check("x, ok = 0, True\n")
        self.assertTrue(self.others.exists())
        again = self.check("x, ok = 2, True\n", first)
        self.assertEqual((again["passed"], again["partial"], [t["name"] for t in again["tests"]]), (False, True, ["test_right"]))
        self.assertIn("2 != 1", again["output"])
        self.assertFalse(self.others.exists())
        still = self.check("x, ok = 3, True\n", again)  # and so on from a partial result
        self.assertFalse(self.others.exists())
        done = self.check("x, ok = 1, True\n", still)
        self.assertTrue(done["passed"] and self.others.exists() and not done.get("partial"))

    def test_a_repair_that_breaks_another_test_does_not_pass(self):
        first = self.check("x, ok = 0, True\n")
        broken = self.check("x, ok = 1, False\n", first)
        self.assertEqual((broken["passed"], broken.get("partial")), (False, None))
        self.assertEqual([t["name"] for t in broken["tests"] if t["status"] == "FAIL"], ["test_other"])

    def test_a_renamed_test_falls_back_to_the_whole_suite(self):
        first = self.check("x, ok = 0, True\n")
        (self.module / "tests" / "test_v.py").write_text(SUITE.replace("test_right", "test_correct"))
        again = self.builder._checked(self.module, {}, first, {"test_right"})
        self.assertEqual(sorted(t["name"] for t in again["tests"]), ["test_correct", "test_other"])


class FailingFirstBuilds(StoppedHelpers):
    def setUp(self):
        super().setUp()
        slow = mock.patch.object(build, "FULL_AGAIN_MS", 0)
        slow.start()
        self.addCleanup(slow.stop)

    def checks(self, run):
        return [(e["data"]["passed"], bool(e["data"].get("partial"))) for e in run["events"] if e["type"] == "build.checks"]

    def test_a_build_passes_only_on_a_whole_run(self):
        answers = [BROKEN, ORIGINAL]
        _, _, run = self.built(Scripted(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: answers.pop(0)})))
        self.assertIn("build.completed", self.types(run))
        self.assertEqual(self.checks(run), [(False, False), (False, True), (True, False)])

    def test_a_build_is_reported_as_failed_on_a_whole_run(self):
        _, _, run = self.built(Scripted(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: BROKEN})))
        self.assertFalse(next(e["data"] for e in run["events"] if e["type"] == "build.completed")["checks_passed"])
        self.assertEqual(self.checks(run)[-1], (False, False))

    def test_no_question_about_a_threshold_when_a_repair_broke_another_test(self):
        provider = CriterionScripted(on_proposal=proposal, on_build=build_with_strict_test,
                                     on_repair=lambda _t: reply({CRITERION_TEST: criterion_test(6), ENGINE: "def fit_line(xs, ys):\n    raise ValueError('x')\n"}))
        _, _, run = self.built(provider)
        self.assertNotIn("criterion.question", self.types(run))


if __name__ == "__main__":
    unittest.main()
