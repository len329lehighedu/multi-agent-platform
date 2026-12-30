"""What agents plan, answer and look at is taken as far as it goes: a slip in the form costs no good work, and what nobody checked is said."""

import json
import os
import shutil
import tempfile
import time
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from module_platform import artifacts, readiness, reports, visual
from module_platform.api import create_app
from module_platform.providers.anthropic_provider import SpendLedger
from module_platform.providers.base import ModelResponse, ProviderError, loads_lenient
from module_platform.workspaces import repeated_rows_note
from test_build import FIXTURE, Scripted, reply
from test_planning_fixes import Edited, PlanCase
from test_skills_and_artifacts import UI
from test_workflow import PROJECT_ROOT, Helpers

BUILD = json.loads(FIXTURE.read_text(encoding="utf-8"))["builder"][1]
EXTRA_TAB = "from bokeh.models import Div\n\n\ndef summary_tab_layout(engine, storage):\n    return Div(text='summary')\n"


def built(**added) -> ModelResponse:
    data = json.loads(json.dumps(BUILD))
    data["artifact"]["files"] += [{"path": path, "content": text} for path, text in added.get("files", {}).items()]
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


def table(folder: str, text: str) -> str:
    (Path(folder) / "data").mkdir(exist_ok=True)
    (Path(folder) / "data" / "table.csv").write_text(text, encoding="utf-8")
    return repeated_rows_note(Path(folder))


class Plans(PlanCase):
    def test_an_unusual_page_is_accepted_at_once_with_a_remark(self):
        def unusual(data, call):
            ui = data["artifact"]
            ui["sections"] = [s for s in ui["sections"] if s["name"] == "questions"]
            ui["tabs"][0]["plots"] = [{**ui["tabs"][0]["plots"][0], "id": f"p{n}", "role": "main"} for n in range(12)]

        provider = Edited(ui_spec=unusual)
        _, _, run = self.plan(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-1])
        self.assertEqual(provider.calls["ui_spec"], 1)
        noted, = [e for e in self.events(run, "artifact.accepted_with_notes") if e["name"] == "ui_spec"]
        self.assertEqual(len(noted["notes"]), 2)
        self.assertIn("has 12 plots", run["messages"][-1]["content"])
        self.assertEqual(artifacts.ui_remarks(UI), [])
        self.assertEqual(artifacts.ui_remarks({**UI, "sections": UI["sections"][:1]}, {"engine/a.py"}), [])  # a feature adds one section

    def test_the_researcher_is_told_which_rows_belong_together(self):
        """Live: a random forest scored 0.80 on a random split and 0.21 on catalysts it had not seen."""
        with tempfile.TemporaryDirectory() as folder:
            rows = [f"cat{n % 20},{'ABC'[n % 3]},{n},{n * 0.5}" for n in range(200)]
            note = table(folder, "catalyst,support,run_id,yield\n" + "\n".join(rows))
            self.assertIn("each of the 20 values of `catalyst` fills 10 rows", note)
            self.assertEqual(note.count("- data/"), 1)
            self.assertIn("`patient_id`", table(folder, "patient_id;dose\n" + "\n".join(f"{n % 12};{n / 7}" for n in range(120))))
            for name in ("PatientID", "subject", "batch_nr"):  # numbers that name something
                self.assertIn(f"`{name}`", table(folder, f"{name},dose\n" + "\n".join(f"{n % 12},{n / 7}" for n in range(120))))
            hours = "\n".join(f"2026-01-{day:02d} {hour:02d}:00,S{station},{day * hour}" for day in range(1, 29) for hour in range(24) for station in range(12))
            self.assertIn("the 12 values of `station`", table(folder, "time,station,flow\n" + hours))
            self.assertEqual(table(folder, "acid,humid\n" + "\n".join(f"{n % 20},{n % 15}" for n in range(300))), "")
            # one row for each name, few classes, numbers that repeat, an empty table
            self.assertEqual(table(folder, "name,species,rooms\n" + "\n".join(f"n{n},{'ab'[n % 2]},{n % 12}" for n in range(200))), "")
            self.assertEqual(table(folder, ""), "")

        client = self.make_client({"replay": (provider := Edited())})
        project = client.post("/api/v1/projects", json={"name": "Yields"}).get_json()
        module = Path(project["module_dir"])
        (module / "data").mkdir(parents=True)
        table(str(module), "catalyst,yield\n" + "\n".join(f"cat{n % 20},{n}" for n in range(200)))
        run_id = client.post("/api/v1/runs", json={"goal": "Predict the yield", "project_id": project["id"]}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Predict the yield"})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use the table"})
            self.wait_settled(client, run_id)
        self.assertIn("Rows that may belong together", provider.prompt("research_brief"))
        self.assertNotIn("Rows that may belong together", provider.prompt("ui_spec"))


class Answers(Helpers):
    def build(self, provider):
        client, run_id, plan = self.run_to_end(provider)
        self.assertEqual(plan["status"], "ready_for_review")
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        return client, run_id, run, Path(run["module_path"] or next(e["data"]["module_path"] for e in run["events"] if e["type"] == "build.completed"))

    def change(self, client, run_id, text="Add a play button"):
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": text})
        return self.wait_settled(client, run_id)

    def test_small_slips_in_json_are_read(self):
        self.assertEqual(loads_lenient('{"message": "m", "artifact": {"notes": "[1, ]", "files": [1, 2,],},}'), {"message": "m", "artifact": {"notes": "[1, ]", "files": [1, 2]}})
        for before in ("I kept {x} as it is. ", "The set {} is empty.\n", 'The default is {"rate": 0.1}, unchanged. '):
            self.assertEqual(loads_lenient(before + '{"message": "m", "artifact": null}'), {"message": "m", "artifact": None}, before)
        self.assertIsNone(loads_lenient('{"message": "m", "artifact": {"files": [{"path": "a.py", "content": "x'))  # cut off: an object inside it is no reply
        self.assertEqual(loads_lenient(r'Set {x}: {"message": "\d", "artifact": null}'), {"message": "\\d", "artifact": None})
        started = time.monotonic()  # half a minute, when every quote inside the last string began the search again
        self.assertIsNone(loads_lenient('{"message": "m", "artifact": {"files": [{"path": "a.py", "content": "' + 'x = {\\"a\\": 1}\\n' * 8000))
        self.assertLess(time.monotonic() - started, 5)

    def test_the_files_of_an_unreadable_answer_are_kept(self):
        """One slip, and the whole module was written and paid for again."""
        text, last = json.dumps(BUILD), BUILD["artifact"]["files"][0]["path"]
        slip = '{"path": "' + last + '", "content": "'
        self.assertIn(slip, text)
        answers = [ModelResponse(text=text.replace(slip, slip + '"'), usage={"output_tokens": 5}),
                   reply({last: BUILD["artifact"]["files"][0]["content"]})]
        provider = Scripted(on_build=lambda content: answers.pop(0))
        _, _, run, module = self.build(provider)
        self.assertEqual(provider.builder_calls.count("build"), 2)
        asked = next(r for r in reversed(provider.requests) if r.metadata.get("key") == "file_set:build").messages[0]["content"]
        self.assertIn(f"these remaining files: {last} (complete", asked)
        self.assertTrue((module / last).is_file())
        self.assertEqual([e for e in run["events"] if e["type"] == "agent.completed" and e["data"]["step"] == "build"][0]["data"]["usage"]["output_tokens"], 5)

    def test_a_bracket_too_many_between_two_files_costs_no_second_answer(self):
        def slipped(content):
            data = {"message": "Done.", "artifact": {"files": [{"path": f"engine/{name}.py", "content": "A = 1\n"} for name in "ab"],
                                                     "delete": ["engine/old.py"], "notes": "two"}}
            return ModelResponse(text=json.dumps(data).replace('}, {"path"', '}}, {"path"'), usage={})

        client, run_id, _, module = self.build(provider := Scripted(on_revision=slipped))
        (module / "engine" / "old.py").write_text("OLD = 1\n", encoding="utf-8")
        self.change(client, run_id, "Split the old file")
        self.assertEqual(provider.builder_calls.count("revision"), 1)
        self.assertEqual([(module / "engine" / f"{name}.py").is_file() for name in ("a", "b", "old")], [True, True, False])

    def test_a_change_of_a_platform_file_alone_is_asked_for_in_the_modules_own_files(self):
        answers = [reply({"templates/base.html": "<html>mine</html>"}), reply({"templates/fragment/storyline.html": "<p>Dark</p>"})]
        client, run_id, _, module = self.build(provider := Scripted(on_revision=lambda content: answers.pop(0)))
        kit = (module / "templates" / "base.html").read_text(encoding="utf-8")
        self.change(client, run_id, "Make the page dark")
        self.assertEqual((module / "templates" / "base.html").read_text(encoding="utf-8"), kit)
        self.assertIn("Dark", (module / "templates" / "fragment" / "storyline.html").read_text(encoding="utf-8"))
        asked = [r for r in provider.requests if r.metadata.get("key") == "file_set:revision"][-1].messages[-1]["content"]
        self.assertIn("templates/base.html is the platform's own file", asked)
        self.assertIn("templates/index.html", asked)

    def test_a_tab_the_plan_does_not_have_is_asked_about_once(self):
        out = reply({}, message="It is in the first tab now.")
        out.structured_output["artifact"]["delete"] = ["tabs/summary_tab.py"]
        for second, kept in ((out, False), (reply({}, message="The user asked for it."), True)):
            answers = [built(files={"tabs/summary_tab.py": EXTRA_TAB}), second]
            provider = Scripted(on_build=lambda content: answers.pop(0))
            _, _, run, module = self.build(provider)
            self.assertFalse(answers)
            self.assertEqual((module / "tabs" / "summary_tab.py").is_file(), kept)
            self.assertEqual("The plan does not have tabs/summary_tab.py" in " ".join(m["content"] for m in run["messages"]), kept)
        design = {"files": [{"path": "tabs/fit_tab.py"}]}
        for path in ("tabs/fit_tab.py", "tabs/old_tab.py", "tabs/helpers.py", "engine/x_tab.py"):
            self.assertEqual(artifacts.unplanned_tabs({"files": [{"path": path}]}, design, {"tabs/old_tab.py"}), [], path)

    def test_a_comparison_that_failed_is_made_again_and_its_absence_is_said(self):
        class Manager(Scripted):
            answers = []

            def generate(inner, request):
                if request.metadata.get("key") != "acceptance":
                    return super().generate(request)
                inner.requests.append(request)
                said = inner.answers.pop(0)
                if isinstance(said, Exception):
                    raise said
                return ModelResponse(text=said, usage={"output_tokens": 1})

        good, unread, busy = '{"message": "ok", "artifact": {"missing": []}}', "All there.", ProviderError("no text")
        provider = Manager(on_revision=lambda content: reply({"tabs/extra.py": f"play = {len(provider.requests)}\n"}))
        client = self.make_client({"fake": provider})
        provider.answers = [good]
        run_id = self.start(client)
        self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
        self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.assertNotIn("Nobody has compared", self.wait_settled(client, run_id)["messages"][-1]["content"])
        provider.answers = ['{"message": "One gap", "artifact": {"missing": "The legend is not there"}}', good]
        self.change(client, run_id)
        self.assertIn("The legend is not there", [r for r in provider.requests if r.metadata.get("key", "").startswith("file_set")][-1].messages[0]["content"])
        for answers, said in (([unread, good], False), ([busy, unread], True), ([ProviderError("API budget reached: x")], True)):
            provider.answers = list(answers)
            run = self.change(client, run_id)
            self.assertEqual("Nobody has compared the result with your request" in run["messages"][-1]["content"], said, answers)
            self.assertEqual(provider.answers, [])


# A stand-in for Playwright whose second tab never finishes loading.
SLOW = """
import time
from contextlib import contextmanager
from unittest.mock import MagicMock

@contextmanager
def sync_playwright():
    p, shots = MagicMock(), []
    page = p.chromium.launch.return_value.new_page.return_value
    app = page.locator.return_value
    app.count.return_value = 1
    app.locator.return_value.count.return_value = 1
    app.locator.return_value.filter.return_value.count.return_value = 1
    app.locator.return_value.all.return_value = []
    page.evaluate.side_effect = lambda *_: {"plots": 1}
    app.screenshot.side_effect = lambda **_: shots.append(1) or (len(shots) > SEEN and time.sleep(60))
    yield p
"""


class Looking(unittest.TestCase):
    def capture(self, titles, seen, **patches):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            package = Path(folder) / "playwright"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "sync_api.py").write_text(SLOW.replace("SEEN", str(seen)), encoding="utf-8")
            with patch.dict(os.environ, {"PYTHONPATH": folder}), patch.multiple(visual, **{"TIMEOUT": 60, **patches}):
                return visual.capture("http://localhost:1/", Path(folder) / "screens", titles)

    def test_finished_pictures_are_used_when_the_time_is_over(self):
        found = self.capture(["Fit", "Test", "Predict"], 1, TIMEOUT=6)
        self.assertEqual([shot["name"] for shot in found.get("shots", [])], ["page", "tab Fit"], found)
        self.assertEqual((found["not_seen"], found["missing_tabs"]), (["Test", "Predict"], []))
        self.assertIn("took longer", self.capture(["Fit"], 0, TIMEOUT=4)["error"])  # nothing was finished
        with patch.dict(globals(), {"SLOW": SLOW.replace("time.sleep(60)", "1 / 0")}):  # the browser falls over instead
            self.assertEqual(self.capture(["Fit", "Test"], 1)["not_seen"], ["Test"])
            self.assertIn("ZeroDivisionError", self.capture(["Fit"], 0)["error"])

    def test_tabs_beyond_the_limit_are_named_and_others_are_not(self):
        self.assertEqual(self.capture(["A", "B", "C"], 9, MAX_TABS=2)["not_seen"], ["C"])
        self.assertNotIn("not_seen", self.capture(["A", "B"], 9))

    def test_a_server_lost_twice_is_no_fault_of_the_module(self):
        lost = {"shots": [], "console_errors": ["WebSocket connection to 'ws://127.0.0.1:5/a/ws' failed: net::ERR_CONNECTION_RESET"], "app_rendered": True, "missing_tabs": []}
        fine = {**lost, "console_errors": ["Access to https://cdn.example.org/x.js failed: net::ERR_CONNECTION_REFUSED"]}
        self.assertTrue(visual.lost_server(lost))
        self.assertTrue(visual.lost_server({**lost, "console_errors": ["failed to load http://127.0.0.1:5/static/js/bokeh.min.js?v=1"]}))  # gone while the page opened
        self.assertFalse(visual.lost_server(fine))
        previews = SimpleNamespace(hold=lambda _id: nullcontext(), start=lambda *_: {"state": "running", "url": "http://127.0.0.1:5/"})
        for looks, error in (([lost, lost], True), ([lost, fine], False)):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder, patch.object(visual, "available", return_value=True), patch.object(visual, "capture", side_effect=list(looks)):
                app = create_app(PROJECT_ROOT, Path(folder), providers={"fake": Scripted()}, previews=previews).extensions["module_foundry"]
                project = app["orchestrator"].create_project("Dots", "me")
                found = app["builder"].screenshots(SimpleNamespace(project_id=project.id), Path(folder), [])
            self.assertEqual("error" in found, error, found)

    def test_the_closing_message_names_what_nobody_saw(self):
        from module_platform.build import ModuleBuilder
        event = lambda number, kind, **data: SimpleNamespace(sequence=number, type=kind, data=data)

        def said(*events, change=False):
            run = SimpleNamespace(events=[event(1, "plan.approved"), *events])
            return ModuleBuilder._nobody_looked(SimpleNamespace(store=SimpleNamespace(get=lambda _id: run)), "r", change)

        self.assertIn("open them once yourself: Test, Predict", said(event(2, "visual.captured", not_seen=["Test", "Predict"])))
        self.assertIn("could not be opened in a browser here (too slow)", said(event(2, "visual.skipped", reason="too slow"), change=True))
        self.assertEqual(said(event(2, "visual.captured", not_seen=["Test"]), event(3, "visual.captured")), "")


class BeforeGoingOn(Helpers):
    def test_an_update_on_disk_is_told_until_the_restart(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            for part in ("config", "src/module_platform"):
                shutil.copytree(PROJECT_ROOT / part, Path(folder) / part, ignore=shutil.ignore_patterns("__pycache__"))
            client = create_app(Path(folder), Path(folder) / "var", providers={"fake": Scripted()}).test_client()
            notice = lambda: client.get("/api/v1/config").get_json()["notice"]
            run_id = self.start(client)
            self.wait_settled(client, run_id)
            skill = next((Path(folder) / "config" / "skills").rglob("SKILL.md"))
            skill.write_bytes(skill.read_bytes())  # touched, not changed
            self.assertIsNone(notice())
            self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["notice"])
            skill.write_text("another rule", encoding="utf-8")
            self.assertEqual(notice(), readiness.UPDATED)
            self.assertEqual(client.get(f"/api/v1/runs/{run_id}").get_json()["notice"], readiness.UPDATED)

    def test_too_little_money_is_told_before_a_build_starts(self):
        event = lambda kind, cost=0: SimpleNamespace(type=kind, data={"usage": {"cost_usd": cost}})
        done = lambda cost: SimpleNamespace(events=[event("agent.completed", 9), event("plan.approved"), event("agent.completed", cost), event("build.completed"),
                                                    event("revision.requested"), event("agent.completed", cost / 10), event("revision.completed")])
        self.assertIsNone(reports.usual_cost([done(1), done(2)], False))
        self.assertEqual(reports.usual_cost([done(1), done(2), done(3)], False), 2)
        self.assertEqual(reports.usual_cost([done(1), done(2), done(3)], True), 0.2)

        provider = Scripted()
        provider.ledger = SpendLedger(None, 3.0)
        client, run_id, plan = self.run_to_end(provider)
        with patch.object(reports, "usual_cost", return_value=1.5):
            self.assertIsNone(plan["notice"])
            self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["notice"])
            provider.ledger.add("m", 2.0)
            self.assertIn("$1.00 is left of the spending limit, and a build usually costs about $1.50", client.get(f"/api/v1/runs/{run_id}").get_json()["notice"])
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)  # told, never refused
        self.wait_settled(client, run_id)


if __name__ == "__main__":
    unittest.main()
