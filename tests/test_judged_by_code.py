"""What the results of the tests settle is not left to an agent's words (audit, 2026-12-29): the status of a planned case, the verdict, a
corrected number the Tester worked out itself; and what an agent is told so that it need not guess."""

import copy
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import test_loose_ends  # as a module: its own tests must not run again here
from module_platform import artifacts as checks
from module_platform import build, check_results, drawn, test_edits
from module_platform.providers.base import ModelResponse
from test_build import ENGINE, reply
from test_build_ends import FAULT, Agents, finding
from test_checks_fixes import CASE, Module
from test_meaningful_tests import SmallModule, TAB, case, method
from test_stopped_runs import StoppedHelpers

PLAN = {"cases": [case("T1"), case("T2"), case("T3"), case("T4", "browser")], "not_runnable": []}


def report(**statuses):
    return {"results": [{"case_id": name, "status": status, "evidence": "as I read it"} for name, status in statuses.items()], "defects": []}


def record(name, status="ok", **more):
    return {"name": name, "where": "test_x.T", "status": status, **more}


class CasesAndVerdict(unittest.TestCase):
    def settled(self, qa, tests, own=None):
        changed = checks.settle_cases(PLAN, qa, tests, own)
        return changed, {r["case_id"]: r["status"] for r in qa["results"]}

    def test_the_tests_named_after_a_case_decide(self):
        tests = [record("test_t1_a"), record("test_t1_b"), record("test_t2_a"), record("test_t2_b", "FAIL"), record("test_t3", "skipped")]
        for said in ("not_run", "blocked", "failed", "passed"):
            qa = report(T1=said, T2=said, T3="passed", T4="not_run")
            self.assertEqual(self.settled(qa, tests), (True, {"T1": "passed", "T2": "failed", "T3": "not_run", "T4": "not_run"}), said)
        self.assertEqual(qa["results"][1]["evidence"], "test_t2_a: ok, test_t2_b: FAIL")
        self.assertEqual(self.settled(report(T2="failed", T3="not_run", T4="not_run"), tests)[1]["T1"], "passed")  # left out: known all the same
        named = {"results": [{"case_id": "T1", "status": "passed", "evidence": "test_other shows it"}], "defects": []}
        self.assertEqual(self.settled(named, [record("test_other", "ERROR")])[1]["T1"], "failed")

    def test_without_a_test_of_its_own_the_tester_is_heard(self):
        qa = report(T1="blocked", T2="failed", T3="not_run", T4="failed")
        self.assertEqual(self.settled(qa, [record("test_t4_opens")])[1], {"T1": "not_run", "T2": "failed", "T3": "not_run", "T4": "failed"})  # a browser saw T4

    def test_a_right_report_is_left_as_it_is_and_an_older_t1_is_another_case(self):
        qa = report(T1="passed", T2="failed", T3="not_run", T4="passed")
        before = copy.deepcopy(qa)
        self.assertFalse(self.settled(qa, [record("test_t1_a"), record("test_t2_a", "FAIL")])[0])
        self.assertEqual(qa, before)
        self.assertEqual(self.settled(report(T1="not_run", T2="not_run"), [record("test_t1_a"), record("test_t2_a")], own={"test_t2_a"})[1], {"T1": "not_run", "T2": "passed"})


class Reported(Agents):
    """`change`: what the Tester writes instead."""

    def __init__(self, change, **more):
        super().__init__(**more)
        self.change = change

    def generate(self, request):
        response = super().generate(request)
        if request.metadata.get("key") != "qa_report":
            return response
        data = copy.deepcopy(response.structured_output)
        self.change(data)
        return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class WholeBuilds(StoppedHelpers):
    def last(self, run, kind):
        return next(e["data"] for e in reversed(run["events"]) if e["type"] == kind)

    def test_blocked_over_tests_that_passed_is_not_handed_over(self):
        def blocked(data):
            data["message"] = data["handoff_summary"] = "Verdict: blocked, nothing could be verified."
            data["artifact"]["verdict"] = "blocked"
            for entry in data["artifact"]["results"]:
                entry.update(status="blocked", evidence="I could not run it")
        _, _, run = self.built(provider := Reported(blocked))
        done = self.last(run, "build.completed")
        self.assertEqual((done["verdict"], done.get("open")), ("ready_for_review", None))
        accepted = next(e["data"]["artifact"] for e in reversed(run["events"]) if e["type"] == "artifact.accepted" and e["data"]["name"] == "qa_report")
        self.assertEqual({r["case_id"]: r["status"] for r in accepted["results"]}["T2"], "passed")
        self.assertNotIn("artifact.rejected", self.types(run))
        self.assertNotIn("tests", provider.builder_calls)  # the tests are there: nobody is asked to write them
        self.assertNotRegex(" ".join(m["content"] for m in run["messages"][-2:]), r"(?i)blocked|verdict")
        self.assertNotIn("Verdict", str([e["data"].get("summary") for e in run["events"] if e["type"] == "artifact.accepted" and e["data"]["name"] == "qa_report"]))
        self.assertNotIn("verdict", next(r for r in provider.requests if r.metadata.get("key") == "qa_report").system_prompt.lower().split("qa_report with these fields")[1])

    def test_what_the_tester_saw_fail_is_an_open_point_and_starts_no_repair(self):
        def failed(data):
            data["message"] = "All good, ready for review."
            next(r for r in data["artifact"]["results"] if r["case_id"] == "T8").update(status="failed", evidence="The words under the slider name another unit")
        _, _, run = self.built(provider := Reported(failed))
        done = self.last(run, "build.completed")
        self.assertIn("name another unit", done["open"][0]["says"])
        self.assertNotIn("All good", str(run["messages"]))
        self.assertEqual((done["verdict"], len(done["open"]), provider.builder_calls.count("finish")), ("needs_repair", 1, 0))

    def test_a_case_that_failed_only_for_want_of_a_test_was_not_run(self):
        def failed(data):
            next(r for r in data["artifact"]["results"] if r["case_id"] == "T8").update(status="failed", evidence="No test covers this case")
        _, _, run = self.built(Reported(failed))
        self.assertEqual((self.last(run, "build.completed")["verdict"], "open" in self.last(run, "build.completed")), ("ready_for_review", False))

    def test_a_defect_of_another_agent_is_listed_and_the_builder_is_not_asked(self):
        _, _, run = self.built(provider := Agents(defects=[[finding(FAULT, owner="researcher")]]))
        self.assertNotIn("finish", provider.builder_calls)
        self.assertIn(FAULT, self.last(run, "build.completed")["open"][0]["says"])

    def looks(self, answer):
        provider = Agents()
        provider.handlers["visual"] = answer
        provider.handlers["repair"] = lambda _t: reply({}, message="I see no way.")
        client = self.make_client({"fake": provider})
        squeezed = {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}
        client.application.extensions["module_foundry"]["builder"].screenshots = lambda run, out_dir, titles: {
            "shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [] if (self.module / "engine" / "found.py").exists() else ["Predict"], "layout": {"Simulate": squeezed}}
        project = client.post("/api/v1/projects", json={"name": "Looks"}).get_json()
        self.module = Path(project["module_dir"])
        _, run = self.project_run(client, project["id"], "Build it")
        return provider, run

    def test_one_thing_that_cannot_be_mended_does_not_keep_the_others(self):
        def answer(text):
            listing = text.split("Problems found:\n")[1].split("\n\nRelevant files")[0]
            files = {"engine/found.py": "x = 1\n"} if "Predict" in listing else {}
            return reply({**files, **({ENGINE: "def fit_line(xs, ys):\n    return 0.0, 0.0\n"} if "Simulate" in listing else {})})
        provider, run = self.looks(answer)
        fixed = [e["data"] for e in run["events"] if e["type"] == "visual.fixed"]
        self.assertEqual([f["passed"] for f in fixed[:3]], [False] + [f["files"] == ["engine/found.py"] for f in fixed[1:3]])
        self.assertTrue((self.module / "engine" / "found.py").exists())
        self.assertIn("return slope", (self.module / ENGINE).read_text())
        says = " ".join(p["says"] for p in self.last(run, "build.completed")["open"])
        self.assertIn("Simulate", says)
        self.assertNotIn("Predict", says)
        self.assertLessEqual(provider.builder_calls.count("visual"), 5)


class DrawnAgain(SmallModule):
    TWO = TAB.replace("    return column(p, q, run), {}", "    more_ = Button(label='Double')\n    more_.on_click(lambda: more.data.update(x=[0, 1, 2], y=[0.0, 2.0, 8.0]))\n    return column(p, q, run, more_), {}")

    def test_every_button_of_a_tab_is_pressed(self):
        module = self.module()
        path = module / "tabs" / "bars_tab.py"
        path.write_text(self.TWO, encoding="utf-8")
        look = build.ModuleBuilder._read_drawn(module)
        moved = lambda new: [c["plotted"] for c in build.ModuleBuilder._numbers_moved(module, {"files": [{"path": "tabs/bars_tab.py", "content": new}]}, look)]
        self.assertEqual(moved(self.TWO.replace("8.0", "9.0").replace("4.0]", "5.0]")), [f"Line.y in the plot 'Curve' of the tab Bars, after '{label}'" for label in ("Run", "Double")])
        self.assertEqual(moved(self.TWO.replace("navy", "teal")), [])

    def test_only_what_a_repair_moved_further_is_ruled_on(self):
        module, asked = self.module(), []

        def generate(request):
            asked.append(request.messages[0]["content"])
            data = {"message": "x", "artifact": {"allowed": len(asked) == 1, "reason": "The curve is another one."}}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
        builder.w = SimpleNamespace(providers={"fake": SimpleNamespace(generate=generate)}, _provider_id=lambda run: "fake", _emit=lambda *_: None)
        builder.store = SimpleNamespace(get=lambda _id: SimpleNamespace(project_id="p"))
        path, look = module / "tabs" / "bars_tab.py", builder._read_drawn(module)
        before = module.parent / "originals"
        (before / "tabs").mkdir(parents=True)
        (before / "tabs" / "bars_tab.py").write_text(TAB, encoding="utf-8")
        fix = lambda text: {"files": [{"path": "tabs/bars_tab.py", "content": text}]}
        first = TAB.replace("location=2.0", "location=2.5")
        self.assertEqual(builder._judge_drawn("r", module, {}, fix(first), "- small", look), "")
        path.write_text(first, encoding="utf-8")
        self.assertEqual(builder._judge_drawn("r", module, {}, fix(first), "- small", look, before=before), "")  # ruled on already
        self.assertEqual(len(asked), 1)
        second = first.replace("4.0]", "5.0]")
        path.write_text(second, encoding="utf-8")
        self.assertEqual(builder._judge_drawn("r", module, {}, fix(second), "- small", look, before=before), "The curve is another one.")
        self.assertIn("Line.y in the plot 'Curve'", asked[1])
        self.assertNotIn("plotted column width line", asked[1])
        self.assertIn("+    run.on_click(lambda: more.data.update(x=[0, 1, 2], y=[0.0, 1.0, 5.0]))", asked[1])


class ToldToTheBuilder(Module):
    def test_a_suite_that_takes_long_names_its_own_slow_tests_once(self):
        result = {"passed": True, "duration_ms": 84_000, "tests": [record("test_a", seconds=40.2), record("test_b", seconds=0.1), record("test_theirs", seconds=30)]}
        said = check_results.slow_tests(result, {"test_a", "test_b"})
        self.assertIn("take 84 s", said)
        self.assertIn("test_a (test_x.T) 40 s.", said)
        self.assertNotIn("theirs", said)
        for quiet in ({**result, "duration_ms": 50_000}, {**result, "partial": True}, {**result, "tests": result["tests"][1:]}):
            self.assertEqual(check_results.slow_tests(quiet, {"test_a", "test_b"}), "")
        events = []
        builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
        builder.store = SimpleNamespace(get=lambda _id: SimpleNamespace(events=events))
        builder._work_start, builder._own_tests = lambda run: None, lambda *_: {"test_a"}
        builder._emit = lambda _id, kind, data: events.append(SimpleNamespace(type=kind, data=data, sequence=1))
        self.assertIn("test_a", builder._slow_note("r", Path("."), result))
        self.assertEqual(builder._slow_note("r", Path("."), result), "")

    PAGE = ("from bokeh.layouts import column\nfrom bokeh.models import ColumnDataSource, Div, FileInput, RadioButtonGroup, Slider\nfrom bokeh.plotting import figure\n\n\ndef layout(storage):\n"
            "    source = ColumnDataSource(data=dict(time=[1, 2], height=[3, 4]))\n    plot = figure(title='Path')\n    plot.line('time', 'height', source=source)\n    storage['last_run'] = 1\n"
            "    return column(Slider(title='Launch angle', start=0, end=9, value=4), Div(text='<b>Ready.</b>'), FileInput(title='Your table'), RadioButtonGroup(labels=['Line', 'Dots'], active=1), plot)\n")
    LOOKS = "from bokeh.models import Slider\nfrom tabs.a_tab import layout\n" + CASE + "    def test_angle(self):\n        storage = {}\n        page = layout(storage)\n        "

    def test_a_failing_test_of_a_page_shows_once_what_the_page_holds(self):
        wrong = "next(s for s in page.select({'type': Slider}) if s.title == 'Angle')\n"
        module = self.module(tabs__a_tab=self.PAGE, tests__test_a=self.LOOKS + wrong + "    def test_other(self):\n        self.test_angle()\n")
        result = check_results.run_checks(module)
        for part in ("What the page in test_angle holds:", "- Slider 'Launch angle' = 4", "- Div 'Ready.'", "titled 'Path'", "time (2), height (2)", "- FileInput 'Your table'", "- RadioButtonGroup", "names in the shared storage: last_run"):
            self.assertIn(part, result["page"])
        self.assertEqual(result["page"].count("What the page in"), 1)
        self.assertNotIn("What the page in", result["output"])  # readers of its end must see the failure
        self.assertNotIn("page", build._event(result))
        self.assertNotIn("holds", result["tests"][0])

    def test_nothing_is_said_of_a_page_when_the_tests_pass_or_none_was_opened(self):
        module = self.module(tabs__a_tab=self.PAGE, tests__test_a=self.LOOKS + "self.assertTrue(page)\n", tests__test_b=CASE + "    def test_b(self):\n        self.assertEqual(1, 2)\n")
        self.assertNotIn("page", check_results.run_checks(module))

    def test_a_page_opened_as_a_document_is_listed_too(self):
        module = self.module(tabs__a_tab=self.PAGE, tests__test_a="from bokeh.document import Document\nfrom tabs.a_tab import layout\n" + CASE
                             + "    def setUp(self):\n        self.doc = Document()\n        self.doc.add_root(layout({}))\n    def test_a(self):\n        self.assertEqual(len(self.doc.roots), 2)\n")
        self.assertIn("- Slider 'Launch angle' = 4", check_results.run_checks(module)["page"])

    RANDOM = "import numpy as np\n" + CASE + "    def test_mean(self):\n        rng = np.random.default_rng({seed})\n        self.assertLess(abs(rng.normal({mean}, 1, 100).mean()), 0.2)\n"

    def test_a_failure_by_chance_is_told_from_a_fault(self):
        import numpy as np
        unlucky = next(seed for seed in range(500) if abs(np.random.default_rng(seed).normal(0, 1, 100).mean()) > 0.2)
        failing = [record("test_mean", "FAIL", where="test_a.T", seconds=0.1)]
        said = check_results.other_seeds(self.module(tests__test_a=self.RANDOM.format(seed=unlucky, mean=0)), failing)
        self.assertRegex(said, r"^test_mean: passes with [345] of 5 other seeds")
        result = {"tests": failing}
        module = self.module(tests__test_a=self.RANDOM.format(seed=unlucky, mean=0))
        self.assertIn(said, build.ModuleBuilder._comes_and_goes(module, result))  # the Builder reads it, and the Tester with the change
        self.assertEqual(result["seeds"], said)
        self.assertEqual(check_results.other_seeds(self.module(tests__test_a=self.RANDOM.format(seed=unlucky, mean=3)), failing), "")  # a real fault
        rarely = self.RANDOM.format(seed=unlucky, mean=0).replace("0.2)", "0.03)")  # a limit the method meets now and then
        self.assertRegex(check_results.other_seeds(self.module(tests__test_a=rarely), failing), "passes with [12] of 5 other seeds, so chance alone does not explain it")
        passed_on = "from sklearn.utils import check_random_state\n" + self.RANDOM.format(seed=unlucky, mean=0).replace("        rng", "        check_random_state(check_random_state(None))\n        rng")
        self.assertIn("other seeds, so with this one", check_results.other_seeds(self.module(tests__test_a=passed_on), failing))
        self.assertEqual(check_results.other_seeds(self.module(tests__test_a=CASE + "    def test_mean(self):\n        self.assertEqual(1, 2)\n"), failing), "")


class TheTestersOwnValue(unittest.TestCase):
    TEST = "    def test_rate(self):\n        # by hand\n        self.assertAlmostEqual(rate(2.0, seed=1), 0.5, places=3)\n        self.assertEqual(count([3, 1]), 2)\n"

    def test_the_number_the_tester_gives_itself_is_accepted(self):
        for old, new, right in (("0.5,", "0.6931,", "0.6931"), ("0.5,", "0.6931,", 0.693147), ("0.5,", "0.6931,", "the rate is 0.69 per second"), ("]), 2)", "]), 3)", "3")):
            self.assertTrue(test_edits.as_worked_out(self.TEST, self.TEST.replace(old, new), right), (new, right))

    def test_anything_else_stays_refused(self):
        same = self.TEST.replace("0.5,", "0.6931,")
        for after, right in ((same, "0.5"), (same, "0.81"), (same, "ln 2 = 0.6931"), (same, ""), (same, None), (same.replace("places=3", "places=1"), "0.6931"), (same.replace("seed=1", "seed=2"), "0.6931"),
                             (same.replace("rate(2.0", "rate(3.0"), "0.6931"), (same.replace("]), 2)", "]), 3)"), "0.6931"), (self.TEST.replace("places=3", "places=1"), "1"), (self.TEST, "0.5"),
                             (self.TEST.replace("]), 2)", "]), 5)"), "4"), ("(removed)", "0.6931"), (same.replace("        self.assertEqual(count([3, 1]), 2)\n", ""), "0.6931")):
            self.assertFalse(test_edits.as_worked_out(self.TEST, after, right), (after, right))
        self.assertFalse(test_edits.as_worked_out(self.TEST, self.TEST.replace("0.5,", "0.5003,"), "0.5002"))  # the old one was right as well
        wide = self.TEST.replace("places=3", "delta=0.3")
        self.assertFalse(test_edits.as_worked_out(wide, wide.replace("0.5,", "1.1,"), "0.9"))  # half way to a module that gives 1.3
        self.assertTrue(test_edits.as_worked_out(wide, wide.replace("0.5,", "0.9,"), "0.9"))


class TestersWord(StoppedHelpers):
    def test_a_refused_correction_that_is_the_testers_own_value_is_applied(self):
        client, run_id, run = self.built(Agents())
        builder = client.application.extensions["module_foundry"]["builder"]
        module = builder.module_dir(builder.store.get(run_id))
        path = module / "tests" / "test_rate.py"
        path.write_text(CASE + TheTestersOwnValue.TEST, encoding="utf-8")
        output = {"passed": False, "output": "", "tests": [record("test_rate", "FAIL")]}

        def ruled(new, right):
            data = {"message": "x", "artifact": {"verdicts": [{"tests": ["test_rate"], "fair": False, "correct_value": right, "old_expectation_holds": True, "reason": "No theory."}]}}
            fix = {"files": [{"path": "tests/test_rate.py", "content": path.read_text(encoding="utf-8").replace("0.5,", new)}], "notes": ""}
            with mock.patch.object(builder.w.providers["replay"], "generate", lambda request: ModelResponse(text=json.dumps(data), structured_output=data, usage={})):
                return builder._judge_tests(run_id, module, {}, output, fix)
        self.assertEqual(ruled("0.81,", "0.6931")["unfair"], ["test_rate"])
        self.assertEqual(ruled("0.6931,", "0.6931")["unfair"], [])

    def asked(self, *repairs, errors=("0.4 != 0.5",) * 3):
        builder, events = build.ModuleBuilder.__new__(build.ModuleBuilder), []
        add = lambda kind, **data: events.append(SimpleNamespace(type=kind, sequence=len(events), data=data))
        for error, files in zip(errors, [*repairs, None]):
            add("build.checks", output=f"=\nFAIL: test_rate (test_x.T)\nAssertionError: {error}")
            if files:
                add("build.files_written", files=files)
        builder.store, builder.w, questions = SimpleNamespace(get=lambda _id: SimpleNamespace(events=events)), None, []

        def ask(_w, _run, _from, to, question, evidence, may_correct):
            questions.append((to, question))
            add("team.asked", question=question, **{"from": "builder", "to": to})
            return "The test forgets the factor 2."
        with mock.patch.object(build.colleagues, "ask", ask):
            result = {"tests": [record("test_rate", "FAIL", error=f"AssertionError: {errors[-1]}")], "output": "x"}
            said = [builder._ask_about_test("r", Path("."), result) for _ in range(2)]
        return said, questions

    def test_the_tester_is_asked_once_when_the_code_moves_nothing(self):
        said, questions = self.asked(["engine/a.py"], ["engine/a.py", "tabs/b.py"])
        self.assertIn("The test forgets the factor 2.", said[0])
        self.assertEqual((said[1], [to for to, _ in questions]), ("", ["tester"]))

    def test_in_a_whole_build_they_are_asked_before_the_next_repair(self):
        for quick in (True, False):  # a slow suite runs in parts after a repair and as a whole at the end, which is one result more
            tries = iter(range(99))
            provider = Agents(spoil=lambda files: files.append({"path": "tests/test_sum.py", "content": CASE + "    def test_sum(self):\n        self.assertEqual(1 + 1, 3)\n"}))
            provider.handlers["repair"] = lambda _t: reply({"engine/other.py": f"x = {next(tries)}\n"})
            with mock.patch.object(build, "FULL_AGAIN_MS", 20_000 if quick else 0):
                _, _, run = self.built(provider)
            seen = [e["type"] for e in run["events"] if e["type"] in ("team.asked", "build.diagnosed", "build.files_written")]
            self.assertEqual(seen[:5], ["build.files_written"] * 3 + ["team.asked", "build.diagnosed"], quick)
            self.assertEqual(sum("Only test_sum still" in str(e["data"].get("question")) for e in run["events"]), 1)

    def test_nobody_is_asked_while_something_moves_or_a_test_was_changed(self):
        self.assertEqual(self.asked(["engine/a.py"], ["tests/test_x.py"])[1], [])
        self.assertEqual(self.asked(["engine/a.py"], ["engine/a.py"], errors=("0.1 != 0.5", "0.3 != 0.5", "0.4 != 0.5"))[1], [])
        self.assertEqual(self.asked(["engine/a.py"], errors=("0.4 != 0.5",) * 2)[1], [])


class ATestForTheChange(test_loose_ends.Finishing):
    CODE = {test_loose_ends.NEW: "def show():\n    return 1\n"}

    def test_it_is_asked_for_once_and_joins_the_change(self):
        provider = self.scripted(lambda _t: reply(self.CODE), None)
        provider.handlers["tests"] = lambda _t: reply({"tests/test_extra.py": test_loose_ends.TEST, "tests/test_engine.py": "x = 1\n"})
        _, _, run = self.change(provider)
        asked = next(r for r in provider.requests if r.metadata.get("key") == "file_set:tests").messages[0]["content"]
        self.assertIn("show the whole series", asked)
        self.assertIn("+def show():", asked)
        self.assertEqual(self.data(run, "revision.completed")["files"], [test_loose_ends.NEW, "tests/test_extra.py"])  # an older test file is not written over
        self.assertNotIn("No test was written", run["messages"][-1]["content"])

    def test_one_that_cannot_pass_is_dropped_and_the_change_stands(self):
        provider = self.scripted(lambda _t: reply(self.CODE), None)
        provider.handlers["tests"] = lambda _t: reply({"tests/test_extra.py": test_loose_ends.TEST.replace("assertTrue(True)", "assertTrue(False)")})
        provider.handlers["repair"] = lambda _t: reply({}, message="I see no way.")
        _, _, run = self.change(provider)
        done = self.data(run, "revision.completed")
        self.assertEqual((provider.builder_calls.count("tests"), done["files"], done.get("open")), (1, [test_loose_ends.NEW], None))
        self.assertIn("No test was written", run["messages"][-1]["content"])

    def test_code_that_was_mended_for_it_is_named_as_changed_too(self):
        provider = self.scripted(lambda _t: reply(self.CODE), None)
        provider.handlers["tests"] = lambda _t: reply({"tests/test_extra.py": CASE + "    def test_x(self):\n        from engine.found import x\n        self.assertEqual(x, 1)\n"})
        provider.handlers["repair"] = lambda _t: reply({"engine/found.py": "x = 1\n"})
        _, _, run = self.change(provider)
        self.assertEqual(self.data(run, "revision.completed")["files"], [test_loose_ends.NEW, "engine/found.py", "tests/test_extra.py"])

    def test_words_and_colours_need_no_test(self):
        source = "from bokeh.models import Slider\n\n\ndef tab(plot):\n    plot.line('x', 'y', color='navy', line_width=2)\n    return Slider(title='Angle', start=0, end=9, value=4)\n"
        self.assertTrue(drawn.only_look(source, source.replace("navy", "teal").replace("line_width=2", "line_width=4").replace("Angle", "Launch angle") + "# why\n"))
        for more in ("    plot.title.text_font_size = '16px'\n    return", "    plot.legend.location = 'top_left'\n    return"):
            self.assertTrue(drawn.only_look(source, source.replace("    return", more)))
        self.assertTrue(drawn.only_look(source, source.replace("line_width=2", "line_width=2, line_dash='dashed'").replace("def tab(plot):", 'def tab(plot):\n    """The path."""')))
        for changed in (source.replace("value=4", "value=5"), source.replace("'y'", "'speed'"), source.replace("    return", "    plot.title.text = f'{plot.score}'\n    return")):
            self.assertFalse(drawn.only_look(source, changed))
        for engine in (("fit(x, method='ridge')\n", "fit(x, method='lasso')\n"), ("noise(size=10)\n", "noise(size=1000)\n")):
            self.assertFalse(drawn.only_look(*engine, page=False))
        self.assertFalse(drawn.only_look("", source))
        provider = self.scripted(lambda _t: reply({"tabs/train_tab.py": self.page + "\n# the colours are the user's\n"}), None)
        _, _, run = self.change(provider)
        self.assertNotIn("tests", provider.builder_calls)

    @property
    def page(self):
        steps = json.loads(test_loose_ends.test_build.FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        return next(f["content"] for f in steps if f["path"] == "tabs/train_tab.py")


for name in [n for n in dir(test_loose_ends.Finishing) if n.startswith("test_")]:  # its own tests run in test_loose_ends
    if name not in vars(ATestForTheChange):
        setattr(ATestForTheChange, name, None)


if __name__ == "__main__":
    unittest.main()
