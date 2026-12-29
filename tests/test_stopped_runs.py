"""A build, feature or change that stops part way (a spent budget, an exception, a closed platform) keeps the module
whole and can go on from where it stopped (audit, 2026-12-27)."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from module_platform import servers
from module_platform.api import create_app
from module_platform.providers.base import ProviderError
from test_build import BROKEN, DEAD, ENGINE, Scripted, reply
from test_criterion import CRITERION_TEST, CriterionScripted, build_with_strict_test, criterion_test, proposal
from test_self_healing import ORIGINAL, broken_build
from test_workflow import PROJECT_ROOT, Helpers, Tweaked

SPENT = "API budget reached: $20.00 spent of $20.00. Raise CLAUDE_BUDGET_USD to continue."


class Budgeted(Scripted):
    """The budget is spent at the first call of kind `at` and stays so until the test raises it. Has a ledger like Claude's."""

    def __init__(self, at, **handlers):
        super().__init__(**handlers)
        self.at, self.spent, self.ledger = at, False, self
        self.on = True

    def check(self, project_id=None):
        if self.spent:
            raise ProviderError(SPENT)

    def snapshot(self):
        return {"by_project": {}}

    def raise_budget(self):
        self.spent = self.on = False

    def generate(self, request):
        if self.on and request.metadata.get("key") == self.at:
            self.spent = True
        self.check()
        return super().generate(request)


class StoppedHelpers(Helpers):
    def types(self, run):
        return [e["type"] for e in run["events"]]

    def built(self, provider):
        client, run_id, plan = self.run_to_end(provider)
        self.assertEqual(plan["status"], "ready_for_review")
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        return client, run_id, self.wait_settled(client, run_id)

    def keep_going(self, client, run_id):
        response = client.post(f"/api/v1/runs/{run_id}/retry", json={})
        self.assertEqual(response.status_code, 202, response.get_json())
        return self.wait_settled(client, run_id)

    def text(self, client, run_id, path=ENGINE):
        return client.get(f"/api/v1/runs/{run_id}/files/{path}").get_data(as_text=True)

    def project_run(self, client, project_id, goal):
        run_id = client.post("/api/v1/runs", json={"goal": goal, "project_id": project_id}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": goal})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        return run_id, self.wait_settled(client, run_id)

    def feature(self, provider):
        """A finished module, then a feature built with `provider` switched on."""
        provider.on, on_build, provider.handlers["build"] = False, provider.handlers["build"], None
        client = self.make_client({"replay": provider})
        project = client.post("/api/v1/projects", json={"name": "Stops"}).get_json()
        _, first = self.project_run(client, project["id"], "Build the module")
        self.assertIn("build.completed", self.types(first))
        provider.on, provider.handlers["build"] = True, on_build
        run_id, run = self.project_run(client, project["id"], "Add a tab")
        self.assertEqual(run["kind"], "feature")
        return client, run_id, run, Path(project["module_dir"])


class SpentBudgetTests(StoppedHelpers):
    def test_a_budget_spent_at_the_testers_report_does_not_cost_the_passing_build(self):
        _, _, run = self.built(Budgeted("qa_report"))
        self.assertEqual(run["status"], "ready_for_review")
        self.assertIn("build.completed", self.types(run))
        skipped = next(e["data"] for e in run["events"] if e["type"] == "qa.skipped")
        self.assertIn("budget reached", skipped["reason"])
        self.assertIn("The Tester's report was not made (API budget reached", run["messages"][-1]["content"])

    def test_nor_a_passing_feature(self):
        changed = ORIGINAL + "\n# the feature\n"

        def build(_text):
            response = broken_build(_text)
            for item in response.structured_output["artifact"]["files"]:
                if item["path"] == ENGINE:
                    item["content"] = changed
            return response

        client, run_id, run, module = self.feature(Budgeted("qa_report", on_build=build))
        self.assertIn("build.completed", self.types(run))
        self.assertNotIn("module.restored", self.types(run))
        self.assertEqual((module / ENGINE).read_text(), changed)

    def test_a_budget_spent_in_a_repair_keeps_going_once_it_is_raised(self):
        provider = Budgeted("file_set:repair", on_build=broken_build, on_repair=lambda _t: reply({ENGINE: ORIGINAL}))
        client, run_id, run = self.built(provider)
        self.assertEqual((run["status"], run["recovery"]["kind"]), ("ready_for_review", "open_points"))  # what opens is handed over
        self.assertIn("the budget ran out", run["recovery"]["reason"])
        self.assertEqual([a["action"] for a in run["recovery"]["actions"]], ["wait", "accept"])
        for _ in range(5):  # more than the continues a failing build may use: pressing it too early costs nothing
            self.keep_going(client, run_id)
        provider.raise_budget()
        detail = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertTrue(detail["can_retry"])
        self.assertEqual(detail["recovery"]["actions"][0]["label"], "Fix these")
        done = self.keep_going(client, run_id)
        self.assertEqual(done["status"], "ready_for_review", self.types(done)[-6:])
        self.assertTrue([e["data"] for e in done["events"] if e["type"] == "build.completed"][-1]["checks_passed"])
        self.assertIsNone(done["recovery"])

    def test_a_feature_stopped_in_a_repair_is_handed_over_and_can_be_fixed_or_undone(self):
        for way in ("retry", "undo", "accept"):
            provider = Budgeted("file_set:repair", on_build=broken_build, on_repair=lambda _t: reply({ENGINE: ORIGINAL + "# feature\n"}))
            client, run_id, run, module = self.feature(provider)
            self.assertEqual((run["status"], (module / ENGINE).read_text()), ("ready_for_review", BROKEN))
            provider.raise_budget()
            self.assertIn(way, [a["action"] for a in client.get(f"/api/v1/runs/{run_id}").get_json()["recovery"]["actions"]])
            if way == "retry":
                done = self.keep_going(client, run_id)
                self.assertTrue([e["data"] for e in done["events"] if e["type"] == "build.completed"][-1]["checks_passed"])
            else:
                self.assertEqual(client.post(f"/api/v1/runs/{run_id}/{way}").status_code, 200)
                self.assertEqual(client.post(f"/api/v1/runs/{run_id}/{way}").status_code, 400)  # once
            self.assertEqual((module / ENGINE).read_text(), {"retry": ORIGINAL + "# feature\n", "undo": ORIGINAL, "accept": BROKEN}[way])
            self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["recovery"])

    def test_a_feature_stopped_before_it_opens_is_put_back_and_its_attempt_continues(self):
        def dead_build(text):
            response = broken_build(text)
            for item in response.structured_output["artifact"]["files"]:
                item["content"] = DEAD if item["path"] == ENGINE else item["content"]
            return response

        provider = Budgeted("file_set:repair", on_build=dead_build, on_repair=lambda _t: reply({ENGINE: ORIGINAL + "# feature\n"}))
        client, run_id, run, module = self.feature(provider)
        self.assertEqual(run["status"], "failed", self.types(run)[-5:])
        self.assertEqual((module / ENGINE).read_text(), ORIGINAL)
        self.assertIn("back to its previous version", run["recovery"]["reason"])
        provider.raise_budget()
        done = self.keep_going(client, run_id)
        self.assertIn("build.completed", self.types(done))
        self.assertEqual((module / ENGINE).read_text(), ORIGINAL + "# feature\n")

    def test_an_accepted_threshold_is_not_lost_with_the_budget(self):
        provider = CriterionScripted(on_proposal=proposal, on_build=build_with_strict_test, on_repair=lambda _t: reply({CRITERION_TEST: criterion_test(6)}),
                                     on_amend=mock.Mock(side_effect=[ProviderError(SPENT), reply({CRITERION_TEST: criterion_test(9)})]))
        client, run_id, run = self.built(provider)
        self.assertEqual(run["status"], "awaiting_user")
        client.post(f"/api/v1/runs/{run_id}/criterion", json={"decision": "accept"})
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "awaiting_user")  # asked again, nothing lost
        client.post(f"/api/v1/runs/{run_id}/criterion", json={"decision": "accept"})
        self.assertIn("build.completed", self.types(self.wait_settled(client, run_id)))


class StoppedChangeTests(StoppedHelpers):
    def test_any_exception_in_a_change_puts_the_module_back(self):
        for error in (ProviderError(SPENT), RuntimeError("a bug in the platform")):
            state = {"fail": True}

            def repair(_text):
                if state["fail"]:
                    raise error
                return reply({ENGINE: ORIGINAL + "# faster\n"})

            client, run_id, run = self.built(Scripted(on_revision=lambda _t: reply({ENGINE: DEAD}), on_repair=repair))
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "make the fit faster"})
            run = self.wait_settled(client, run_id)
            self.assertEqual(self.text(client, run_id), ORIGINAL, error)
            self.assertTrue(run["can_retry"])
            state["fail"] = False
            done = self.keep_going(client, run_id)
            self.assertEqual((done["status"], self.types(done)[-2:]), ("ready_for_review", ["revision.completed", "run.stage_changed"]), error)
            self.assertEqual(self.text(client, run_id), ORIGINAL + "# faster\n")

    def test_a_change_stopped_by_the_budget_is_handed_over_when_it_opens(self):
        def spent(_text):
            raise ProviderError(SPENT)

        client, run_id, _ = self.built(Scripted(on_revision=lambda _t: reply({ENGINE: BROKEN}), on_repair=spent))
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "make the fit faster"})
        run = self.wait_settled(client, run_id)
        self.assertEqual((run["status"], run["recovery"]["kind"], self.text(client, run_id)), ("ready_for_review", "open_points", BROKEN))
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/undo").status_code, 200)
        self.assertEqual(self.text(client, run_id), ORIGINAL)

    def test_a_change_stopped_before_anything_was_written_is_asked_for_again(self):
        answers = [ProviderError(SPENT), reply({ENGINE: ORIGINAL + "# asked again\n"})]

        def revision(_text):
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer

        client, run_id, _ = self.built(Scripted(on_revision=revision))
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "add a note"})
        self.assertEqual(self.wait_settled(client, run_id)["status"], "failed")
        done = self.keep_going(client, run_id)
        self.assertIn("revision.completed", self.types(done))
        self.assertEqual(self.types(done).count("revision.requested"), 1)
        self.assertEqual(self.text(client, run_id), ORIGINAL + "# asked again\n")

    def test_the_next_change_never_overwrites_the_copy_of_the_good_version(self):
        """When the module could not be put back (a locked file), the snapshot is all there is of the working version."""
        def fails(_text):
            raise RuntimeError("x")

        provider = Scripted(on_revision=lambda _t: reply({ENGINE: BROKEN}), on_repair=fails)
        client, run_id, _ = self.built(provider)
        builder = client.application.extensions["module_foundry"]["builder"]
        with mock.patch.object(builder, "_restore", side_effect=OSError("the file is locked")):
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "first change"})
            run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "failed")  # and not "active" for ever
        self.assertEqual(self.text(client, run_id), BROKEN)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "second change"})
        self.wait_settled(client, run_id)
        self.assertEqual(self.text(client, run_id), ORIGINAL)


CLOSED_SERVER = """
import sys, threading, time
from pathlib import Path
sys.path[:0] = {path!r}
import test_stopped_runs as t
from test_build import Scripted
at = {at!r}
class Hangs(Scripted):
    def generate(self, request):
        if request.metadata.get("key") == at:
            print("HANGING", flush=True)
            time.sleep(120)
        return super().generate(request)
handlers = dict(on_build=t.broken_build) if at == "file_set:repair" else {{}}
client = t.create_app(t.PROJECT_ROOT, Path({data!r}), providers={{"replay": Hangs(**handlers)}}, stream_poll=0.01).test_client()
helper = t.StoppedHelpers()
run_id = helper.start(client)
print(run_id, flush=True)
helper.wait_settled(client, run_id)
client.post(f"/api/v1/runs/{{run_id}}/chat", json={{"content": "x"}})
helper.wait_settled(client, run_id)
client.post(f"/api/v1/runs/{{run_id}}/approve")
time.sleep(120)
"""


class ClosedPlatformTests(StoppedHelpers):
    def start_server(self, data, at):
        """A second platform process that hangs in a model call of kind `at`, as when the terminal is closed there."""
        code = CLOSED_SERVER.format(path=[p for p in sys.path if p], at=at, data=str(data))
        process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True, cwd=PROJECT_ROOT)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait)
        self.addCleanup(process.kill)
        run_id = process.stdout.readline().strip()
        self.assertEqual(process.stdout.readline().strip(), "HANGING")
        return process, run_id

    def open(self, data, provider=None):
        return create_app(PROJECT_ROOT, Path(data), providers={"replay": provider or Tweaked()}, stream_poll=0.01).test_client()

    def test_runs_of_a_closed_platform_go_on_and_those_of_a_live_one_are_left_alone(self):
        for at, kept in (("research_brief", None), ("file_set:build", None), ("file_set:repair", BROKEN)):
            with self.subTest(at), tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as data:  # Windows keeps the lock files
                process, run_id = self.start_server(data, at)
                client = self.open(data)
                run = client.get(f"/api/v1/runs/{run_id}").get_json()
                self.assertEqual((run["status"], run["process"]["pid"]), ("active", process.pid))  # a second live server
                process.kill()
                process.wait()
                client = self.open(data, Scripted(on_repair=lambda _t: reply({ENGINE: ORIGINAL})))
                run = client.get(f"/api/v1/runs/{run_id}").get_json()
                self.assertEqual((run["status"], run["process"], run["can_retry"]), ("failed", None, True))
                self.assertEqual(run["events"][-1]["type"], "run.interrupted")
                self.assertIn("closed while the agents were working", run["events"][-1]["data"]["message"])
                self.assertEqual(run["recovery"]["title"], "The platform was closed while the agents were working")
                self.assertEqual(run["recovery"]["actions"][0]["label"], "Keep going")
                if kept:
                    self.assertEqual(self.text(client, run_id), kept)  # a new module's files stay where they were
                done = self.keep_going(client, run_id)
                self.assertEqual(done["status"], "ready_for_review", self.types(done)[-6:])
                self.assertIn("plan.ready" if at == "research_brief" else "build.completed", self.types(done))

    def test_a_reused_process_id_does_not_fool_the_check(self):
        with tempfile.TemporaryDirectory() as folder:
            gone, here = servers.LiveServer(Path(folder)), servers.LiveServer(Path(folder))
            stamp = gone.stamp()
            self.assertTrue(here.alive(stamp))
            gone.close()
            self.assertEqual(stamp["pid"], os.getpid())  # the process with that id is alive and well
            self.assertFalse(here.alive(stamp))
            self.assertTrue(here.alive(here.stamp()))
            here.close()

    def test_a_change_of_a_closed_platform_is_put_back(self):
        client, run_id, _ = self.built(Tweaked())
        builder = client.application.extensions["module_foundry"]["builder"]
        run = builder.store.get(run_id)
        builder._change_snapshot(run).begin({"why": "revision 1"})
        run.append_event("revision.requested", {"number": 1, "request": "make it faster"})
        run.status = "active"
        run.process = {"pid": os.getpid(), "server": "0" * 32}  # a server that is gone
        builder.store.save(run)
        builder._apply(run_id, builder.module_dir(run), {"files": [{"path": ENGINE, "content": BROKEN}], "notes": "x"}, "revision 1")
        client = self.open(self.data_root, Scripted(on_repair=lambda _t: reply({ENGINE: ORIGINAL + "# done\n"})))
        self.assertEqual(self.text(client, run_id), ORIGINAL)
        done = self.keep_going(client, run_id)
        self.assertIn("revision.completed", self.types(done))
        self.assertEqual(self.text(client, run_id), ORIGINAL + "# done\n")

    def test_a_run_that_was_only_created_is_not_stopped_work(self):
        client = self.make_client({"replay": Tweaked()})
        run_id = client.post("/api/v1/runs", json={"goal": "x"}).get_json()["id"]
        again = self.open(self.data_root)
        self.assertEqual(again.get(f"/api/v1/runs/{run_id}").get_json()["status"], "active")

    def test_the_lock_is_taken_with_windows_own_calls_there(self):
        """`os.kill(pid, 0)` sends Ctrl-C on Windows instead of asking whether the process lives."""
        held = set()

        def locking(number, mode, size):
            name = os.fstat(number).st_ino
            if name in held:
                raise OSError("locked")
            held.add(name)

        windows = SimpleNamespace(locking=locking, LK_NBLCK=2)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(sys.modules, {"msvcrt": windows}):
            root = Path(folder)
            with mock.patch.object(servers, "os", mock.Mock(wraps=os, name="nt")) as fake:
                fake.name = "nt"
                fake.kill = mock.Mock(side_effect=AssertionError("os.kill must not be used on Windows"))
                one, two = servers.LiveServer(root), servers.LiveServer(root)
                self.assertTrue(two.alive(one.stamp()))
                held.discard(os.stat(root / f"{one.id}.lock").st_ino)  # the system drops the lock with the process
                self.assertFalse(two.alive(one.stamp()))
                one.close(), two.close()


if __name__ == "__main__":
    unittest.main()
