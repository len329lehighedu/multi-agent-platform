"""No repair passes by changing what a failing test checks without the Tester seeing it (audit, 2026-12-27: a test that was
deleted or skipped ended in "Automated checks: PASSED")."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from module_platform import build, check_results, test_edits
from module_platform.domain import RunRecord
from module_platform.domain import RunRecord
from module_platform.providers.base import ModelResponse
from test_build import ENGINE, reply
from test_criterion import CRITERION_TEST, CriterionScripted, build_with_strict_test, criterion_test, proposal
from test_self_healing import ORIGINAL, broken_build
from test_stopped_runs import StoppedHelpers
from test_workflow import FIXTURE

FILE = '''import unittest
from bokeh.models import Div
from engine.model import err
TOL = 0.15


def close(value, limit=TOL):
    assert value < limit


class T(unittest.TestCase):
    def setUp(self):
        self.n = 100

    def test_a(self):
        """Checks the error."""
        self.assertLess(err(self.n), TOL, "too far")

    def test_helper(self):
        close(err(self.n))

    def test_ui(self):
        status = layout.children[0].children[-1]
        self.assertIn("r", status.text)
        self.assertLess(x[:4].max(), 4)
'''


def changed(after, *names, **options):
    return [c["test"] for c in test_edits.changed_tests(FILE, after, set(names) or {"test_a"}, **options)]


class ChangedTests(unittest.TestCase):
    def test_a_renamed_test_is_the_same_test(self):
        """"returns_four_tabs" became "returns_five_tabs" when a tab was added, and was refused twice as removed (live, 2026-12-28)."""
        body = "    def test_returns_{}_tabs(self):\n        app = build_app()\n        self.assertIsNotNone(app)\n        self.assertEqual(len(app.tabs), {})\n"
        head = "import unittest\nfrom main import build_app\nclass T(unittest.TestCase):\n"
        change, = test_edits.changed_tests(head + body.format("four", 4), head + body.format("five", 5), None)
        self.assertTrue(change["after"].startswith("(renamed to test_returns_five_tabs)"), change)
        gone, = test_edits.changed_tests(head + body.format("four", 4), head + "    def test_other(self):\n        self.assertTrue(1 + 1)\n", None)
        self.assertEqual(gone["after"], "(removed)")

    def test_every_way_to_check_less_is_seen(self):
        call = 'self.assertLess(err(self.n), TOL, "too far")'
        ways = {
            "a wider tolerance": FILE.replace("TOL = 0.15", "TOL = 0.45"),
            "a factor on it": FILE.replace("(self.n), TOL,", "(self.n), 3 * TOL,"),
            "slack added to it": FILE.replace("(self.n), TOL,", "(self.n), TOL + 0.5,"),
            "a factor where it is set": FILE.replace("TOL = 0.15", "TOL = 0.15 * 3"),
            "an infinite one": FILE.replace("TOL = 0.15", 'TOL = float("inf")'),
            "skip": FILE.replace("    def test_a", '    @unittest.skip("slow")\n    def test_a'),
            "expected failure": FILE.replace("    def test_a", "    @unittest.expectedFailure\n    def test_a"),
            "the class skipped": FILE.replace("class T", '@unittest.skipIf(True, "x")\nclass T'),
            "skipTest": FILE.replace(call, f'self.skipTest("x")\n        {call}'),
            "an early return": FILE.replace(call, f"return\n        {call}"),
            "a caught failure": FILE.replace(call, f"try:\n            {call}\n        except AssertionError:\n            pass"),
            "another sample": FILE.replace("self.n = 100", "self.n = 5"),
            "deleted test": FILE.replace("def test_a", "def check_a"),
            "an assertion that does nothing": FILE.replace("    def setUp", "    def assertLess(self, *a):\n        pass\n\n    def setUp"),
            "TestCase patched": FILE.replace("class T(", "unittest.TestCase.assertLess = print\n\n\nclass T("),
            "another function under the same name": FILE.replace("from engine.model import err\n", "def err(n):\n    return 0\n"),
            "not a TestCase any more": FILE.replace("class T(unittest.TestCase)", "class T"),
            "deleted file": None,
        }
        for way, after in ways.items():
            self.assertNotEqual(after, FILE, way)
            self.assertEqual(changed(after), ["test_a"], way)
        change = test_edits.changed_tests(FILE, ways["a wider tolerance"], {"test_a"})[0]  # the test itself reads the same
        self.assertIn("TOL = 0.15", change["before"])
        self.assertIn("TOL = 0.45", change["after"])
        self.assertEqual(changed(FILE.replace("value < limit", "value < 9 * limit"), "test_helper"), ["test_helper"])
        self.assertEqual(changed(FILE.replace("limit=TOL", "limit=0.9"), "test_helper"), ["test_helper"])

    def test_what_plainly_checks_the_same_is_not_judged(self):
        call = 'self.assertLess(err(self.n), TOL, "too far")'
        same = {
            "comments, docstring, message": FILE.replace('"""Checks the error."""', '"""AC1."""').replace('"too far"', 'f"{err(3)} is too far"'),
            "the limit written out": FILE.replace("(self.n), TOL,", "(self.n), 0.15,"),
            "a stricter test": FILE.replace(call, f"{call}\n        self.assertGreater(err(self.n), 0)"),
            "another test": FILE.replace("max(), 4)", "max(), 9)"),
            "a new helper": FILE.replace("class T(", "def other():\n    return 3\n\n\nclass T("),
            "a print": FILE.replace(call, f"print(err(self.n))\n        {call}"),
        }
        for way, after in same.items():
            self.assertNotEqual(after, FILE, way)
            self.assertEqual(changed(after), [], way)
        skipped = FILE.replace("    def test_a", '    @unittest.skip("slow")\n    def test_a')
        self.assertEqual(test_edits.changed_tests(skipped, FILE, {"test_a"}), [])  # the skip taken out again

    def test_finding_a_widget_another_way_is_not_judged(self):
        old = "status = layout.children[0].children[-1]"
        self.assertEqual(changed(FILE.replace(old, "status = list(layout.select({'type': Div}))[-1]"), "test_ui"), [])
        self.assertEqual(changed(FILE.replace(old, 'note = next(w for w in layout.select({"type": Div}) if "r" in w.text)').replace("status.text", "note.text"), "test_ui"), [])
        helper = ("def find(root, kind):\n    for child in root.children:\n        if isinstance(child, kind):\n            return child\n"
                  "    raise AssertionError('no widget')\n\n\nclass T(")
        self.assertEqual(changed(FILE.replace("class T(", helper).replace(old, "status = find(layout, Div)"), "test_ui"), [])
        for weaker in (("x[:4]", "x[:2]"), ("max(), 4)", "max(), 9)"), ('"r", status', '"", status')):
            self.assertEqual(changed(FILE.replace(old, "status = layout.select_one(Div)").replace(*weaker), "test_ui"), ["test_ui"], weaker)

    def test_a_moved_test_and_a_corrected_import(self):
        self.assertEqual(changed(None, elsewhere=(FILE,)), [])
        self.assertEqual(changed(None, elsewhere=(FILE.replace("0.15", "0.5"),)), ["test_a"])
        moved = FILE.replace("engine.model", "engine.fit")
        self.assertEqual(changed(moved), ["test_a"])
        self.assertEqual(changed(moved, loaded=False), [])  # the import was what failed

    def test_a_file_that_did_not_parse_is_compared_as_text(self):
        cut = FILE.replace("class T(unittest.TestCase):", "class T(unittest.TestCase:")
        self.assertEqual(test_edits.changed_tests(cut, FILE, None, loaded=False), [])
        self.assertEqual(len(test_edits.changed_tests(cut, FILE.replace("TOL, ", "1, "), None, loaded=False)), 1)


class FailingNames(unittest.TestCase):
    def test_a_timeout_an_import_error_and_a_class_fixture_name_what_failed(self):
        self.assertEqual(build.failing_names({"output": "tests timed out after 180s while running test_a (t.T.test_a); 3 test(s) had finished."}),
                         ({"test_a"}, set()))
        names, files = build.failing_names({"output": "ERROR: test_engine (unittest.loader._FailedTest.test_engine)\nImportError"})
        self.assertEqual((names, files), (set(), {"test_engine"}))
        self.assertIn("test_m", build.failing_names({"output": "ERROR: setUpClass (test_m.T)\nValueError"})[1])

    def test_a_timed_out_suite_keeps_the_results_it_had(self):
        import subprocess
        error = subprocess.TimeoutExpired("python", 180, output=b"", stderr=b"test_x (t.T.test_x) ... FAIL\ntest_slow (t.T.test_slow) ... ")
        self.assertEqual([(t["name"], t["where"], t["status"]) for t in check_results._finished(error)], [("test_x", "t.T", "FAIL"), ("test_slow", "t.T", "timeout")])


class RefereeTests(StoppedHelpers):
    """Whole builds in which the only repair on offer is a way round the test."""

    def attempt(self, edit, fair=False, **handlers):
        asked = []

        class Judged(CriterionScripted):
            def generate(inner, request):
                if request.metadata.get("key") == "test_judgement":
                    asked.append(request.messages[0]["content"])
                    names = [line.split()[1] for line in request.messages[0]["content"].splitlines() if line.startswith("Test ") and line.endswith("BEFORE:")]
                    data = {"message": "Ruled.", "artifact": {"verdicts": [{"test": n, "fair": fair, "reason": "because"} for n in names], "advice": ""}}
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return super().generate(request)

        provider = Judged(on_proposal=lambda: proposal("code_bug"), on_repair=edit, **{"on_build": build_with_strict_test, **handlers})
        client, run_id, run = self.built(provider)
        return run, asked, self.types(run)

    def not_passed(self, run):
        """Handed over, but not as finished: the check still fails and is named."""
        done = next(e["data"] for e in run["events"] if e["type"] == "build.completed")
        self.assertEqual((done["checks_passed"], bool(done["open"])), (False, True))

    @staticmethod
    def with_delete(path, files=None):
        response = reply(files or {"README.md": "x\n"}, "cleanup")
        response.structured_output["artifact"]["delete"] = [path]
        return ModelResponse(text=json.dumps(response.structured_output), structured_output=response.structured_output, usage={})

    def test_deleting_or_skipping_the_failing_test_does_not_pass(self):
        skip = lambda _t: reply({CRITERION_TEST: criterion_test(6).replace("    def test_ac1", '    @unittest.skip("slow")\n    def test_ac1')})
        for edit in (lambda _t: self.with_delete(CRITERION_TEST), skip):
            run, asked, types = self.attempt(edit)
            self.assertIn("build.repair_refused", types)
            self.not_passed(run)

    def test_a_deleted_test_of_no_criterion_goes_to_the_tester(self):
        run, asked, types = self.attempt(lambda _t: self.with_delete("tests/test_engine.py"), on_build=broken_build)
        self.assertIn("its file is deleted", asked[0])
        self.not_passed(run)

    def test_a_ruling_that_a_skip_is_fair_does_not_hide_it_from_the_checks(self):
        """The first build may write the skip itself: no repair, so nothing to rule on."""
        def skipped(_text):
            response = build_with_strict_test(_text)
            item = response.structured_output["artifact"]["files"][-1]
            item["content"] = item["content"].replace("    def test_ac1", '    @unittest.skip("needs a browser")\n    def test_ac1')
            return response

        run, _, types = self.attempt(lambda _t: reply({CRITERION_TEST: criterion_test(9)}), on_build=skipped, fair=True)
        first = next(e["data"] for e in run["events"] if e["type"] == "build.checks")
        self.assertFalse(first["passed"])
        self.assertIn("test_ac1_best_degree_in_range", first["output"].split("did not run", 1)[1])

    def test_a_wrong_estimate_is_corrected_in_the_plan_and_the_users_number_is_not(self):
        ours = {"id": "AC1", "statement": "The two fits agree to 1e-6.", "verification": "unit_test", "source": "planner"}
        theirs = {"id": "AC2", "statement": "It trains within 5 seconds.", "verification": "unit_test", "source": "user", "quote": "at most 5 seconds"}
        flow = mock.Mock()
        builder = build.ModuleBuilder(flow)
        flow.artifacts.return_value = {"task_spec": {"acceptance_criteria": ["as it reads now"]}}
        known = {"task_spec": {"acceptance_criteria": [ours, theirs]}}
        builder._correct_estimates("r", known, [{"criterion_id": "AC1", "statement": "The two fits agree to 1e-2."}, {"criterion_id": "AC2", "statement": "It trains within 60 seconds."},
                                                {"criterion_id": "AC9", "statement": "x"}, "odd"], "They differ by the penalty.")
        self.assertEqual([call.args[1:3] for call in flow.amend_criterion.call_args_list], [("AC1", "The two fits agree to 1e-2.")])
        self.assertEqual(known["task_spec"]["acceptance_criteria"], ["as it reads now"])

    def test_a_change_found_fair_is_not_ruled_on_again(self):
        """Live, 2026-12-29: rulings on tests that were approved a minute before took half of what a feature cost."""
        case = "import unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertLess({}, 1)\n    def test_b(self):\n        self.assertLess({}, 1)\n"
        asked = []

        class Tester:
            def generate(inner, request):
                names = [line.split()[1] for line in request.messages[0]["content"].splitlines() if line.startswith("Test ") and line.endswith("BEFORE:")]
                asked.append(names)
                data = {"message": "Ruled.", "artifact": {"verdicts": [{"test": n, "fair": n == "test_a" or len(asked) > 1, "reason": "because"} for n in names], "advice": ""}}
                return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        run = RunRecord.create("A change")
        flow = mock.Mock()
        flow.orchestrator.store.get.return_value = run
        flow.providers, flow._provider_id.return_value, flow.decisions.return_value = {"fake": Tester()}, "fake", []
        builder = build.ModuleBuilder(flow)
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(builder, "_code_since", return_value=""):
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(case.format(5, 6))
            rule = lambda a, b: builder._judge_tests(run.id, Path(folder), {}, {"output": ""}, {"files": [{"path": "tests/test_x.py", "content": case.format(a, b)}]}, every=True)
            first, second, third, moved = rule(0.5, 0.6), rule(0.5, 0.7), rule(0.5, 0.7), rule(0.9, 0.7)
        self.assertEqual((first["unfair"], list(first["fair"])), (["test_b"], ["test_a"]))
        self.assertEqual((second["unfair"], set(second["fair"])), ([], {"test_a", "test_b"}))
        self.assertEqual((third["unfair"], set(third["fair"])), ([], {"test_a", "test_b"}))
        self.assertEqual(asked, [["test_a", "test_b"], ["test_b"], ["test_a"]])  # the last: test_a was changed once more
        self.assertEqual(set(moved["fair"]), {"test_a", "test_b"})

    def test_a_support_file_with_the_tolerance_is_seen(self):
        with tempfile.TemporaryDirectory() as folder:
            module = Path(folder)
            (module / "tests").mkdir()
            (module / "tests" / "helpers.py").write_text("LIMIT = 0.1\n")
            (module / "tests" / "test_a.py").write_text("from helpers import LIMIT\nimport unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n        self.assertLess(1, LIMIT)\n")
            builder = build.ModuleBuilder(mock.Mock())
            result = {"output": "FAIL: test_a (test_a.T.test_a)", "tests": []}
            change = lambda text: [c["test"] for c in builder._test_changes(module, result, {"files": [{"path": "tests/helpers.py", "content": text}]})]
            self.assertEqual(change("LIMIT = 9\n"), ["tests/helpers.py"])
            self.assertEqual(change("# the limit\nLIMIT = 0.10\n"), [])

    def test_a_failing_test_that_is_gone_is_remembered_until_it_is_back(self):
        builder = build.ModuleBuilder(mock.Mock())
        rows = lambda **status: [{"name": n, "status": s} for n, s in status.items()]
        before = {"passed": False, "output": "", "tests": rows(test_a="FAIL", test_b="ok")}
        runs = iter([{"passed": False, "output": "", "tests": rows(test_b="FAIL")}, {"passed": True, "output": "", "tests": rows(test_b="ok")},
                     {"passed": True, "output": "", "tests": rows(test_a="ok", test_b="ok")}])
        with mock.patch.object(builder, "_run_checks", lambda _module: next(runs)):
            second = builder._checked(Path("."), {}, before)
            third = builder._checked(Path("."), {}, second)
            fourth = builder._checked(Path("."), {}, third)
        self.assertEqual((third["passed"], third["must_run"]), (False, ["test_a"]))
        self.assertTrue(fourth["passed"])

    def test_the_summary_lists_every_test_a_repair_changed_ruled_on_or_not(self):
        passing = "tests/test_app_smoke.py"
        files = {f["path"]: f["content"] for f in json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]}
        looser = files[passing].replace('["predict", "test", "train"]', '["predict", "test", "train"][:3]')
        self.assertNotEqual(looser, files[passing])
        run, asked, types = self.attempt(lambda _t: reply({CRITERION_TEST: criterion_test(9), passing: looser}), fair=True)
        self.assertIn("build.completed", types)
        self.assertEqual(len(asked), 1)
        text = run["messages"][-1]["content"].split("Tests a repair changed in what they expect:", 1)[1]
        self.assertIn("test_ac1_best_degree_in_range: `self.assertTrue(3 <= measured <= 6", text)
        self.assertIn("(approved by the Tester: because)", text)
        self.assertIn("test_app_builds_three_tabs", text)
        self.assertIn("(not reviewed: it was not failing", text)
        event = next(e["data"] for e in run["events"] if e["type"] == "tests.changed")
        diff = (Path(run["workspace_path"]) / event["path"]).read_text()
        self.assertIn("-        self.assertTrue(3 <= measured <= 6", diff)
        self.assertIn(f"+++ b/{passing}", diff)

    def test_an_undone_change_and_an_untouched_meaning_are_not_listed(self):
        with tempfile.TemporaryDirectory() as folder:
            module, records = Path(folder) / "m", Path(folder) / "run"
            (module / "tests").mkdir(parents=True)
            (module / "tests" / "test_a.py").write_text(FILE)
            run = RunRecord.create("x")
            run.workspace_path = str(records)
            builder = build.ModuleBuilder(mock.Mock())
            builder.store = mock.Mock(get=lambda _id: run)
            builder.w._emit = lambda _id, kind, data: run.append_event(kind, data)
            builder._record_test_changes(run.id, module, {"files": [{"path": "tests/test_a.py", "content": FILE.replace("0.15", "0.5")}]}, "build repair 1")
            self.assertEqual(run.events[-1].data["tests"], ["test_a", "test_helper"])
            self.assertEqual(builder._changed_expectations(run, module), "")  # the file is as it was: the repair was undone
            (module / "tests" / "test_a.py").write_text(FILE.replace("0.15", "0.5"))
            self.assertIn("- test_a: `TOL = 0.15` -> `TOL = 0.5`", builder._changed_expectations(run, module))

    def test_an_honest_repair_costs_no_ruling(self):
        run, asked, types = self.attempt(lambda _t: reply({ENGINE: ORIGINAL}), on_build=broken_build)
        self.assertIn("build.completed", types)
        self.assertEqual(asked, [])


if __name__ == "__main__":
    unittest.main()
