"""A plot nobody can read well is listed, and is no reason to leave the rest of the work unlooked at or to pay for it again and again.

Each case was reproduced on the platform before it was mended (review of the first round of checks, 2026-12-29)."""

import unittest
from pathlib import Path

from module_platform import build, delivery
from module_platform.artifacts import tests_of_cases
from module_platform.check_results import works
from module_platform.domain import RunRecord
from module_platform.reports import clipped, shortened
from test_build_ends import Agents, answers
from test_stopped_runs import StoppedHelpers

APP = '''from bokeh.io import curdoc
from module_tabs import build_tabs


def build_app():
    return build_tabs(None, {})


curdoc().add_root(build_app())
'''
TITLES = ', x_axis_label="t (s)", y_axis_label="x (m)"'
TAB = '''from bokeh.layouts import column
from bokeh.models import Button, ColumnDataSource
from bokeh.plotting import figure

TAB = {"title": "NAME", "order": ORDER}


def LOWER_tab_layout(engine, storage):
    source = ColumnDataSource(dict(x=[0, 1, 2], y=[0.0, 1.0, 4.0]))
    p = figure(title="NAME", height=300TITLES)
    p.line("x", "y", source=source)

    def run():
        source.data = dict(x=[0, 1, 2], y=[0.0, 1.0, 4.0])
    button = Button(label="Run NAME")
    button.on_click(run)
    return column(button, p, sizing_mode="stretch_width"), {"run": run}
'''
SMOKE = '''import unittest

from pendulum_sindy import build_app


class Smoke(unittest.TestCase):
    def test_t5_tabs(self):
        self.assertCHECK
'''


def tab(name: str, order: int, titles: str = TITLES) -> str:
    return TAB.replace("LOWER", name.lower()).replace("NAME", name).replace("ORDER", str(order)).replace("TITLES", titles)


class Team(Agents):
    """`scripts`: {key: function of the request, giving an artifact}; a Builder key without one changes nothing."""

    def __init__(self, titles=TITLES, check='IsNotNone(build_app())', scripts=None, **more):
        super().__init__(spoil=lambda files: self.put(files, titles, check), **more)
        self.scripts = scripts or {}

    @staticmethod
    def put(files, titles, check):
        wanted = {"pendulum_sindy.py": APP, "tests/test_app_smoke.py": SMOKE.replace("CHECK", check),
                  **{f"tests/test_{name}.py": f"import unittest\n\n\nclass T(unittest.TestCase):\n    def test_{name}(self):\n        pass\n" for name in ("engine", "ui_contracts")},
                  **{f"tabs/{name.lower()}_tab.py": tab(name, order, titles if name == "Train" else TITLES) for order, name in enumerate(("Train", "Test", "Predict"), 1)}}
        files[:] = [f for f in files if f["path"] not in wanted and not f["path"].startswith("tests/")] + [{"path": path, "content": text} for path, text in wanted.items()]

    def generate(self, request):
        key = request.metadata.get("key") or ""
        if key in self.scripts or (key.startswith("file_set:") and key != "file_set:build"):
            self.requests.append(request)
            return answers(self.scripts.get(key, lambda _request: {"files": [], "notes": "It is right as it is."})(request))
        return super().generate(request)


class Whole(StoppedHelpers):
    def go(self, team):
        client = self.make_client({"fake": team})
        self.builder = client.application.extensions["module_foundry"]["builder"]
        self.builder.screenshots = lambda _run, _out, _titles: {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {}}
        project = client.post("/api/v1/projects", json={"name": "Hard to read"}).get_json()
        self.module = Path(project["module_dir"])
        _, run = self.project_run(client, project["id"], "Build it")
        return client, run

    def last(self, run, kind):
        return [e["data"] for e in run["events"] if e["type"] == kind][-1]

    def test_the_manager_still_compares_the_work_with_the_request(self):
        team = Team(titles="", missing=[["a Play button"]], scripts={"file_set:finish": lambda _r: {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}], "notes": "Play"}})
        _, run = self.go(team)
        done = self.last(run, "build.completed")
        self.assertEqual(self.last(run, "change.finished")["left"], [])
        self.assertIn("engine/play.py", done["files"])
        self.assertEqual([p["says"][:13] for p in done["open"]], ["No axis title"], done["open"])
        self.assertLessEqual(len(team.asked("file_set:repair")), build.MAX_REPAIRS)  # no diagnosis, no second hunt for an axis title
        self.assertFalse([e for e in run["events"] if e["type"] == "build.diagnosed"])
        text = run["messages"][-1]["content"]
        self.assertIn("every test passes, but a plot or table is hard to read", text)
        self.assertNotIn("look as designed", text)

    def test_what_was_hard_to_read_before_a_change_is_not_repaired_unasked(self):
        team = Team(scripts={"file_set:revision": lambda _r: {"files": [{"path": "engine/speed.py", "content": "V = 1\n"}], "notes": "speed"},
                             "file_set:finish": lambda _r: {"files": [{"path": "engine/show.py", "content": "from engine.speed import V\n"}], "notes": "shown"}})
        client, run = self.go(team)
        (self.module / "tabs" / "test_tab.py").write_text(tab("Test", 2, ""), encoding="utf-8")
        team.missing = [["the speed is on no page"]]
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Add the speed"})
        run = self.wait_settled(client, run["id"])
        done = self.last(run, "revision.completed")
        self.assertEqual(team.asked("file_set:repair"), [])
        self.assertEqual(set(done["files"]) & {"engine/speed.py", "engine/show.py", "tabs/test_tab.py"}, {"engine/speed.py", "engine/show.py"})
        self.assertEqual([p["before"] for p in done["open"]], [True])
        client.post(f"/api/v1/runs/{run['id']}/retry", json={})  # sent back by the person: now it is repaired
        self.wait_settled(client, run["id"])
        self.assertTrue(team.asked("file_set:repair"))

    def test_a_try_that_empties_plots_is_undone(self):
        empty = lambda name, order: tab(name, order).replace("x=[0, 1, 2], y=[0.0, 1.0, 4.0]", "x=[], y=[]")
        state = {}

        def repair(_request):
            if not state.pop("go", None):
                return {"files": [], "notes": "no"}
            return {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}] + [{"path": f"tabs/{n.lower()}_tab.py", "content": empty(n, o)} for o, n in enumerate(("Train", "Test", "Predict"), 1)], "notes": "mended"}
        team = Team(check='Equal(__import__("importlib").util.find_spec("engine.play") is None, False)', scripts={"file_set:repair": repair})
        client, run = self.go(team)
        self.assertEqual(len(self.last(run, "build.completed")["open"]), 1, self.last(run, "build.completed")["open"])
        state["go"] = True
        client.post(f"/api/v1/runs/{run['id']}/retry", json={})
        run = self.wait_settled(client, run["id"])
        self.assertEqual(len(self.last(run, "build.completed")["open"]), 1)
        self.assertEqual(self.last(run, "module.restored")["why"], "this try left more open than before")

    def test_faults_a_failing_test_had_hidden_do_not_undo_its_repair(self):
        state = {}
        team = Team(titles="", check='Equal(__import__("importlib").util.find_spec("engine.play") is None, False)', scripts={
            "file_set:repair": lambda _r: {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}] if state else [], "notes": "mended"}})
        client, run = self.go(team)
        self.assertEqual([p["test"] for p in self.last(run, "build.completed")["open"]], ["test_t5_tabs"])
        state["go"] = True
        client.post(f"/api/v1/runs/{run['id']}/retry", json={})
        run = self.wait_settled(client, run["id"])
        self.assertEqual([p["says"][:13] for p in self.last(run, "build.completed")["open"]], ["No axis title"])
        self.assertTrue((self.module / "engine" / "play.py").is_file())

    def test_a_press_of_fix_these_is_judged_with_all_the_work(self):
        """Live, 2026-12-29: at every press the Project Manager saw only what the press had changed, and asked again for what the build had written."""
        def press(client, run_id, team):
            before = len(team.asked("acceptance"))
            client.post(f"/api/v1/runs/{run_id}/retry", json={})
            self.wait_settled(client, run_id)
            return team.asked("acceptance")[before]
        first = {"files": [{"path": "engine/speed.py", "content": "SPEED_OF_THE_CHANGE = 1\n"}], "notes": "speed"}
        team = Team(titles="", scripts={"file_set:revision": lambda _r: first})
        client, run = self.go(team)
        self.assertIn("def predict_tab_layout", press(client, run["id"], team))
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Add the speed"})
        self.wait_settled(client, run["id"])
        shown = press(client, run["id"], team)
        self.assertTrue("SPEED_OF_THE_CHANGE" in shown and "def predict_tab_layout" not in shown)

    def test_undo_also_takes_back_what_followed_a_try_that_was_put_back(self):
        state = {}
        blank = [{"path": f"tabs/{n.lower()}_tab.py", "content": tab(n, o).replace("x=[0, 1, 2], y=[0.0, 1.0, 4.0]", "x=[], y=[]")} for o, n in enumerate(("Train", "Test", "Predict"), 1)]
        team = Team(scripts={"file_set:revision": lambda _r: {"files": [{"path": "tabs/train_tab.py", "content": tab("Train", 1, "")}], "notes": "changed"},
                             "file_set:repair": lambda _r: {"files": blank if state else [], "notes": "tried"},
                             "file_set:finish": lambda _r: {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}] if state else [], "notes": "Play"}})
        client, run = self.go(team)
        before = {p.relative_to(self.module).as_posix(): p.read_bytes() for p in self.module.rglob("*.py")}
        team.missing = [["a Play button"], ["a Play button"], ["a Play button"], []]
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Add a Play button"})
        self.wait_settled(client, run["id"])
        state["go"] = True
        client.post(f"/api/v1/runs/{run['id']}/retry", json={})
        run = self.wait_settled(client, run["id"])
        self.assertIn("this try left more open than before", [e["data"].get("why") for e in run["events"] if e["type"] == "module.restored"])
        self.assertTrue((self.module / "engine" / "play.py").is_file())
        self.assertEqual(client.post(f"/api/v1/runs/{run['id']}/undo", json={}).status_code, 200)
        self.assertEqual({p.relative_to(self.module).as_posix(): p.read_bytes() for p in self.module.rglob("*.py")}, before)

    def test_a_skipped_planned_test_is_named_beside_it(self):
        team = Team(titles="", check='IsNotNone(build_app())\n\n    @unittest.skip("later")\n    def test_t5_other(self):\n        self.assertTrue(True)')
        _, run = self.go(team)
        self.assertEqual({p["test"] for p in self.last(run, "build.completed")["open"]}, {"", "test_t5_other"})

    def test_what_the_designer_saw_is_not_dropped_for_what_code_measured(self):
        """Live, 2026-12-29: the boundary of a support vector machine was never drawn, the Designer said so twice, and only a narrow plot was handed over as open."""
        issue = {"where": "Train", "problem": "The boundary is not drawn.", "fix": "tabs/train_tab.py: draw it"}
        for answer in ({"verdict": "fix", "issues": [issue]}, None):  # it sees it still, or its last look fails
            looks = []

            def review(_request):
                looks.append(1)
                return answer if len(looks) > 2 else {"verdict": "fix", "issues": [issue]}
            team = Team(scripts={"visual_review": review, "file_set:visual": lambda _r: {"files": [{"path": "engine/play.py", "content": f"STEP = {len(looks)}\n"}], "notes": "tried"}})
            client = self.make_client({"fake": team})
            narrow = {"Train": {"app_width": 1280, "root_width": 1232, "plots": 3, "widest_plot": 294, "past_right_edge": 0}}
            client.application.extensions["module_foundry"]["builder"].screenshots = lambda _run, _out, _titles: {
                "shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": narrow}
            _, run = self.project_run(client, client.post("/api/v1/projects", json={"name": "Boundary"}).get_json()["id"], "Build it")
            says = " ".join(p["says"] for p in self.last(run, "build.completed")["open"])
            self.assertTrue("The boundary is not drawn." in says and "294px" in says, says)

    def test_what_a_fix_for_the_look_added_is_no_longer_missing(self):
        """Live, 2026-12-29: the numbers stood in every cell of a grid, and the closing message said that they were not there."""
        issue = {"verdict": "fix", "issues": [{"where": "Train", "problem": "No numbers.", "fix": "tabs/train_tab.py: write them"}]}
        for after, left in (([], []), (["no numbers in the cells"], ["no numbers in the cells"])):
            seen = []
            team = Team(missing=[["the values are not shown"], ["the values are not shown"], after], scripts={
                "visual_review": lambda _r: seen.append(1) or (issue if len(seen) == 1 else {"verdict": "looks_right", "issues": []}),
                "file_set:finish": lambda _r: {"files": [], "notes": "It is there."},
                "file_set:visual": lambda _r: {"files": [{"path": "engine/play.py", "content": "NUMBERS = 1\n"}], "notes": "added"}})
            _, run = self.go(team)
            self.assertEqual([p["says"] for p in self.last(run, "build.completed").get("open", [])], left)

    def test_what_the_builder_asks_the_person_to_decide_reaches_the_person(self):
        """Live, 2026-12-29: a comparison was made to pass with two different start values, and the note that said so was read by nobody."""
        note = "All tests pass. Caveat: the two runs now differ in start value as well. Please decide whether that is acceptable. Nothing else changed."
        team = Team(check='Equal(__import__("importlib").util.find_spec("engine.play") is None, False)',
                    scripts={"file_set:repair": lambda _r: {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}], "notes": note}})
        _, run = self.go(team)
        says, = [p["says"] for p in self.last(run, "build.completed")["open"]]
        self.assertTrue(says.endswith("Caveat: the two runs now differ in start value as well. Please decide whether that is acceptable."), says)

    def test_a_limit_the_agents_made_up_is_not_worth_more_repairs(self):
        """Live, 2026-12-29: "in 14 of 20 runs" was our own idea; 26 minutes and $0.90 later it passed, by a trick."""
        way = {"title": "A longer training", "means": "It may show the effect.", "do": "Train longer.", "asks_for_less": False}
        said = {"cause": "The effect is too small here.", "at_fault": "design", "fix": "train longer", "files": [], "ways": [way]}
        for goal, goes_on in (("Build it", False), ("Build it; at least 14 of 20 runs must differ", True)):
            team = Team(check="GreaterEqual(3, 14)", scripts={"diagnosis": lambda _r: said, "file_set:repair": lambda _r: {"files": [{"path": "engine/play.py", "content": "STEP = 1\n"}], "notes": "tried"}})
            client = self.make_client({"fake": team})
            client.application.extensions["module_foundry"]["builder"].screenshots = lambda _run, _out, _titles: {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {}}
            _, run = self.project_run(client, client.post("/api/v1/projects", json={"name": "Limits"}).get_json()["id"], goal)
            self.assertEqual("build.continued" in [e["type"] for e in run["events"]], goes_on)
            self.assertEqual(run["recovery"]["actions"][0]["label"], "A longer training")

    def test_the_tester_is_told_what_is_listed(self):
        team = Team(titles="")
        self.go(team)
        asked = team.asked("qa_report")[0]
        self.assertTrue("listed for the user already" in asked and "-> every test passes" in asked)

    def test_a_test_about_the_whole_module_is_paid_for_once_and_explained_once(self):
        team = Team(check='Equal(len(build_app().tabs), 3)', missing=[["a Play button"]] * 9)
        client, run = self.go(team)
        asked = team.asked("file_set:repair")
        self.assertTrue(asked)
        self.assertEqual(asked[0].count("as a teammate adds one, these tests fail"), 1)
        self.assertNotIn("random numbers without a fixed seed", asked[0])
        client.post(f"/api/v1/runs/{run['id']}/retry", json={})
        self.wait_settled(client, run["id"])
        self.assertEqual(len(team.asked("file_set:repair")), len(asked))

    def test_a_defect_is_described_as_one(self):
        wrong = {"id": "D1", "severity": "major", "owner": "builder", "expected": "it is 9.81", "actual": "The default gravity is 981 in the Predict tab"}
        team = Team(defects=[[wrong], [wrong]])  # the first report is asked for again: it names no test
        _, run = self.go(team)
        asked = team.asked("file_set:finish")
        self.assertEqual(len(asked), 1)
        self.assertTrue("the Tester found these mistakes in it" in asked[0] and "not connected yet" not in asked[0])


class Small(unittest.TestCase):
    def test_what_still_works(self):
        from module_platform.layout import CONTROLS_FAIL, DRAWN_FAIL
        fault = {"passed": False, "app": ["No axis title: 'A'"], "output": f"{DRAWN_FAIL}\n- These axes have no title", "tests": [{"name": "test_a", "status": "ok"}]}
        self.assertTrue(works(fault))
        self.assertFalse(works({**fault, "output": f"{CONTROLS_FAIL}\n{fault['output']}"}))
        self.assertFalse(works({**fault, "tests": [{"name": "test_a", "status": "FAIL"}]}))
        self.assertFalse(works({"passed": False, "output": "The app does not open"}))

    def test_an_edit_by_hand_is_not_blamed_for_an_older_plot(self):
        def says(**data):
            run = RunRecord.create("goal")
            run.append_event("build.completed", {"checks_passed": True})
            run.append_event("file.edited", {"path": "engine/a.py", **data})
            return [p["says"] for p in delivery.standing([run])]
        self.assertEqual(says(checks_passed=False, app=["No axis title: 'A'"]), ["No axis title: 'A'"])
        self.assertEqual(says(checks_passed=False), ["The checks fail since engine/a.py was edited by hand."])
        self.assertEqual(says(checks_passed=True), [])

    def test_a_plot_mended_by_hand_is_no_longer_open(self):
        run, point = RunRecord.create("goal"), {"test": "", "says": "No axis title: 'A'", "before": False}
        run.append_event("build.checks", {"app": ["No axis title: 'A'"]})
        run.append_event("build.completed", {"checks_passed": False, "open": [point, {"test": "", "says": "a Play button", "before": False}]})
        self.assertEqual(len(delivery.standing([run])), 2)
        run.append_event("file.edited", {"path": "tabs/a.py", "checks_passed": True})
        self.assertEqual([p["says"] for p in delivery.standing([run])], ["a Play button"])

    def test_a_test_with_a_whole_id_belongs_to_that_case_only(self):
        cases = [{"id": "T-S1"}, {"id": "T-SM1"}, {"id": "B1"}, {"id": "T1"}]
        names = ("test_t_sm1_app_builds", "test_b1_two_sessions", "test_t1_curve")
        self.assertEqual(tests_of_cases(cases, dict.fromkeys(names, "")), {"T-S1": [], "T-SM1": [names[0]], "B1": [names[1]], "T1": [names[2]]})

    def test_a_reader_is_told_where_a_text_was_cut(self):
        self.assertEqual(shortened("abc", 3), "abc")
        self.assertTrue(shortened("abcd", 3).startswith("abc\n[shortened here"))
        self.assertEqual(clipped("the walk tab should read it, and more", 30), "the walk tab should read it ...")

    def test_one_rule_for_which_test_belongs_to_a_case(self):
        known = {"task_spec": {"acceptance_criteria": [{"id": "AC1", "statement": "The slope is right"}]},
                 "test_plan": {"cases": [{"id": "T07", "description": "The slope of the line is right", "criterion_ids": ["AC1"], "layer": "engine"}]}}
        for name in ("test_t07_slope", "test_tc_eng_07_slope"):
            self.assertEqual(tests_of_cases(known["test_plan"]["cases"], {name: ""}), {"T07": [name]})
            output = f"FAIL: {name} (tests.test_a.A.{name})\n"
            failed = [{"name": name, "status": "FAIL", "where": "test_a.A"}]
            self.assertEqual(build.ModuleBuilder.criterion_failures(output, known["task_spec"], known["test_plan"], failed), ["AC1"])
            self.assertEqual(delivery.open_points({name}, {"output": output, "tests": failed}, known, None, set())[0]["says"], "This does not hold yet: The slope of the line is right")


if __name__ == "__main__":
    unittest.main()
