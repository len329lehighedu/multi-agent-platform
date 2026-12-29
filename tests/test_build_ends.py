"""How a build ends: with something to open and a true list of what is open, never stopped or paid for twice over a matter of form.

Each case was reproduced on the platform before it was mended (audit, 2026-12-29)."""

import copy
import json
import unittest
from pathlib import Path

from module_platform import artifacts as checks
from module_platform import board, delivery, usable
from module_platform.domain import RunRecord, RunStage, RunStatus
from module_platform.providers.base import ModelResponse
from test_build import ENGINE, Scripted, reply
from test_planning_fixes import Edited, PlanCase
from test_stopped_runs import StoppedHelpers
from test_workflow import FIXTURE

SCHEMAS = checks.ArtifactSchemas.load(Path(__file__).resolve().parents[1] / "config" / "schemas")
PAGE = "templates/fragment/storyline.html"
FAULT = "The Fit button leaves the message under it empty"


def answers(artifact) -> ModelResponse:
    data = {"message": "Looked.", "question": None, "handoff_summary": "looked", "artifact": artifact}
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


def finding(actual: str, severity: str = "blocker", owner: str = "builder") -> dict:
    return {"id": "D1", "severity": severity, "owner": owner, "expected": "it says how good the fit is", "actual": actual}


class Agents(Scripted):
    """`missing`: what the Project Manager finds missing at each look; `defects`: what the Tester reports at each; `spoil`: changes the first file set."""

    def __init__(self, missing=(), defects=(), spoil=None, **handlers):
        super().__init__(**handlers)
        self.missing, self.defects, self.spoil = list(missing), list(defects), spoil

    def generate(self, request):
        key = request.metadata.get("key")
        if key == "acceptance":
            self.requests.append(request)
            return answers({"missing": self.missing.pop(0) if self.missing else []})
        response = super().generate(request)
        if (key == "qa_report" and self.defects) or (key == "file_set:build" and self.spoil):
            data = copy.deepcopy(response.structured_output)
            if key == "qa_report":
                data["artifact"]["defects"], data["artifact"]["verdict"] = self.defects.pop(0), "needs_repair"
            else:
                self.spoil(data["artifact"]["files"])
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
        return response

    def asked(self, key):
        return [r.messages[0]["content"] for r in self.requests if r.metadata.get("key") == key]


class Form(PlanCase):
    WORDS = {"task_spec": lambda a: a.pop("assumptions"),
             "research_brief": lambda a: (a.pop("risks"), a["method"].pop("rejected"), a["hyperparameters"][0].update(ui_control="Slider")),
             "ui_spec": lambda a: a["tabs"][0]["controls"][0].update(type="dropdown"),
             "design_spec": lambda a: [f.update(role="script" if f["role"] == "entry" else "module") for f in a["files"] if f["role"] in ("entry", "engine")],
             "test_plan": lambda a: (a.pop("not_runnable"), a["cases"][0].update(layer="integration"))}

    def test_other_words_for_the_same_cost_no_second_answer(self):
        provider = Edited(**{name: (lambda data, call, change=change: change(data["artifact"])) for name, change in self.WORDS.items()})
        _, _, run = self.plan(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-1])
        self.assertEqual([e["errors"] for e in self.events(run, "artifact.rejected")], [])
        accepted = {e["name"]: e["artifact"] for e in self.events(run, "artifact.accepted")}
        self.assertEqual(accepted["ui_spec"]["tabs"][0]["controls"][0]["type"], "select")
        self.assertEqual({f["role"] for f in accepted["design_spec"]["files"] if f["path"].startswith("engine/")}, {"engine"})
        self.assertEqual(accepted["test_plan"]["cases"][0]["layer"], "engine")

    def test_a_word_that_may_mean_something_else_is_still_asked_for(self):
        for name, artifact in (("ui_spec", {"tabs": [{"controls": [{"id": "a", "type": "gauge", "label": "A"}]}]}), ("task_spec", {"data": {"source": "real"}}),
                               ("qa_report", {"verdict": "fine"})):
            before = copy.deepcopy(artifact)
            SCHEMAS.settle(name, artifact)
            self.assertIn("must be one of", " ".join(SCHEMAS.validate(name, artifact)))
            self.assertEqual({k: artifact[k] for k in before}, before)

    def test_names_of_tabs_and_results(self):
        ui = {"tabs": [{"id": "Fit-Model"}, {"id": "2D view"}, {"id": "fit_model_2"}, {"id": "Fit Model"}]}
        checks.tidy_names("ui_spec", ui)
        self.assertEqual([t["id"] for t in ui["tabs"]], ["fit_model", "tab_2d_view", "fit_model_2", "Fit Model"])  # two tabs of one name are asked about
        qa = {"results": [{"case_id": "T1", "status": "PASS", "evidence": "ok it is"}, {"case_id": "T2", "status": "not run", "evidence": "none"}], "verdict": "ready_for_review"}
        SCHEMAS.settle("qa_report", qa)
        self.assertEqual((SCHEMAS.validate("qa_report", qa), [r["status"] for r in qa["results"]]), ([], ["passed", "not_run"]))

    def test_good_artifacts_are_left_as_they_are(self):
        steps = json.loads(FIXTURE.read_text())
        found = 0
        for reply_ in (r for replies in steps.values() if isinstance(replies, list) for r in replies if isinstance(r, dict)):
            for name in SCHEMAS.names():
                artifact = reply_.get("artifact")
                if isinstance(artifact, dict) and not SCHEMAS.validate(name, artifact):
                    before, found = copy.deepcopy(artifact), found + 1
                    self.assertEqual((SCHEMAS.settle(name, artifact), checks.tidy_names(name, artifact), artifact), ([], [], before), name)
        self.assertGreater(found, 5)


class FirstFiles(StoppedHelpers):
    def last(self, run, kind):
        return next(e["data"] for e in reversed(run["events"]) if e["type"] == kind)

    def test_a_file_that_is_never_written_is_an_open_point_and_no_dead_end(self):
        def drop(files):
            files[:] = [f for f in files if f["path"] != PAGE] + [{"path": "tools/run.exe", "content": "x"}]
        provider = Agents(spoil=drop)
        provider.handlers["finish"] = lambda _t: reply({}, message="The page needs no such section.")
        client, run_id, run = self.built(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-2:])
        self.assertEqual(provider.builder_calls.count("build"), 2)
        self.assertEqual(provider.builder_calls.count("finish"), 1)
        self.assertIn(PAGE + usable.NOT_WRITTEN, provider.asked("file_set:finish")[0])
        self.assertEqual([p["says"] for p in self.last(run, "build.completed")["open"]], [PAGE + usable.NOT_WRITTEN])

    def test_written_in_the_finishing_step_nothing_is_open(self):
        provider = Agents(spoil=lambda files: files.__setitem__(slice(None), [f for f in files if f["path"] != PAGE]))
        provider.handlers["finish"] = lambda _t: reply({PAGE: "<p>What the module shows.</p>\n"})
        _, _, run = self.built(provider)
        self.assertNotIn("open", self.last(run, "build.completed"))

    def test_without_an_engine_there_is_nothing_to_go_on_with(self):
        provider = Agents(spoil=lambda files: files.__setitem__(slice(None), [f for f in files if not f["path"].startswith("engine/")]))
        _, _, run = self.built(provider)
        self.assertEqual((run["status"], provider.builder_calls.count("build")), ("failed", 6))
        self.assertTrue(run["recovery"]["actions"])

    def test_a_whole_answer_is_accepted_as_before(self):
        provider = Agents()
        _, _, run = self.built(provider)
        done = self.last(run, "build.completed")
        self.assertFalse({"open", "unfinished"} & set(done))
        self.assertEqual(provider.builder_calls.count("build"), 1)
        self.assertNotIn("Tester verdict", run["messages"][-1]["content"])

    def test_what_can_be_written_of_a_rejected_answer(self):
        design = {"files": [{"path": "App.py", "role": "entry"}]}
        files = [{"path": "App.py", "content": "x = 1\n"}, {"path": "engine/a.py", "content": "y = (\n"}, {"path": "../b.py", "content": "z"}, {"path": "c.py", "content": " "}, {"path": "d.py"}, 7]
        found = usable.files({"files": files}, ["file_set.files[4].content: missing", "engine/a.py, line 1: Python cannot read this file"], design, True)
        self.assertEqual(([f["path"] for f in found["files"]], found["unfinished"]), (["App.py", "engine/a.py"], []))
        for nothing in (None, {}, {"files": "x"}, {"files": files[1:]}, {"files": files[:1]}):
            self.assertIsNone(usable.files(nothing, [], design, True))
        self.assertIsNotNone(usable.files({"files": files[:1]}, [], design, False))


class NothingToChange(StoppedHelpers):
    def test_an_empty_answer_is_taken_and_the_manager_looks_where_it_says(self):
        provider = Agents(missing=[["a label on the slider, tabs/train_tab.py"], []])
        provider.handlers["finish"] = lambda _t: reply({}, notes="The label is in tabs/train_tab.py, line 12.")
        _, _, run = self.built(provider)
        self.assertEqual(provider.builder_calls.count("finish"), 1)
        self.assertIn("The label is in tabs/train_tab.py, line 12.", provider.asked("acceptance")[1])
        self.assertNotIn("open", next(e["data"] for e in run["events"] if e["type"] == "build.completed"))

    def test_what_the_manager_still_misses_is_an_open_point(self):
        provider = Agents(missing=[["a Play button"], ["a Play button"]])
        provider.handlers["finish"] = lambda _t: reply({}, message="It is there already.")
        _, _, run = self.built(provider)
        self.assertEqual(provider.builder_calls.count("finish"), 1)
        self.assertEqual([p["says"] for p in run["recovery"]["open"]], ["a Play button"])

    def test_an_empty_repair_costs_one_answer_a_round(self):
        provider = Agents(spoil=lambda files: [f.update(content="def fit_line(xs, ys):\n    return 0.0, 0.0\n") for f in files if f["path"] == ENGINE])
        provider.handlers["repair"] = lambda _t: reply({}, message="The code is right.")
        _, _, run = self.built(provider)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(provider.builder_calls.count("repair"), 6)  # two in each of three tries; each was asked for six times over
        self.assertIn("changed no file", provider.asked("file_set:repair")[1])

    def test_a_look_nobody_mends_stays_open(self):
        provider = Agents()
        provider.handlers["visual"] = lambda _t: reply({}, message="It is wide enough.")
        client = self.make_client({"fake": provider})
        squeezed = {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}
        client.application.extensions["module_foundry"]["builder"].screenshots = lambda run, out_dir, titles: {
            "shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": squeezed}}
        project = client.post("/api/v1/projects", json={"name": "Narrow"}).get_json()
        _, run = self.project_run(client, project["id"], "Build it")
        self.assertEqual(provider.builder_calls.count("visual"), 1)
        self.assertEqual(run["recovery"]["kind"], "open_points")
        self.assertIn("but no fix was made", run["messages"][-1]["content"])

    def test_the_first_build_may_not_be_empty(self):
        provider = Agents(on_build=lambda _t: reply({}, message="It is there already."))
        _, _, run = self.built(provider)
        self.assertEqual(run["status"], "failed")


class BroughtData(StoppedHelpers):
    MINE = "planet,g\nEarth,9.81\nMars,3.72\n"

    def files(self, provider, before=None, late=None):
        client = self.make_client({"replay": provider})
        project = client.post("/api/v1/projects", json={"name": "Data"}).get_json()
        module = Path(project["module_dir"])

        def put(files):
            for path, text in (files or {}).items():
                (module / path).parent.mkdir(parents=True, exist_ok=True)
                (module / path).write_text(text, encoding="utf-8", newline="\n")
        put(before)
        run_id = client.post("/api/v1/runs", json={"goal": "Use my file mine.csv", "project_id": project["id"]}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use my file mine.csv"})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        put(late)
        approved = client.post(f"/api/v1/runs/{run_id}/approve")
        return client, run_id, module, approved, self.wait_settled(client, run_id)

    def change(self, client, run_id, text):
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": text})
        return self.wait_settled(client, run_id)

    def test_what_a_person_brought_is_never_written_over(self):
        table = json.dumps([[1, 2]] * 3000)
        brought = {"data/mine.csv": self.MINE, "data/mine.json": table, "notes.txt": "my notes\n"}
        provider = Agents(spoil=lambda files: files.extend({"path": path, "content": "MADE UP\n1\n"} for path in [*brought, "data/late.csv"]))
        _, _, module, approved, run = self.files(provider, brought, {"data/late.csv": self.MINE})
        self.assertEqual(approved.status_code, 202, approved.get_json())  # a table put there while the plan was made is no module either
        self.assertEqual(run["status"], "ready_for_review")
        for path, text in {**brought, "data/late.csv": self.MINE}.items():
            self.assertEqual((module / path).read_text(encoding="utf-8"), text, path)

    def test_a_folder_with_an_app_is_still_a_module(self):
        _, _, _, approved, _ = self.files(Agents(), late={"Pendulum.py": "from bokeh.io import curdoc\ncurdoc().add_root(None)\n"})
        self.assertEqual(approved.status_code, 400)
        self.assertIn("already has a module", approved.get_json()["error"]["message"])

    def test_later_a_change_may_add_to_it_and_change_it_when_it_is_named(self):
        provider = Agents(spoil=lambda files: files.append({"path": "data/ours.csv", "content": "x\n1\n"}))
        client, run_id, module, _, _ = self.files(provider, {"data/mine.csv": self.MINE})
        mine, ours = module / "data" / "mine.csv", module / "data" / "ours.csv"
        provider.handlers["revision"] = lambda _t: reply({"data/mine.csv": "planet,g\nEarth,1\n", "data/ours.csv": "x\n2\n"})
        run = self.change(client, run_id, "Show gravity in other units")
        self.assertEqual((mine.read_text(), ours.read_text()), (self.MINE, "x\n2\n"))  # the agents' own table is theirs to change
        self.assertIn("I left your own data as it is (data/mine.csv). To change it, edit it under Files, or name the file here.", str(run["messages"]))
        provider.handlers["revision"] = lambda _t: reply({"data/mine.csv": "planet,g\nEarth,1\n"})
        run = self.change(client, run_id, "Show gravity in other units")
        self.assertEqual((mine.read_text(), run["status"]), (self.MINE, "ready_for_review"))
        self.assertEqual(provider.builder_calls.count("revision"), 2)
        more = self.MINE + "Jupiter,24.79\n"
        provider.handlers["revision"] = lambda _t: reply({"data/mine.csv": more})
        self.change(client, run_id, "Add Jupiter")
        self.assertEqual(mine.read_text(), more)
        provider.handlers["revision"] = lambda _t: reply({"data/mine.csv": self.MINE})
        self.change(client, run_id, "Take Jupiter out of mine.csv")
        self.assertEqual(mine.read_text(), self.MINE)


class TestersFindings(StoppedHelpers):
    def last(self, run, kind):
        return next(e["data"] for e in reversed(run["events"]) if e["type"] == kind)

    def test_a_defect_goes_to_the_builder_once_and_is_gone(self):
        provider = Agents(defects=[[finding(FAULT)], []])
        provider.handlers["finish"] = lambda _t: reply({"engine/message.py": "TEXT = 'R2'\n"})
        _, _, run = self.built(provider)
        self.assertIn(FAULT, provider.asked("file_set:finish")[0])
        self.assertEqual(provider.builder_calls.count("finish"), 1)
        self.assertEqual(sum(r.metadata.get("key") == "qa_report" for r in provider.requests), 2)
        self.assertNotIn("open", self.last(run, "build.completed"))

    def test_what_is_left_of_it_is_open_and_the_library_says_so(self):
        for finish in (reply({"engine/message.py": "TEXT = 'R2'\n"}), reply({}, message="I see no fault.")):
            provider = Agents(defects=[[finding(FAULT)], [finding(FAULT)], [finding(FAULT)]])
            provider.handlers["finish"] = lambda _t: finish
            client = self.make_client({"replay": provider})
            project = client.post("/api/v1/projects", json={"name": "Defect"}).get_json()
            _, run = self.project_run(client, project["id"], "Build it")
            self.assertEqual(provider.builder_calls.count("finish"), 1)
            self.assertIn(FAULT, self.last(run, "build.completed")["open"][0]["says"])
            self.assertEqual(run["recovery"]["kind"], "open_points")
            shown = client.get(f"/api/v1/projects/{project['id']}").get_json()
            self.assertEqual((shown["reason"], shown["open_points"]), ("Ready to open; 1 thing to look at", 1))
            self.assertNotIn("needs repair", run["messages"][-1]["content"])

    def test_remarks_about_tests_small_ones_and_other_agents_cost_nothing(self):
        for defect in (finding("No test is named after T01 to T31"), finding("The legend is long", "minor"), finding("The source is missing", owner="researcher")):
            provider = Agents(defects=[[defect]])
            _, _, run = self.built(provider)
            self.assertNotIn("finish", provider.builder_calls, defect)
            self.assertNotIn("open", self.last(run, "build.completed"), defect)

    def test_what_the_designer_noted_is_not_reported_again(self):
        issue = {"where": "tab Orders", "problem": "Only the zero-order line is drawn; first- and second-order legend entries have no line.", "fix": "x"}
        looked = [("plan.approved", {}), ("visual.captured", {}), ("visual.reviewed", {"issues": [issue]}), ("visual.reviewed", {"issues": []})]
        run = RunRecord.create("x")
        for kind, data in looked:
            run.append_event(kind, data)
        news = lambda text: [d["actual"] for d in delivery.defects(run, {"defects": [finding(text)]})]
        for old in ("The first- and second-order entries of the legend have no line; only zero-order is drawn", "In the browser the bars stand at 0", "Two tests are missing",
                    "The traceback 'Load the data first' is printed during a test", "The layout at the two widths was not checked"):
            self.assertEqual(news(old), [], old)
        for new in (FAULT, "The predicted yield is negative at 700 K", "The overdamped case is missing", "A raw traceback stands under the plot",
                    "A negative mass is not checked and gives a complex period"):
            self.assertEqual(news(new), [new])
        run.events[1:] = []
        self.assertTrue(news("In the browser the bars stand at 0"))  # nobody has looked at the page: the Tester's word is all there is


class OpenPoints(StoppedHelpers):
    def test_a_part_that_is_not_connected_can_be_sent_back(self):
        play = "the Play button starts nothing, tabs/train_tab.py"
        provider = Agents(missing=[[play]] * 3)
        provider.handlers["finish"] = lambda _t: reply({"engine/play.py": "STEP = 1\n"})
        client, run_id, run = self.built(provider)
        self.assertEqual([p["says"] for p in run["recovery"]["open"]], [play])
        self.assertIn("Not right yet:\n- " + play, run["messages"][-1]["content"])
        self.assertEqual(run["messages"][-1]["content"].count(play), 1)
        provider.requests = []
        provider.handlers["finish"] = lambda _t: reply({"engine/play.py": "STEP = 2\n"})
        run = self.keep_going(client, run_id)
        self.assertIn(play, provider.asked("file_set:finish")[0])  # the person sent it back: it reaches the Builder whatever the next look says
        self.assertIsNone(run["recovery"])

    def test_with_a_failing_check_it_is_listed_too(self):
        def half(_text):
            answer = reply({ENGINE: "def fit_line(xs, ys):\n    return 0.0, 0.0\n"})
            answer.structured_output["artifact"]["unfinished"] = ["tabs/other_tab.py has to store the series"]
            return answer
        provider = Agents(on_revision=half)
        client, run_id, _ = self.built(provider)
        provider.handlers["repair"] = lambda _t: reply({"engine/other.py": "x = 1\n"})
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Show the series"})
        run = self.wait_settled(client, run_id)
        says = [p["says"] for p in run["recovery"]["open"]]
        self.assertGreater(len(says), 1)
        self.assertIn("tabs/other_tab.py has to store the series", says)


class Library(unittest.TestCase):
    def reason(self, *events):
        run = RunRecord.create("x")
        for kind, data in events:
            run.append_event(kind, data)
        run.status, run.stage = RunStatus.READY_FOR_REVIEW, RunStage.REVIEW
        return board.column_of(run)[1]

    def test_ready_is_only_said_of_what_is_in_the_module(self):
        point = {"open": [{"test": "t", "says": "s", "before": False}]}
        failing, good = ("build.completed", point), ("build.completed", {})
        ask = lambda n: ("revision.requested", {"number": n})
        for events in ((failing,), (failing, ask(1), ("revision.failed", {"number": 1, "rolled_back": True})), (failing, ask(1), ("revision.answered", {"number": 1})),
                       (failing, ask(1), ("revision.completed", {"open": [{}, {}]}), ("build.undone", {})), (good, ("file.edited", {"path": "a.py", "checks_passed": False}))):
            self.assertEqual(self.reason(("plan.approved", {}), *events), "Ready to open; 1 thing to look at", events)
        for events in ((good,), (failing, ask(1), ("revision.completed", {})), (failing, ("build.accepted", {})), (good, ask(1), ("revision.completed", point), ("build.undone", {})),
                       (good, ("file.edited", {"path": "a.py", "checks_passed": False}), ("file.edited", {"path": "a.py", "checks_passed": True}))):
            self.assertEqual(self.reason(("plan.approved", {}), *events), "Module built and checked", events)


if __name__ == "__main__":
    unittest.main()
