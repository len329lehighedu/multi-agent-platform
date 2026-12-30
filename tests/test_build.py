import json
import tempfile
import time
import unittest
from pathlib import Path

from module_platform import artifacts as checks
from module_platform.build import ModuleBuilder
from module_platform.providers.base import ModelResponse
from test_workflow import FIXTURE, Helpers, Tweaked

ENGINE = "engine/sindy_model.py"
BROKEN = "def fit_line(xs, ys):\n    return 0.0, 0.0\n"
DEAD = "raise RuntimeError('this file does not load')\n"  # with it nothing opens, so there is nothing to hand over


def reply(files, notes="test edit", message="Edited files."):
    data = {"message": message, "question": None, "handoff_summary": message,
            "artifact": {"files": [{"path": p, "content": c} for p, c in files.items()], "notes": notes}}
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class Scripted(Tweaked):
    """Replay provider whose Builder answers to build, repair and revision requests can be scripted by a test."""

    def __init__(self, on_build=None, on_repair=None, on_revision=None):
        super().__init__()
        self.handlers = {"build": on_build, "repair": on_repair, "revision": on_revision}
        self.builder_calls = []

    def generate(self, request):
        key = request.metadata.get("key", "")
        if request.agent_id == "builder" and key.startswith("file_set:"):
            kind = key.split(":")[1]
            self.builder_calls.append(kind)
            self.requests.append(request)
            if self.handlers.get(kind):
                return self.handlers.get(kind)(request.messages[0]["content"])
        return super().generate(request)


class BuildTests(Helpers):
    def planned(self, provider):
        client, run_id, plan = self.run_to_end(provider)
        self.assertEqual(plan["status"], "ready_for_review")
        return client, run_id

    def get_run(self, client, run_id):
        return client.get(f"/api/v1/runs/{run_id}").get_json()

    def types(self, run):
        return [e["type"] for e in run["events"]]

    def test_cannot_approve_without_a_plan(self):
        client = self.make_client({"replay": Tweaked()})
        run = client.post("/api/v1/runs", json={"goal": "x"}).get_json()
        self.assertEqual(client.post(f"/api/v1/runs/{run['id']}/approve").status_code, 400)

    def test_chat_before_approval_explains_what_to_do(self):
        client, run_id = self.planned(Tweaked())
        response = client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "make it blue"})
        self.assertEqual(response.status_code, 400)
        self.assertIn("approve", response.get_json()["error"]["message"])

    def test_approval_builds_runs_tests_and_verifies(self):
        client, run_id = self.planned(Tweaked())
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        run = self.wait_settled(client, run_id)
        types = self.types(run)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(run["stage"], "review")
        for expected in ("plan.approved", "build.files_written", "build.checks", "build.completed"):
            self.assertIn(expected, types)
        self.assertLess(types.index("plan.approved"), types.index("build.files_written"))
        self.assertLess(types.index("build.files_written"), types.index("build.checks"))
        checked = next(e for e in run["events"] if e["type"] == "build.checks")
        self.assertTrue(checked["data"]["passed"], checked["data"]["output"])
        files = client.get(f"/api/v1/runs/{run_id}/files").get_json()["items"]
        self.assertIn(ENGINE, [f["path"] for f in files])
        self.assertTrue(client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode().startswith('"""Demo stub'))
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}/files/../run.json").status_code, 400)
        self.assertIn("qa_report", client.get(f"/api/v1/runs/{run_id}/artifacts").get_json())
        last = run["messages"][-1]
        self.assertIn("Automated checks: PASSED", last["content"])
        self.assertIn("Tell me what to change", last["content"])
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 400)

    def test_a_missing_designed_file_is_asked_for_alone_and_merged(self):
        """Live (SINDy bootstrap, 2026-12-10): asked to return the full file set again, the Builder dropped a different
        new file each time and the build failed. Now it is asked only for the missing file, and the answers are merged."""
        dropped = {}

        class DropsOne(Tweaked):
            calls = 0

            def generate(inner, request):
                if request.metadata.get("key") == "file_set:build":
                    inner.requests.append(request)
                    inner.calls += 1
                    if inner.calls == 2:
                        return reply({dropped["path"]: dropped["content"]}, notes="x")  # only the missing file, terse notes
                    response = super().generate(request)
                    files = response.structured_output["artifact"]["files"]
                    gone = next(f for f in files if f["path"].startswith("tests/"))
                    dropped.update(gone)
                    response.structured_output["artifact"]["files"] = [f for f in files if f is not gone]
                    return response
                return super().generate(request)

        provider = DropsOne()
        client, run_id = self.planned(provider)
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", self.types(run)[-6:])
        rejected = [e for e in run["events"] if e["type"] == "artifact.rejected" and e["data"]["name"] == "file_set"]
        self.assertEqual(rejected[0]["data"]["errors"], [f"design file not written: {dropped['path']}"])
        asked = [str(r.messages[-1]["content"]) for r in provider.requests if r.metadata.get("key") == "file_set:build"]
        self.assertTrue(any("ONLY these missing files" in text for text in asked))
        written = next(e for e in run["events"] if e["type"] == "build.files_written")["data"]["files"]
        self.assertIn(dropped["path"], written)
        self.assertGreater(len(written), 2)  # the first answer's files were kept

    def test_user_can_request_a_change_after_the_build(self):
        provider = Scripted()
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.wait_settled(client, run_id)
        response = client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "The Train page looks plain, make it clearer"})
        self.assertEqual(response.status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertIn("revision.completed", self.types(run))
        self.assertEqual(provider.builder_calls[-1], "revision")
        page = client.get(f"/api/v1/runs/{run_id}/files/tabs/train_tab.py").data.decode()
        self.assertIn("Train a model", page)
        revision_request = next(r for r in provider.requests if r.agent_id == "builder" and "Change request" in r.messages[0]["content"])
        self.assertIn("The Train page looks plain", revision_request.messages[0]["content"])
        self.assertIn("--- engine/sindy_model.py", revision_request.messages[0]["content"])

    def test_failing_build_is_repaired_from_real_test_output(self):
        def broken_build(_text):
            from_fixture = json.loads(FIXTURE.read_text())["builder"][1]
            for item in from_fixture["artifact"]["files"]:
                if item["path"] == ENGINE:
                    item["content"] = BROKEN
            return ModelResponse(text=json.dumps(from_fixture), structured_output=from_fixture, usage={})

        fixed = json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"]
        original = next(i["content"] for i in fixed if i["path"] == ENGINE)

        def repair(text):
            self.assertIn("test_fit_recovers_known_line", text)
            return reply({ENGINE: original}, "restored the least-squares fit")

        provider = Scripted(on_build=broken_build, on_repair=repair)
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        results = [e["data"]["passed"] for e in run["events"] if e["type"] == "build.checks"]
        self.assertEqual(results, [False, True])
        self.assertIn("build.completed", self.types(run))
        self.assertEqual(provider.builder_calls.count("repair"), 1)

    def test_unfixable_build_is_handed_over_with_what_is_not_right(self):
        def broken_build(_text):
            data = json.loads(FIXTURE.read_text())["builder"][1]
            for item in data["artifact"]["files"]:
                if item["path"] == ENGINE:
                    item["content"] = BROKEN
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        provider = Scripted(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: BROKEN}))
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        done = next(e["data"] for e in run["events"] if e["type"] == "build.completed")
        self.assertFalse(done["checks_passed"])
        self.assertIn("test_fit_recovers_known_line", [p["test"] for p in done["open"]])
        self.assertIn("Not right yet:", run["messages"][-1]["content"])
        # 2 repair rounds, then the Builder diagnoses and repairs again on its own (2 more rounds each) before giving up
        self.assertEqual(provider.builder_calls.count("repair"), 2 + 2 * 2)
        self.assertEqual([e["data"].get("auto") for e in run["events"] if e["type"] == "build.continued"], [True, True])
        self.assertNotIn("PASSED", run["messages"][-1]["content"])

    def test_a_build_that_never_opens_is_the_only_one_that_needs_review(self):
        def dead_build(_text):
            data = json.loads(FIXTURE.read_text())["builder"][1]
            for item in data["artifact"]["files"]:
                if item["path"] == ENGINE:
                    item["content"] = DEAD
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        client, run_id = self.planned(Scripted(on_build=dead_build, on_repair=lambda _t: reply({ENGINE: DEAD})))
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "needs_review")
        self.assertNotIn("build.completed", self.types(run))
        self.assertTrue(run["recovery"]["actions"])

    def test_change_request_works_after_a_build_that_failed_its_tests(self):
        original = next(i["content"] for i in json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"] if i["path"] == ENGINE)

        def broken_build(_text):
            data = json.loads(FIXTURE.read_text())["builder"][1]
            for item in data["artifact"]["files"]:
                if item["path"] == ENGINE:
                    item["content"] = BROKEN
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        provider = Scripted(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: BROKEN}),
                            on_revision=lambda _t: reply({ENGINE: original}, "restored the fit"))
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(run["stage"], "review")
        response = client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "fix the fit so the tests pass"})
        self.assertEqual(response.status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertNotIn("agent.failed", self.types(run))
        self.assertIn("revision.completed", self.types(run))

    def test_revision_that_no_longer_opens_is_rolled_back(self):
        provider = Scripted(on_revision=lambda _t: reply({ENGINE: DEAD}), on_repair=lambda _t: reply({ENGINE: DEAD}))
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.wait_settled(client, run_id)
        before = client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode()
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "make the fit faster"})
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertIn("revision.failed", self.types(run))
        self.assertNotIn("revision.completed", self.types(run))
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode(), before)
        self.assertIn("back to how it was", run["messages"][-1]["content"])


class FileSetChecks(unittest.TestCase):
    def test_a_data_file_shows_only_how_it_begins(self):
        with tempfile.TemporaryDirectory() as folder:
            module = Path(folder)
            (module / "data").mkdir()
            (module / "data" / "table.csv").write_text("Name,C2\n" + "Mn-Na2WO4,20.5\n" * 100_000)
            (module / "data" / "model.bin").write_bytes(bytes(range(256)) * 50)
            (module / "app.py").write_text("x = 1\n")
            text = ModuleBuilder._files_block(module, {"data/table.csv", "data/model.bin", "app.py"})
            self.assertLess(len(text), 3_000)
            self.assertIn("Name,C2", text)
            self.assertIn("x = 1", text)
            self.assertIn("data/model.bin (12800 B, not text)", text)

    def test_rejects_unsafe_paths_and_types(self):
        bad = {"files": [{"path": "../x.py", "content": "x"}, {"path": "/etc/a.py", "content": "x"}, {"path": "run.exe", "content": "x"},
                         {"path": ".git/config", "content": "x"}], "notes": "n"}
        self.assertEqual(len(checks.check_file_set(bad)), 4)

    def test_new_module_needs_an_entry_and_a_page_with_sections(self):
        self.assertEqual(checks.check_file_set({"files": [{"path": "templates/index.html", "content": "<p>x</p>"}], "notes": "n"}), [])
        task, brief = {"acceptance_criteria": []}, {"hyperparameters": []}

        def design(*paths):
            return {"criteria_map": [], "tabs": [], "files": [{"path": p, "role": "entry" if p.endswith("Gas.py") else "engine"} for p in paths]}

        complete = design("Gas.py", "templates/index.html", "templates/fragment/storyline.html", "engine/m.py", "tests/t.py")
        self.assertEqual(checks.check_design(task, brief, complete), [])
        bare = checks.check_design(task, brief, design("engine/m.py", "tests/t.py"))
        self.assertTrue(any("entry file" in e for e in bare))
        self.assertTrue(any("templates/index.html" in e for e in bare))
        self.assertTrue(any("templates/fragment" in e for e in bare))
        platform = checks.check_design(task, brief, design("Gas.py", "flask_app.py", "templates/index.html", "templates/fragment/a.html", "engine/m.py", "tests/t.py"))
        self.assertEqual(platform, ["files: flask_app.py is written by the platform; leave it out of the design"])
        # an existing module may change its own Flask app
        self.assertEqual(checks.check_design(task, brief, design("flask_app.py", "tests/t.py"), {"flask_app.py"}), [])

    def test_names_match_loosely_and_rejections_say_what_to_add(self):
        # The live PINN run: the brief named "N observations (Compare)", the design's tab files were tabs/<id>.py.
        task = {"acceptance_criteria": []}
        brief = {"hyperparameters": [{"name": "N observations (Compare)", "ui_control": "slider"},
                                     {"name": "noise_sd", "ui_control": "slider"}, {"name": "seed", "ui_control": "none"}]}

        def design(controls, files):
            return {"criteria_map": [], "files": [{"path": p, "role": "tab"} for p in files] + [{"path": "engine/m.py", "role": "engine"}, {"path": "tests/t.py", "role": "test"}],
                    "tabs": [{"id": "compare", "controls": controls, "plots": []}]}

        matched = design([{"id": "n_obs", "hyperparameter": "n_observations"}, {"id": "noise_sd", "type": "slider"}], ["tabs/compare.py"])
        self.assertEqual(checks.check_design(task, brief, matched, existing={"x"}), [])
        missing = checks.check_design(task, brief, design([{"id": "n_obs", "hyperparameter": "n_obs"}], ["tabs/other.py"]), existing={"x"})
        self.assertIn('add a control with "hyperparameter": "noise_sd"', missing[1])
        self.assertIn("controls now name: n_obs", missing[1])
        self.assertIn('"path": "tabs/compare_tab.py"', missing[2])
        self.assertIn("files under tabs/ now: tabs/other.py", missing[2])

    def test_live_pinn_rejections_no_longer_block(self):
        # data/.gitkeep in a design: refused at design time, never required from the file set
        design = {"files": [{"path": "a.py"}, {"path": "data/.gitkeep"}]}
        self.assertEqual(checks.check_file_set({"files": [{"path": "a.py", "content": "x = 1"}], "notes": "n"}, design), [])
        self.assertTrue(checks.hidden_placeholder("data/.gitkeep"))
        self.assertFalse(checks.hidden_placeholder("../.gitkeep") or checks.hidden_placeholder("data/x.py"))
        task, brief = {"acceptance_criteria": []}, {"hyperparameters": []}
        spec = {"criteria_map": [], "tabs": [], "files": [{"path": "data/.gitkeep", "role": "data"}, {"path": "tests/t.py", "role": "test"}]}
        self.assertTrue(any("no hidden files" in e for e in checks.check_design(task, brief, spec, existing={"x"})))
        # an optional field sent as null counts as absent
        from module_platform.artifacts import ArtifactSchemas
        schemas = ArtifactSchemas.load(Path(__file__).resolve().parents[1] / "config" / "schemas")
        control = {"files": [], "engine_api": [], "tabs": [{"id": "test", "title": "T", "plots": [], "controls": [{"id": "b", "type": "button", "hyperparameter": None}]}],
                   "performance": {"strategy": "fast enough", "background_training": False, "notes": ""}, "criteria_map": []}
        self.assertFalse(any("hyperparameter" in e for e in schemas.validate("design_spec", control)))

    def test_reply_wrapped_in_text_or_with_a_string_artifact_is_read(self):
        from module_platform.workflow import parse_agent_reply
        body = {"message": "ok", "question": None, "handoff_summary": "s", "artifact": {"a": 1}}
        wrapped = ModelResponse(text="Here is the design:\n" + json.dumps(body) + "\nDone.", structured_output=None, usage={})
        self.assertEqual(parse_agent_reply(wrapped)["artifact"], {"a": 1})
        stringly = ModelResponse(text="", structured_output={**body, "artifact": json.dumps({"a": 2})}, usage={})
        self.assertEqual(parse_agent_reply(stringly)["artifact"], {"a": 2})
        read = lambda text: parse_agent_reply(ModelResponse(text=text))
        self.assertEqual(read('{"question": null, "handoff_summary": "The plan", "artifact": {"a": 3}}')["artifact"], {"a": 3})  # no message
        self.assertEqual(read('```json\n{"cases": []}\n```')["artifact"], {"cases": []})  # no envelope
        quoted = 'Use {"rate": 0.1} here.'
        self.assertEqual((read(quoted)["message"], read(quoted)["artifact"]), (quoted, None))
        self.assertEqual(read('{"message": "Hm.", "question": "Which one?"}')["artifact"], None)

    def test_hyperparameter_names_are_identifiers(self):
        task = {"acceptance_criteria": []}
        brief = {"covers": [], "hyperparameters": [{"name": "n_observations"}, {"name": "inverse settings (true d=0.5, w=4)"}]}
        errors = checks.check_research(task, brief)
        self.assertEqual(len(errors), 1)
        self.assertIn("such as 'inverse_settings'", errors[0])

    def test_first_build_must_cover_the_design(self):
        design = {"files": [{"path": "a.py"}, {"path": "b.py"}]}
        errors = checks.check_file_set({"files": [{"path": "a.py", "content": "x = 1"}], "notes": "n"}, design)
        self.assertEqual(errors, ["design file not written: b.py"])

    def test_deleting_a_missing_file_is_rejected(self):
        errors = checks.check_file_set({"files": [{"path": "a.py", "content": "x = 1"}], "delete": ["gone.py"], "notes": "n"}, None, {"a.py"})
        self.assertEqual(errors, ["delete: gone.py does not exist"])


if __name__ == "__main__":
    unittest.main()


class FailOnce(Tweaked):
    """The first `times` Builder calls fail like a provider error; later calls use the recorded replay."""

    def __init__(self, times: int = 1):
        super().__init__()
        self.left = times
        self.file_set_requests = []

    def generate(self, request):
        if request.agent_id == "builder" and request.metadata.get("key", "").startswith("file_set:"):
            self.file_set_requests.append(request)
        if request.agent_id == "builder" and request.metadata.get("key", "").startswith("file_set:") and self.left:
            self.left -= 1
            from module_platform.providers.base import ProviderError
            raise ProviderError("Claude hit the output limit before finishing")
        return super().generate(request)


class RetryTests(Helpers):
    def test_a_cut_off_builder_answer_is_retried_on_its_own(self):
        provider = FailOnce()
        client, run_id, plan = self.run_to_end(provider)
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        run = self.wait_settled(client, run_id)
        types = [e["type"] for e in run["events"]]
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        retried = [e["data"] for e in run["events"] if e["type"] == "agent.retried"]
        self.assertTrue(retried and retried[0]["auto"])
        self.assertIn("build.completed", types)
        self.assertNotIn("agent.failed", types)
        # the fresh attempt is told its answer was too long
        self.assertIn("cut off", provider.file_set_requests[1].messages[0]["content"])

    def test_failed_build_can_be_retried_without_replanning(self):
        client, run_id, plan = self.run_to_end(FailOnce(times=3))
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "failed")
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry").status_code, 202)
        run = self.wait_settled(client, run_id)
        types = [e["type"] for e in run["events"]]
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertIn("build.retried", types)
        self.assertIn("build.completed", types)

    def test_retry_is_refused_when_nothing_failed(self):
        client, run_id, plan = self.run_to_end(FailOnce())
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry").status_code, 400)


class FailDesignOnce(Tweaked):
    """The Builder's design step fails once (like a design rejected after its repair); later calls replay."""

    def __init__(self):
        super().__init__()
        self.failed = False

    def generate(self, request):
        if request.metadata.get("key") == "design_spec" and not self.failed:
            self.failed = True
            from module_platform.providers.base import ProviderError
            raise ProviderError("design_spec rejected after repair")
        return super().generate(request)


class PlanningRetryTests(Helpers):
    def test_failed_planning_step_is_retried_without_redoing_earlier_steps(self):
        provider = FailDesignOnce()
        client, run_id, run = self.run_to_end(provider)
        self.assertEqual(run["status"], "failed")
        failed = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertTrue(failed["can_retry"])
        self.assertEqual(failed["recovery"]["kind"], "invalid_artifact")
        researcher_calls = sum(r.agent_id == "researcher" for r in provider.requests)
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry", json={"note": "Keep paths relative."}).status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        retried = next(e for e in run["events"] if e["type"] == "workflow.retried")
        self.assertEqual((retried["data"]["agent_id"], retried["data"]["step"]), ("builder", 3))
        self.assertEqual(sum(r.agent_id == "researcher" for r in provider.requests), researcher_calls)
        design_request = next(r for r in reversed(provider.requests) if r.metadata.get("key") == "design_spec")
        self.assertIn("Keep paths relative.", design_request.messages[0]["content"])
        self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["recovery"])
        self.assertIn("plan.ready", [e["type"] for e in run["events"]])
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry").status_code, 400)


    def test_a_run_made_before_a_step_existed_is_not_retried_at_that_step(self):
        """Live bug (2026-12-05): an old run with no ui_spec, failed at the Tester, retried at the Designer and failed
        with 'cannot transition from qa to architecture'. Such a run must be started again instead."""
        from module_platform.domain import RunRecord, RunStatus
        from module_platform.workflow import PlanningWorkflow
        run = RunRecord.create("Build a SINDy module.")
        run.append_event("workflow.started", {})
        for name in ("task_spec", "research_brief", "design_spec"):
            run.append_event("artifact.accepted", {"name": name, "artifact": {}})
        run.append_event("agent.failed", {"agent_id": "tester", "error": "test_plan rejected after repair: cases: missing"})
        run.status = RunStatus.FAILED
        workflow = PlanningWorkflow.__new__(PlanningWorkflow)
        self.assertFalse(workflow.can_retry(run))
        from module_platform import recovery
        self.assertEqual([a["action"] for a in recovery.explain(run, can_retry=False)["actions"]], [])  # never "start a new run"


class AppLoadCheckTests(unittest.TestCase):
    """Unit tests can pass while Bokeh rejects the app itself; the build must catch that."""

    def run_check(self, main_source, entry="main.py", page=None):
        import tempfile
        from module_platform.build import ModuleBuilder
        from module_platform.layout import scaffold

        module = Path(tempfile.mkdtemp()) / "Gas_Laws"
        (module / "tests").mkdir(parents=True)
        (module / "tests" / "test_ok.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        self.assertTrue(True)\n")
        (module / entry).write_text(main_source)
        if page is not None:
            (module / "templates" / "fragment").mkdir(parents=True)
            (module / "templates" / "index.html").write_text(page)
            (module / "templates" / "fragment" / "storyline.html").write_text("<h2>Storyline</h2>")
            self.assertEqual(scaffold(module), ["flask_app.py", "command.txt"])
        return ModuleBuilder._run_checks(module)

    def test_bad_callback_signature_fails_the_build_check(self):
        result = self.run_check("from bokeh.io import curdoc\nfrom bokeh.models import Slider\n"
                                "def update(attr=None, old=None, new=None):\n    pass\n"
                                "s = Slider(start=0, end=1, value=0)\ns.on_change('value', update)\ncurdoc().add_root(s)\n")
        self.assertFalse(result["passed"])
        self.assertIn("signature", result["output"])

    def test_a_label_placed_at_a_name_fails_the_build_check(self):
        """Live twice (pendulum and random walk, 2026-12-28): Python accepts it, BokehJS leaves the app blank."""
        app = ("from bokeh.io import curdoc\nfrom bokeh.models import Label\nfrom bokeh.plotting import figure\n"
               "p = figure(x_range=['a', 'b'])\np.vbar(x=['a', 'b'], top=[1, 2])\np.add_layout(Label(x=%s, y=1, text='1.4'))\ncurdoc().add_root(p)\n")
        result = self.run_check(app % "'a'")
        self.assertFalse(result["passed"])
        self.assertIn("Label has x='a'", result["output"])
        self.assertTrue(self.run_check(app % "0.5")["passed"])

    def test_a_line_that_draws_nothing_fails_the_build_check(self):
        """Live Fourier module (2026-12-28): the even harmonics of a square wave are 0, so on a log axis its line was not there."""
        app = ("from bokeh.io import curdoc\nfrom bokeh.models import ColumnDataSource\nfrom bokeh.plotting import figure\n"
               "p = figure(title='Decay', y_axis_type='%s')\ns = ColumnDataSource({'n': list(range(1, 9)), 'square': [1, 0, .3, 0, .2, 0, .1, 0]})\n"
               "p.line('n', 'square', source=s)\n%scurdoc().add_root(p)\n")
        result = self.run_check(app % ("log", ""))
        self.assertFalse(result["passed"])
        self.assertIn("the line 'square' in the plot 'Decay' draws nothing", result["output"])
        self.assertTrue(self.run_check(app % ("linear", ""))["passed"])
        self.assertTrue(self.run_check(app % ("log", "p.scatter('n', 'square', source=s)\n"))["passed"])  # the points show it

    def test_what_bokeh_itself_cannot_draw_fails_the_build_check(self):
        """Live kinetics module (2026-12-28): of three lines filtered from one source only the first was there."""
        app = ("from bokeh.io import curdoc\nfrom bokeh.models import CDSView, ColumnDataSource, GroupFilter\nfrom bokeh.plotting import figure\n"
               "s = ColumnDataSource({'x': [1, 2, 1, 2], 'y': [1, 2, 3, 4], 'o': ['a', 'a', 'b', 'b']})\np = figure()\n"
               "p.%s('x', 'y', source=s, view=CDSView(filter=GroupFilter(column_name='o', group='b')))\ncurdoc().add_root(p)\n")
        result = self.run_check(app % "line")
        self.assertFalse(result["passed"])
        self.assertIn("Give each line a source of its own", result["output"])
        self.assertTrue(self.run_check(app % "scatter")["passed"])

    def test_bars_on_a_log_axis_fail_the_build_check(self):
        app = ("from bokeh.io import curdoc\nfrom bokeh.plotting import figure\np = figure(title='Errors', x_range=['a'], y_axis_type='%s')\n"
               "p.vbar(x=['a'], top=[.1]%s)\ncurdoc().add_root(p)\n")
        result = self.run_check(app % ("log", ""))
        self.assertFalse(result["passed"])
        self.assertIn("the bars in the plot 'Errors' are not drawn", result["output"])
        self.assertTrue(self.run_check(app % ("log", ", bottom=.001"))["passed"])
        self.assertTrue(self.run_check(app % ("linear", ""))["passed"])

    def test_a_formula_in_a_legend_fails_the_build_check(self):
        app = ("from bokeh.io import curdoc\nfrom bokeh.plotting import figure\np = figure(title=r'\\(n^2\\)')\n"
               "p.line([1, 2], [1, 4], legend_label=%s)\ncurdoc().add_root(p)\n")
        result = self.run_check(app % r"r'\(n^2/2\)'")
        self.assertFalse(result["passed"])
        self.assertIn("draws no formulas in a legend", result["output"])
        self.assertTrue(self.run_check(app % "'n log n'")["passed"])

    def test_valid_app_passes(self):
        result = self.run_check("from bokeh.io import curdoc\nfrom bokeh.models import Slider\n"
                                "def update(attr, old, new):\n    pass\n"
                                "s = Slider(start=0, end=1, value=0)\ns.on_change('value', update)\ncurdoc().add_root(s)\n")
        self.assertTrue(result["passed"], result["output"])

    VALID = "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hi'))\n"

    def test_entry_script_and_its_page_are_loaded(self):
        result = self.run_check(self.VALID, "Gas_Laws.py", "<html><body>{{ script | safe }}</body></html>")
        self.assertTrue(result["passed"], result["output"])
        self.assertIn("Gas_Laws.py", result["command"])
        self.assertIn("render the Flask pages", result["command"])

    def test_page_that_does_not_render_fails_the_build_check(self):
        result = self.run_check(self.VALID, "Gas_Laws.py", "<html>{% if %}</html>")
        self.assertFalse(result["passed"])
        self.assertIn("Flask page", result["output"])

    def test_app_embedded_in_head_fails_the_build_check(self):
        # The first live PINN build put {{ script | safe }} in <head>: the page rendered, the app never appeared.
        result = self.run_check(self.VALID, "Gas_Laws.py", "<html><head>{{ script | safe }}</head><body><h1>Gas</h1></body></html>")
        self.assertFalse(result["passed"])
        self.assertIn("outside <body>", result["output"])

    def test_page_must_embed_the_bokeh_app(self):
        result = self.run_check(self.VALID, "Gas_Laws.py", "<html><body>no app here</body></html>")
        self.assertFalse(result["passed"])
        self.assertIn("does not embed the Bokeh app", result["output"])


class ManualEditTests(Helpers):
    def built(self):
        client, run_id, plan = self.run_to_end(Tweaked())
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        return client, run_id

    def test_saved_edit_is_checked_snapshotted_and_recorded(self):
        client, run_id = self.built()
        original = client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode()
        response = client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": original + "\n# edited by hand\n"})
        self.assertEqual(response.status_code, 200)
        body = response.get_json()
        self.assertTrue(body["saved"])
        self.assertTrue(body["checks"]["passed"], body["checks"]["output"])
        self.assertTrue(body["edit"])
        self.assertIn("# edited by hand", client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode())
        events = [e["type"] for e in client.get(f"/api/v1/runs/{run_id}").get_json()["events"]]
        self.assertIn("file.edited", events)

    def test_breaking_edit_is_kept_with_failing_checks_and_can_be_reverted(self):
        client, run_id = self.built()
        original = client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode()
        body = client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": BROKEN}).get_json()
        self.assertFalse(body["checks"]["passed"])
        undone = client.post(f"/api/v1/runs/{run_id}/revert-edit", json={"edit": body["edit"]})
        self.assertEqual(undone.status_code, 200, undone.get_json())
        self.assertTrue(undone.get_json()["checks"]["passed"])
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").data.decode(), original)

    def test_unsafe_or_wrong_edits_are_refused(self):
        client, run_id = self.built()
        for path in ("../run.json", ".git/config", "evil.exe"):
            self.assertEqual(client.put(f"/api/v1/runs/{run_id}/files/{path}", json={"content": "x"}).status_code, 400, path)
        self.assertEqual(client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": 5}).status_code, 400)

    def test_only_the_latest_manual_edit_can_be_reverted(self):
        client, run_id = self.built()
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/revert-edit", json={"edit": "abc123"}).status_code, 400)
        first = client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": BROKEN}).get_json()
        client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": BROKEN + "# again\n"})
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/revert-edit", json={"edit": first["edit"]}).status_code, 400)


class BilledRejectionTests(unittest.TestCase):
    def test_calls_of_a_rejected_step_count_in_the_usage_report(self):
        # The live PINN run: the report showed $0.126 while the ledger had $0.197, because rejected steps left no usage.
        from module_platform import reports
        from module_platform.domain import RunRecord

        run = RunRecord.create("PINN")
        run.append_event("agent.completed", {"agent_id": "researcher", "step": 1, "usage": {"cost_usd": 0.09, "output_tokens": 900}})
        run.append_event("agent.billed", {"agent_id": "builder", "step": "build", "usage": {"cost_usd": 0.05, "output_tokens": 30000}, "outcome": "rejected"})
        report = reports.run_report(run)
        self.assertAlmostEqual(report["cost_usd"], 0.14)
        self.assertIn("builder", [a["agent"] for a in report["agents"]])
