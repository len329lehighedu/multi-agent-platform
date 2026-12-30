"""Tests that mean something: every planned case has one, it expects the right number, asks no more than the method can give, speaks
only about its own part, and a fix for the look leaves the numbers of the plots alone (faults of live builds, 2026-12)."""

import json
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest import mock

from module_platform import artifacts as checks
from module_platform import build, check_results, drawn, limits
from module_platform.design_kit import KIT_FILES
from module_platform.providers.base import ModelResponse
from test_build import Scripted, reply
from test_stopped_runs import StoppedHelpers
from test_workflow import FIXTURE

HEAD = "import math\nimport unittest\n\n\nclass T(unittest.TestCase):\n"


def method(name, body, doc=""):
    return f"    def {name}(self):\n" + (f'        """{doc}"""\n' if doc else "") + f"        {body}\n\n"


def written(*tests):
    return {"files": [{"path": "tests/test_x.py", "content": HEAD + "".join(tests)}], "notes": "n"}


def case(case_id, layer="engine", **more):
    return {"id": case_id, "layer": layer, "criterion_ids": ["AC1"], "description": "what it checks", "edge_case": False, **more}


def answer(artifact):
    data = {"message": "Done.", "question": None, "handoff_summary": "Done.", "artifact": artifact}
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class PlannedCases(unittest.TestCase):
    def test_a_case_without_a_test_is_named_with_the_name_its_test_must_have(self):
        plan = {"cases": [case("T-ENG-01"), case("T-ENG-02"), case("T-ENG-03")], "not_runnable": []}
        said, = checks.untested_cases(written(method("test_t_eng_01_peak", "pass")), plan)
        self.assertIn("T-ENG-02 (test_t_eng_02_<what>), T-ENG-03 (test_t_eng_03_<what>)", said)
        self.assertNotIn("T-ENG-01", said)

    def test_a_case_is_known_by_its_number_or_its_id_in_a_docstring(self):
        """The names live builds gave: T07 -> test_tc_eng_07, E1 -> test_tc_eng_01, two cases in one test."""
        plan = {"cases": [case("T07"), case("T8_reveal"), case("U1", "ui_contract"), case("T-SCI-04", "scientific"), case("T-UI-09", "browser"), case("T-SM-01", "smoke"), case("M1")],
                "not_runnable": ["M1: a person looks at it"]}
        tests = written(method("test_tc_eng_07_seed", "pass"), method("test_tc_08_button", "pass"), method("test_tc_ui_01_opens", "pass"), method("test_both", "pass", "AC1: T-SCI-04 and more."))
        self.assertEqual(checks.untested_cases(tests, plan), [])
        self.assertEqual(len(checks.untested_cases(written(method("test_tc_eng_17_seed", "pass")), {"cases": [case("T07")]})), 1)
        beside = {"cases": [case("T-AC8-size"), case("T-AC8-seed")]}  # both begin with 8: the number alone does not say which
        self.assertIn("T-AC8-seed", checks.untested_cases(written(method("test_t_ac8_size", "pass")), beside)[0])

    def test_a_number_or_a_variable_in_a_test_is_no_case_of_that_name(self):
        plan = {"cases": [case("T1"), case("T2")]}
        said, = checks.untested_cases(written(method("test_2d_heat", "T1 = 300\n        self.assertGreater(T1, 0)")), plan)
        self.assertIn("T1 (test_t1_<what>), T2 (test_t2_<what>)", said)
        named = {"files": [{"path": "tests/test_x.py", "content": HEAD + "    # T1: the mean\n" + method("test_mean", "pass", "The spread.\n\n        Checks T2.")}]}
        self.assertEqual(checks.untested_cases(named, plan), [])

    def test_a_case_named_below_the_first_line_of_a_docstring_is_known_after_the_run_too(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(HEAD + method("test_both", "pass", "The spread.\n\n        Checks AC1 and T-SCI-04."), encoding="utf-8")
            record, = check_results.run_checks(Path(folder))["tests"]
        self.assertEqual(record["doc"], "The spread. (AC1, T-SCI-04)")

    def test_what_a_feature_leaves_as_it_was_is_checked_by_the_tests_that_are_there(self):
        plan = {"cases": [case("T9_existing_tabs_unchanged"), case("T-REG-01", description="The other tabs still work")]}
        self.assertEqual(checks.untested_cases(written(), plan, extends=True), [])
        self.assertEqual(len(checks.untested_cases(written(), plan)), 1)

    def test_passed_needs_the_name_of_a_test(self):
        plan = {"cases": [case("T-1"), case("T-2"), case("T-3", "browser")]}
        report = lambda evidence: {"results": [{"case_id": "T-1", "status": "passed", "evidence": evidence}, {"case_id": "T-2", "status": "not_run", "evidence": "none"},
                                               {"case_id": "T-3", "status": "passed", "evidence": "seen in the browser"}], "defects": [], "verdict": "ready_for_review"}
        tests = [{"name": "test_peak_height", "status": "ok"}]
        self.assertIn("no test is named after T-1", checks.check_qa(plan, report("the whole suite passed"), tests)[0])
        self.assertEqual(checks.check_qa(plan, report("test_peak_height: ok"), tests), [])
        self.assertEqual(checks.check_qa(plan, report("all ok"), [{"name": "test_t_1_peak", "status": "ok"}]), [])
        self.assertEqual(checks.check_qa(plan, report("all ok")), [])  # no tests are known: nothing to compare with


class ExpectedNumbers(unittest.TestCase):
    PLAN = {"cases": [case("T-1", expression="9.8*(1-exp(-1/2))", expected=0.31)], "oracle_checks": [], "not_runnable": []}

    def test_code_works_the_number_out_and_the_builder_is_given_it(self):
        plan = json.loads(json.dumps(self.PLAN))
        plan["cases"] += [case("T-2", expression="v0*t", expected="about 3"), case("T-3", expected=["x"]), case("T-4")]
        changes = checks.tidy_names("test_plan", plan)
        self.assertAlmostEqual(plan["cases"][0]["expected"], 3.85599, places=4)
        self.assertIn("T-1: expected 0.31 -> 3.85", " ".join(changes))
        self.assertNotIn("expression", plan["cases"][1])  # not a formula of numbers: dropped, never a reason to reject the plan
        self.assertNotIn("expected", plan["cases"][2])
        schemas = checks.ArtifactSchemas.load(Path(__file__).parents[1] / "config" / "schemas")
        self.assertEqual(schemas.validate("test_plan", plan), [])
        given = build.plan_cases(plan)
        self.assertIn("Expects 3.855999535, worked out from 9.8*(1-exp(-1/2))", given)
        self.assertIn("-> test_t_1_<what>", given)

    def test_a_test_with_another_number_is_named(self):
        plan = json.loads(json.dumps(self.PLAN))
        checks.tidy_names("test_plan", plan)
        for wrong in ("self.assertAlmostEqual(speed(1), 0.31, delta=0.5)", "self.assertLess(abs(speed(1) - 0.31), 0.01)", "self.assertTrue(math.isclose(speed(1), 0.31))",
                      "assert abs(speed(1) - 0.31) < 0.01", "want = 0.31\n        self.assertAlmostEqual(speed(1), want, places=2)"):
            said, = checks.wrong_numbers(written(method("test_t_1_speed", wrong)), plan)
            self.assertIn("test_t_1_speed expects 0.31, but case T-1 works out 3.856", said)
            self.assertRegex(said, r"tests/test_x\.py, line [78]: ")

    def test_a_right_or_a_computed_number_is_left_alone(self):
        plan = json.loads(json.dumps(self.PLAN))
        checks.tidy_names("test_plan", plan)
        for right in ("self.assertAlmostEqual(speed(1), 3.86, delta=0.05)", "self.assertAlmostEqual(speed(1), 9.8 * (1 - math.exp(-0.5)))", "g = 9.8\n        self.assertAlmostEqual(speed(1), g * (1 - math.exp(-1 / 2)))",
                      "self.assertAlmostEqual(speed(1), G * (1 - math.exp(-t / 2)))", "self.assertEqual(len(speeds), 50)", "self.assertEqual(status, 'ok')", "self.assertGreater(speed(1), 0)",
                      "self.assertAlmostEqual(speed(0), 0.0)\n        self.assertAlmostEqual(speed(1), reference(1))"):
            self.assertEqual(checks.wrong_numbers(written(method("test_t_1_speed", right)), plan), [], right)
        self.assertEqual(checks.wrong_numbers(written(method("test_t_1_speed", "self.assertAlmostEqual(speed(1), 0.31)")), {"cases": [case("T-1")]}), [])  # no formula

    def test_a_rounded_number_another_unit_and_a_count_are_not_wrong(self):
        plan = json.loads(json.dumps(self.PLAN))
        checks.tidy_names("test_plan", plan)
        for right in ("self.assertAlmostEqual(speed(1), 3.9, delta=0.1)", "self.assertAlmostEqual(speed(1), 4, places=0)", "self.assertLess(abs(speed(1) - 3.8), 0.1)", "assert abs(speed(1) - 3.8) < 0.1",
                      "self.assertTrue(math.isclose(speed(1), 3.8, rel_tol=0.05))", "self.assertAlmostEqual(speed_cm(1), 385.6, delta=0.5)", "self.assertEqual(run.steps, 50)", "self.assertAlmostEqual(g(), 9.8)"):
            self.assertEqual(checks.wrong_numbers(written(method("test_t_1_speed", right)), plan), [], right)

    def test_the_plans_number_is_given_only_for_a_test_this_build_wrote(self):
        """A feature numbers its cases from T1 as the module did, and a change in chat may replace the number."""
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            module, plan = Path(folder), {"test_plan": {"cases": [case("T-1", expression="2*3", expected=6.0)]}}
            (module / "tests").mkdir()
            for path, name in (("tests/test_old.py", "test_t_1_old"), ("tests/test_new.py", "test_t_1_new")):
                (module / path).write_text(HEAD + method(name, "pass"), encoding="utf-8")
            events = [SimpleNamespace(type="plan.approved", sequence=1, data={}), SimpleNamespace(type="build.files_written", sequence=2, data={"files": ["tests/test_new.py"]})]
            builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
            builder._change_snapshot = lambda _run: SimpleNamespace(active=False)
            given = lambda: builder._worked_out(SimpleNamespace(events=events), module, plan, {"test_t_1_old", "test_t_1_new"})
            self.assertEqual(given(), "- test_t_1_new: 6.0, worked out from 2*3")
            events.append(SimpleNamespace(type="revision.requested", sequence=3, data={}))
            self.assertEqual(given(), "")


class FirstAnswer(StoppedHelpers):
    MISSING = "tests/test_engine.py"

    def test_the_tests_that_are_missing_are_asked_for_once_and_the_rest_is_kept(self):
        whole = json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        asked = []

        def first(_text):
            return answer({"files": [{**f, "content": f["content"].replace("AC2, T2.", "AC2.")} for f in whole], "notes": "n"})

        class Forgets(Scripted):
            def generate(inner, request):
                if request.metadata.get("key") == "file_set:build" and len(request.messages) > 1:
                    asked.append(request.messages[-1]["content"])
                    return reply({"tests/test_t2.py": HEAD + method("test_t2_covered", "self.assertEqual(2, 1 + 1)")})
                return super().generate(request)

        _, _, run = self.built(Forgets(on_build=first))
        self.assertEqual(len(asked), 1)
        self.assertIn("T2 (test_t2_<what>)", asked[0])
        self.assertNotIn("T5", asked[0])
        files = next(e["data"]["files"] for e in run["events"] if e["type"] == "build.files_written")
        self.assertTrue({"tests/test_t2.py", self.MISSING, "engine/sindy_model.py"} <= set(files))
        self.assertIn("build.completed", self.types(run))

    def test_an_answer_that_stays_without_them_is_built_all_the_same(self):
        whole = json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        bare = lambda _text: answer({"files": [{**f, "content": f["content"].replace("AC2, T2.", "AC2.")} for f in whole], "notes": "n"})
        provider = Scripted(on_build=bare)
        _, _, run = self.built(provider)
        self.assertEqual(provider.builder_calls.count("build"), 2)
        self.assertIn("build.completed", self.types(run))

    def test_a_case_the_tester_cannot_show_is_open_and_gets_its_test(self):
        """`passed` for a case without a test closed the gap by the Tester's word alone."""
        class Trusting(Scripted):
            def generate(inner, request):
                response = super().generate(request)
                if request.metadata.get("key") == "qa_report":
                    data = json.loads(json.dumps(response.structured_output))
                    for result in data["artifact"]["results"]:
                        if result["case_id"] == "T2":
                            result.update(evidence="The suite passed.")
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return response

        whole = json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        provider = Trusting(on_build=lambda _t: answer({"files": [{**f, "content": f["content"].replace("AC2, T2.", "AC2.")} for f in whole], "notes": "n"}))
        provider.handlers["tests"] = lambda _t: reply({"tests/test_t2.py": HEAD + method("test_t2_covered", "self.assertEqual(2, 1 + 1)")})
        _, _, run = self.built(provider)
        self.assertEqual([e["data"]["cases"] for e in run["events"] if e["type"] == "qa.gaps"], [["T2"]])
        self.assertEqual([e["data"]["passed"] for e in run["events"] if e["type"] == "qa.gaps_closed"], [True])


class Limits(StoppedHelpers):
    SPEC = {"acceptance_criteria": [{"id": "AC1", "statement": "The error stays below 0.01.", "source": "planner"},
                                    {"id": "AC2", "statement": "The error stays below 0.01.", "source": "user", "quote": "error below 0.01 please"}]}

    def near(self, body, error, name="test_a", spec=None, words="", plan=None):
        source = HEAD + method(name, body)
        return source, limits.near([{"name": name, "where": "test_x.T", "status": "FAIL", "error": "AssertionError: " + error}], {"tests/test_x.py": source}, spec or self.SPEC, plan or {}, words)

    def test_a_guessed_limit_missed_by_a_little_is_found_and_corrected_in_its_place(self):
        source, (miss,) = self.near("self.assertLess(err(100), 0.01)", "np.float64(0.0123) not less than 0.01")
        self.assertIn("self.assertLess(err(100), 0.02)", limits.moved(source, miss, 0.02))
        source, (miss,) = self.near("self.assertGreaterEqual(rate, 0.8, 'rate')", "0.65 not greater than or equal to 0.8 : rate")
        self.assertIn("self.assertGreaterEqual(rate, 0.6, 'rate')", limits.moved(source, miss, 0.6))
        source, (miss,) = self.near("self.assertAlmostEqual(peak(), 2.0, places=6)", "1.9999975 != 2.0 within 6 places (2.5e-06 difference)")
        self.assertIn("self.assertAlmostEqual(peak(), 2.0, delta=5e-06)", limits.moved(source, miss, 5e-6))
        source, (miss,) = self.near("self.assertAlmostEqual(peak(), 2.0, delta=0.1)", "2.3 != 2.0 within 0.1 delta (0.3 difference)")
        self.assertIn("delta=0.4)", limits.moved(source, miss, 0.4))

    def test_a_limit_is_never_moved_past_reason(self):
        source, (miss,) = self.near("self.assertLess(err(100), 0.01)", "0.0123 not less than 0.01")
        for right in (0.005, 0.012, 5, None, True, "0.02", float("inf")):  # tighter, still missed, far off, no number
            self.assertIsNone(limits.moved(source, miss, right), right)

    def test_the_users_number_and_a_clear_defect_are_not_asked_about(self):
        body, error = "self.assertLess(err(100), 0.01)", "0.0123 not less than 0.01"
        self.assertEqual(self.near(body, error, "test_ac2_error")[1], [])
        self.assertEqual(self.near(body, error, words="I want less than 1% error")[1], [])
        for words in ("less than one percent error", "an error under 10^-2", "below 10\u207b\u00b2", "one per cent is fine"):
            self.assertEqual(self.near(body, error, words=words)[1], [], words)
        self.assertEqual(self.near(body, error, "test_ac3_error", {"acceptance_criteria": [{"id": "AC3", "statement": "The error stays below 1%.", "source": "user", "quote": "one percent"}]})[1], [])
        self.assertEqual(len(self.near(body, error, words="two waves in one plot")[1]), 1)
        self.assertEqual(self.near(body, error, "test_t_1_error", plan={"cases": [case("T-1", criterion_ids=["AC2"])]})[1], [])
        self.assertEqual(self.near(body, error, "test_ac1_error", {"acceptance_criteria": [{"id": "AC1", "statement": "below 0.01"}]})[1], [])  # a plan from before `source`
        self.assertEqual(self.near(body, "0.9 not less than 0.01")[1], [])
        self.assertEqual(self.near("self.assertGreater(len(rows), 0)", "0 not greater than 0")[1], [])
        self.assertEqual(self.near("self.assertLess(err(100), 0.05 * scale)", "0.0123 not less than 0.01")[1], [])  # worked out in the test: a repair's work
        self.assertEqual(self.near("self.assertLess(a, 0.01)\n        self.assertLess(b, 0.01)", error)[1], [])

    def test_two_tests_of_one_name_are_left_to_a_repair(self):
        source = HEAD + method("test_a", "self.assertLess(err(1), 0.01)") + "\nclass U(unittest.TestCase):\n" + method("test_a", "self.assertLess(other(1), 0.01)")
        failing = [{"name": "test_a", "where": "test_x.U", "status": "FAIL", "error": "AssertionError: 0.0123 not less than 0.01"}]
        self.assertEqual(limits.near(failing, {"tests/test_x.py": source}, self.SPEC, {}, ""), [])

    def tried(self, verdict, meanwhile=lambda: None):
        asked = []

        class Tester(Scripted):
            def generate(inner, request):
                if request.metadata.get("key") == "limit_judgement":
                    asked.append(request)
                    meanwhile()
                    return answer({"verdicts": [{"test": "test_grid_error", "reason": "The grid has 100 points, so the error is about h.", **verdict}], "criteria": []})
                return super().generate(request)

        whole = json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        tests = {"path": "tests/test_grid.py", "content": HEAD + method("test_grid_error", "measured = 0.0123\n        self.assertLess(measured, 0.01)")}
        provider = Tester(on_build=lambda _t: answer({"files": [*whole, tests], "notes": "n"}),
                          on_repair=lambda _t: reply({"tests/test_grid.py": tests["content"].replace("0.0123", "0.001")}, "computed it better"))
        return provider, asked, self.built(provider)

    def test_the_tester_corrects_the_limit_before_any_repair(self):
        provider, asked, (client, run_id, run) = self.tried({"holds": False, "right_limit": 0.02})
        self.assertEqual(asked[0].metadata["tier"], "strong")
        self.assertIn("Test test_grid_error: it measures 0.0123 and may be no more than 0.01", asked[0].messages[0]["content"])
        self.assertNotIn("repair", provider.builder_calls)
        self.assertIn("assertLess(measured, 0.02)", self.text(client, run_id, "tests/test_grid.py"))
        self.assertTrue(next(e["data"] for e in run["events"] if e["type"] == "build.completed")["checks_passed"])
        self.assertIn("test_grid_error: `self.assertLess(measured, 0.01)` -> `self.assertLess(measured, 0.02)` (approved by the Tester: 0.01 was our guess", run["messages"][-1]["content"])

    def test_what_a_person_wrote_while_the_tester_was_asked_stays(self):
        changed, real = [], build.ModuleBuilder._limits_first

        def first(builder, run_id, module, *rest):
            changed.append(module / "tests" / "test_grid.py")
            return real(builder, run_id, module, *rest)

        def meanwhile():
            changed[-1].write_text(changed[-1].read_text(encoding="utf-8") + "\n# a teammate's line\n", encoding="utf-8")

        with mock.patch.object(build.ModuleBuilder, "_limits_first", first):
            provider, _, (client, run_id, run) = self.tried({"holds": False, "right_limit": 0.02}, meanwhile)
        self.assertEqual(next(e["data"]["corrected"] for e in run["events"] if e["type"] == "limits.checked"), {})
        self.assertFalse([e for e in run["events"] if e["type"] == "build.files_written" and e["data"]["label"].endswith(": limits")])
        self.assertIn("build.completed", self.types(run))

    def test_a_limit_that_can_be_met_goes_to_the_repair_with_the_reason(self):
        provider, asked, (client, run_id, run) = self.tried({"holds": True, "right_limit": None})
        self.assertEqual(len(asked), 1)
        repair = next(r for r in provider.requests if r.metadata.get("key") == "file_set:repair")
        self.assertIn("test_grid_error: the limit can be met. The grid has 100 points", repair.messages[0]["content"])
        self.assertIn("assertLess(measured, 0.01)", self.text(client, run_id, "tests/test_grid.py"))


ENTRY = "from bokeh.io import curdoc\nfrom module_tabs import build_tabs\n\n\ndef build_app():\n    return build_tabs(None, {})\n\n\ncurdoc().add_root(build_app())\n"
TAB = '''from bokeh.models import Button, ColumnDataSource, Span
from bokeh.layouts import column
from bokeh.plotting import figure
from engine.model import heights

BAR = "navy"


def bars_tab_layout(engine, storage):
    source, more = ColumnDataSource(dict(x=[1, 2, 3], top=heights())), ColumnDataSource(dict(x=[], y=[]))
    p = figure(title="Bars", height=300)
    p.vbar(x="x", top="top", width=0.8, source=source, color=BAR, legend_label="count")
    p.add_layout(Span(location=2.0, dimension="width"))
    q = figure(title="Curve", height=300)
    q.line("x", "y", source=more)
    run = Button(label="Run")
    run.on_click(lambda: more.data.update(x=[0, 1, 2], y=[0.0, 1.0, 4.0]))
    return column(p, q, run), {}


TAB = {"title": "Bars", "order": 10}
'''


class SmallModule(unittest.TestCase):
    def module(self, tests=""):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        module = Path(folder.name) / "Small"
        for path, text in {"Small.py": ENTRY, "module_tabs.py": KIT_FILES["module_tabs.py"], "tabs/bars_tab.py": TAB, "tabs/__init__.py": '"""Tabs."""\n', "engine/__init__.py": '"""Engine."""\n',
                           "engine/model.py": "def heights():\n    return [1.0, 3.0, 2.0]\n", "tests/test_app.py": HEAD.replace("import math", "from Small import build_app") + tests}.items():
            (module / path).parent.mkdir(parents=True, exist_ok=True)
            (module / path).write_text(text, encoding="utf-8")
        return module


class AnotherTab(SmallModule):
    TITLES = "titles = [p.title for p in build_app().tabs]\n        "
    COUNTS = {"test_count": "self.assertEqual(len(build_app().tabs), 1)", "test_list": TITLES + "self.assertEqual(titles, ['Bars'])", "test_last": TITLES + "self.assertEqual(titles[-1], 'Bars')",
              "test_plain": TITLES + "assert len(titles) == 1"}

    def tried(self, tests, paths=("tests/test_app.py",)):
        records = [{"name": name, "where": "test_app.T", "status": "ok"} for name in tests]
        return check_results.another_tab(self.module("".join(method(name, body) for name, body in tests.items())), records, set(paths))

    def test_every_way_to_speak_of_the_whole_module_fails_with_one_more_tab(self):
        found = self.tried({**self.COUNTS, "test_own": self.TITLES + "self.assertIn('Bars', titles)"})
        self.assertEqual({t["name"] for t in found["tests"]}, set(self.COUNTS))
        self.assertIn("FAIL: test_count", found["output"])

    def test_a_test_of_its_own_part_and_an_older_one_are_left_alone(self):
        own = {"test_own": self.TITLES + "self.assertIn('Bars', titles)\n        self.assertGreaterEqual(len(titles), 1)", "test_order": self.TITLES + "self.assertEqual(titles[0], 'Bars')"}
        self.assertEqual(self.tried(own), {})
        self.assertEqual(self.tried(self.COUNTS, ("tests/test_other.py",)), {})  # not written by this work

    def test_a_list_made_in_setup_is_seen_and_what_every_tab_has_or_the_copy_breaks_is_not(self):
        tests = {"test_names": "self.assertEqual(self.names, ['Bars'])", "test_each": "for tab in build_app().tabs:\n            self.assertTrue(list(tab.child.select({'type': Plot})) and list(tab.child.select({'type': Button})))",
                 "test_place": "self.assertEqual(bool(build_app().tabs), 'foundry-tab-' not in os.getcwd())"}
        setup = "    def setUp(self):\n        self.names = [tab.title for tab in build_app().tabs]\n\n"
        module = self.module(setup + "".join(method(name, body) for name, body in tests.items()))
        path = module / "tests" / "test_app.py"
        path.write_text("import os\nfrom bokeh.models import Button, Plot\n" + path.read_text(encoding="utf-8"), encoding="utf-8")
        found = check_results.another_tab(module, [{"name": name, "where": "test_app.T", "status": "ok"} for name in tests], {"tests/test_app.py"})
        self.assertEqual([t["name"] for t in found["tests"]], ["test_names"])

    def corrected(self, on_repair):
        """`_with_another_tab` with a scripted repair round."""
        module, events = self.module(method("test_count", self.COUNTS["test_count"])), []
        run = SimpleNamespace(events=[SimpleNamespace(type="build.files_written", sequence=1, data={"files": ["tests/test_app.py"]})], stage=None)
        builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
        builder.store = SimpleNamespace(get=lambda _id: run)
        builder._emit = lambda _id, kind, data: events.append((kind, data))
        builder._step_snapshot = lambda _run: mock.Mock()
        builder._restore = mock.Mock()
        builder._check_and_repair = mock.Mock(side_effect=on_repair)
        before = {"passed": True, "output": "", "tests": [{"name": "test_count", "where": "test_app.T", "status": "ok"}]}
        return builder, before, builder._with_another_tab("r", module, {}, before, "build"), dict(events)

    def test_the_builder_corrects_it_or_the_work_stands_with_a_note(self):
        good = {"passed": True, "output": "", "tests": [{"name": "test_count", "where": "test_app.T", "status": "ok"}]}

        def fixed(_run_id, module, *_rest, **_more):
            path = module / "tests" / "test_app.py"
            path.write_text(path.read_text(encoding="utf-8").replace("assertEqual(len(build_app().tabs), 1)", "assertGreaterEqual(len(build_app().tabs), 1)"), encoding="utf-8")
            return good, {"files": [{"path": "tests/test_app.py", "content": "x"}]}

        builder, _, (result, files), events = self.corrected(fixed)
        self.assertIs(result, good)
        self.assertEqual([f["path"] for f in files], ["tests/test_app.py"])
        self.assertIn("one more tab", builder._check_and_repair.call_args.kwargs["hint"])
        nothing_done = lambda *a, **k: (good, {"files": []})  # the module's own tests pass as before: that shows nothing
        for failure in (lambda *a, **k: ({**good, "passed": False}, {"files": []}), nothing_done, RuntimeError("the budget is spent")):
            builder, before, (result, files), events = self.corrected(failure)
            self.assertIs(result, before)  # what would have been handed over still is
            builder._restore.assert_called_once()
            self.assertEqual((files, events["tests.whole_module"]), ([], {"tests": ["test_count"], "left": True, "tried": not isinstance(failure, Exception)}))  # a try that could not be made is made again


class DrawnNumbers(SmallModule):
    def changes(self, path, old, new):
        module = self.module()
        source = (module / path).read_text()
        self.assertIn(old, source)
        look = build.ModuleBuilder._read_drawn(module)
        return [c["plotted"] for c in build.ModuleBuilder._numbers_moved(module, {"files": [{"path": path, "content": source.replace(old, new)}]}, look)]

    def test_numbers_changed_in_any_way_are_seen(self):
        """0.6 on every bar, a constant for the result, another reference line: only `source.data = dict(...)` was seen in the source."""
        bars, curve = "count.top in the plot 'Bars' of the tab Bars, as it opens", "Line.y in the plot 'Curve' of the tab Bars, after 'Run'"
        ways = {("tabs/bars_tab.py", "top=heights()", "top=[v + 0.6 for v in heights()]"): bars,
                ("engine/model.py", "[1.0, 3.0, 2.0]", "[1.6, 3.6, 2.6]"): bars,
                ("tabs/bars_tab.py", "location=2.0", "location=2.5"): "width line.location in the plot 'Bars' of the tab Bars, as it opens",
                ("tabs/bars_tab.py", "y=[0.0, 1.0, 4.0]", "y=[1.0, 1.0, 1.0]"): curve}
        for way, expected in ways.items():
            self.assertIn(expected, self.changes(*way), way)

    def test_a_change_of_the_look_alone_is_none(self):
        for old, new in (('BAR = "navy"', 'BAR = "teal"'), ('title="Bars"', 'title="How many of each"'), ("width=0.8", "width=0.5"), ("x=[1, 2, 3], top=heights()", "x=[3, 2, 1], top=heights()[::-1]"),
                         ('    q = figure(', '    p.line([1, 2, 3], [1, 2, 3], legend_label="a guide")\n    q = figure(')):
            self.assertEqual(self.changes("tabs/bars_tab.py", old, new), [], new)

    def test_a_guide_drawn_first_a_new_name_and_a_moved_label_are_none(self):
        guide = [["Line", {"x": [0.0, 1.0], "y": [0.0, 1.0]}], ["now called so", {"x": [1.0, 2.0], "y": [3.0, 4.0]}]]
        plot = lambda series: {"T, as it opens": [{"title": "P", "series": series}]}
        self.assertEqual(drawn.moved_numbers([plot([["Line", {"x": [1.0, 2.0], "y": [3.0, 4.0]}]])] * 2, plot(guide)), [])
        module = self.module()
        path = module / "tabs" / "bars_tab.py"
        path.write_text(TAB.replace("    q = figure(", '    p.text([1], [2.0], text=["the highest"])\n    q = figure('), encoding="utf-8")
        look = build.ModuleBuilder._read_drawn(module)
        fix = {"files": [{"path": "tabs/bars_tab.py", "content": path.read_text(encoding="utf-8").replace("[2.0]", "[2.8]")}]}
        self.assertEqual(build.ModuleBuilder._numbers_moved(module, fix, look), [])
        self.assertEqual([len(look.found), all(look.found)], [2, True])

    def test_numbers_that_change_by_themselves_and_empty_plots_are_none(self):
        plot = lambda *values: {"T, as it opens": [{"title": "P", "series": [["s", {"y": list(values)}]]}]}
        self.assertEqual(drawn.moved_numbers([plot(1.0, 2.0), plot(1.0, 2.5)], plot(1.0, 3.0)), [])  # no seed
        self.assertEqual(drawn.moved_numbers([plot(), plot()], plot(1.0)), [])  # it was missing
        self.assertEqual(drawn.moved_numbers([plot(1.0), plot(1.0)], {}), [])  # does not open: the checks say so
        self.assertEqual(drawn.moved_numbers([{}, {}], plot(1.0)), [])
        found, = drawn.moved_numbers([plot(1.0, 2.0)] * 2, plot(1.0, 2.1))
        self.assertEqual((found["before"], found["after"]), ("2 number(s), from the smallest to the largest: 1, 2", "2 number(s), from the smallest to the largest: 1, 2.1"))

    def test_the_tester_rules_on_it_with_the_numbers_and_the_code(self):
        module, asked = self.module(), []

        def generate(request):
            asked.append(request.messages[0]["content"])
            return answer({"allowed": False, "reason": "The bars are counts."})

        builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
        builder.w = SimpleNamespace(providers={"fake": SimpleNamespace(generate=generate)}, _provider_id=lambda run: "fake", _emit=lambda *_: None)
        builder.store = SimpleNamespace(get=lambda _id: SimpleNamespace(project_id="p"))
        fix = lambda old, new: {"files": [{"path": "tabs/bars_tab.py", "content": TAB.replace(old, new)}]}
        self.assertEqual(builder._judge_drawn("r", module, {}, fix("top=heights()", "top=[v + 0.6 for v in heights()]"), "- small", builder._read_drawn(module)), "The bars are counts.")
        self.assertIn("BEFORE: 3 number(s), from the smallest to the largest: 1, 2, 3\nAFTER: 3 number(s), from the smallest to the largest: 1.6, 2.6, 3.6", asked[0])
        self.assertIn("+    source, more = ColumnDataSource(dict(x=[1, 2, 3], top=[v + 0.6", asked[0])
        self.assertEqual(builder._judge_drawn("r", module, {}, fix("navy", "teal"), "- small", builder._read_drawn(module)), "")
        self.assertEqual(len(asked), 1)


if __name__ == "__main__":
    unittest.main()
