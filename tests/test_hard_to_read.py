"""A plot nobody can read well is listed, and is no reason to leave the rest of the work unlooked at or to pay for it again and again.

Each case was reproduced on the platform before it was mended (review of the first round of checks, 2026-12-29)."""

import unittest
from pathlib import Path

from module_platform import build, delivery
from module_platform.artifacts import tests_of_cases
from module_platform.check_results import works
from module_platform.domain import RunRecord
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
