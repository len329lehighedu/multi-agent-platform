"""A linked module is a folder people work in too: nothing the platform does may lose what a teammate changed in it.

Each case was reproduced with two real platform instances sharing one module repository (audit, 2026-12-27)."""

import shutil
import tempfile
import unittest
import urllib.request
from pathlib import Path

from module_platform.workspaces import Snapshot
from test_self_healing import ORIGINAL
from test_build import DEAD, ENGINE, Scripted, reply
from test_module_folders import git
from test_workflow import Helpers, Tweaked

TAB = "tabs/train_tab.py"
FAILING = "import unittest\nfrom engine.val import v\nclass T(unittest.TestCase):\n    def test_v(self):\n        self.assertEqual(v(), 2)\n"


def tab(description):
    return f'def layout(engine):\n    return {{"title": "Train", "description": "{description}", "controls": ["upload", "threshold", "run"], "plots": ["main"]}}\n'


class LinkedModule(Helpers):
    """A module repository cloned twice: `mine` is linked to the platform, `theirs` is a teammate's."""

    @classmethod
    def setUpClass(cls):
        cls.shelf = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.shelf, True)
        maker = cls("make_module")
        client = maker.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Pendulum", "module_path": str(cls.shelf / "Pendulum")}).get_json()
        maker.build(client, project["id"], "Build the module")
        maker.doCleanups()

    def make_module(self):
        """Only names the instance that builds the module once for the class."""

    def setUp(self):
        self.outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.outside, True)
        self.mine, self.theirs, self.remote = self.outside / "Pendulum", self.outside / "teammate", self.outside / "pendulum.git"
        shutil.copytree(self.shelf / "Pendulum", self.mine)
        git(self.outside, "init", "-q", "--bare", "-b", "main", str(self.remote))
        git(self.mine, "init", "-q", "-b", "main")
        git(self.mine, "add", "-A")
        git(self.mine, "commit", "-q", "-m", "first version")
        git(self.mine, "remote", "add", "origin", str(self.remote))
        git(self.mine, "push", "-q", "-u", "origin", "main")
        git(self.outside, "clone", "-q", str(self.remote), str(self.theirs))

    def link(self, client, folder=None):
        response = client.post("/api/v1/projects", json={"name": "Pendulum", "module_path": str(folder or self.mine)})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()["id"]

    def plan(self, client, project_id, goal="Add a readout"):
        run = client.post("/api/v1/runs", json={"goal": goal, "project_id": project_id}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": goal})
        if self.wait_settled(client, run["id"])["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run["id"])
        return run["id"]

    def build(self, client, project_id, goal="Add a readout"):
        run_id = self.plan(client, project_id, goal)
        response = client.post(f"/api/v1/runs/{run_id}/approve")
        self.assertEqual(response.status_code, 202, response.get_json())
        return self.wait_settled(client, run_id)

    def teammate(self, files, message="teammate's work"):
        for path, content in files.items():
            (self.theirs / path).parent.mkdir(parents=True, exist_ok=True)
            (self.theirs / path).write_text(content)
        git(self.theirs, "add", "-A")
        git(self.theirs, "commit", "-q", "-m", message)
        git(self.theirs, "push", "-q")

    def pull(self):
        git(self.mine, "pull", "-q", "--ff-only")

    def events(self, run, event_type):
        return [e["data"] for e in run["events"] if e["type"] == event_type]


class RunsKeepPulledWork(LinkedModule):
    def test_a_file_pulled_while_the_builder_writes_is_shown_to_it_before_it_is_replaced(self):
        def builder(content):
            if "BOB" in content:  # asked again, with the pulled version
                return reply({TAB: tab("BOB and ALICE")})
            if len(provider.builder_calls) == 1:  # the second call only asks for the planned tests
                self.teammate({TAB: tab("BOB")})
                self.pull()
            return reply({TAB: tab("ALICE")})

        provider = Scripted(on_build=builder)
        client = self.make_client({"replay": provider})
        run = self.build(client, self.link(client))
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertIn("BOB and ALICE", (self.mine / TAB).read_text())
        self.assertEqual(provider.builder_calls[:2], ["build", "build"])
        self.assertEqual(self.events(run, "module.changed_during_run")[0]["files"], [TAB])

    def test_a_module_that_keeps_changing_stops_the_run_with_a_plain_message_and_can_be_retried(self):
        count = iter(range(100))

        def builder(_content):
            (self.mine / TAB).write_text(tab(f"EDIT{next(count)}"))
            return reply({TAB: tab("ALICE")})

        client = self.make_client({"replay": Scripted(on_build=builder)})
        run = self.build(client, self.link(client))
        self.assertEqual(run["status"], "failed")
        self.assertIn(f"EDIT{next(count) - 1}", (self.mine / TAB).read_text())  # the last edit by hand
        self.assertIn(f"{TAB} changed while the agents were working", self.events(run, "agent.failed")[-1]["error"])
        self.assertTrue(client.get(f"/api/v1/runs/{run['id']}").get_json()["can_retry"])

    def test_a_file_pulled_while_a_repair_is_judged_is_not_overwritten(self):
        """Between the Builder's answer and the write the Tester may rule on it, which takes a model call."""
        from unittest import mock
        from module_platform.build import ModuleBuilder

        def judge(_builder, *_args, **_kwargs):
            if "BOB" not in (self.mine / TAB).read_text():
                (self.mine / TAB).write_text(tab("BOB"))

        seen = []

        def repair(content):
            seen.append(content)
            return reply({TAB: tab("BOB and ALICE" if '"BOB"' in content else "ALICE"), "engine/val.py": "def v():\n    return 2\n"})

        client = self.make_client({"replay": Scripted(on_build=lambda _: reply({"engine/val.py": "def v():\n    return 1\n", "tests/test_val.py": FAILING, TAB: tab("ALICE")}),
                                                      on_repair=repair)})
        with mock.patch.object(ModuleBuilder, "_judge_tests", judge):
            run = self.build(client, self.link(client))
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertIn("BOB and ALICE", (self.mine / TAB).read_text())
        self.assertEqual(len(seen), 2)  # the first answer was not written; the next round read the new file

    def test_rollback_leaves_a_file_someone_changed_after_the_platform_wrote_it(self):
        def repair(_content):
            if "BOB" not in (self.mine / "engine/val.py").read_text():  # `git pull --autostash`: both changes are in the file now
                (self.mine / "engine/val.py").write_text("# BOB\ndef v():\n    return 1\n")
            return reply({"tests/test_val.py": FAILING + "# repaired\n"})

        client = self.make_client({"replay": Scripted(on_build=lambda _: reply({"engine/val.py": "def v():\n    return 1\n", "tests/test_val.py": FAILING, ENGINE: DEAD,
                                                                                 TAB: tab("ALICE")}), on_repair=repair)})
        before = (self.mine / TAB).read_text()
        run = self.build(client, self.link(client))
        self.assertEqual(run["status"], "needs_review")
        self.assertIn("BOB", (self.mine / "engine/val.py").read_text())
        self.assertEqual((self.mine / TAB).read_text(), before)  # the platform's own writes are undone as before
        self.assertFalse((self.mine / "tests/test_val.py").exists())
        restored = self.events(run, "module.restored")[-1]
        self.assertEqual(restored["skipped"], ["engine/val.py"])
        self.assertTrue(any("engine/val.py changed while the agents were working" in m["content"] for m in run["messages"]))

    def test_rollback_after_an_agent_wrote_on_top_of_a_pulled_change_keeps_the_file(self):
        module, records = self.mine, self.outside / "records"
        snapshot = Snapshot(records)
        snapshot.begin()
        snapshot.record(module, [TAB])
        (module / TAB).write_text(tab("ALICE"))
        snapshot.wrote(module, [TAB])
        (module / TAB).write_text(tab("ALICE and BOB"))
        snapshot.record(module, [TAB])  # the next repair writes the same file
        (module / TAB).write_text(tab("ALICE and BOB, repaired"))
        snapshot.wrote(module, [TAB])
        self.assertEqual((snapshot.foreign(module), snapshot.restore(module)), ([TAB], []))
        self.assertIn("ALICE and BOB, repaired", (module / TAB).read_text())

    def test_continuing_an_old_attempt_does_not_put_it_over_a_pulled_file(self):
        merged = []

        def repair(content):
            if "=== attempt: " + TAB in content:
                merged.append(content)
                return reply({TAB: tab("BOB and ALICE")})
            return reply({"engine/val.py": "def v():\n    return 2\n", ENGINE: ORIGINAL}) if merged else reply({"engine/val.py": "def v():\n    return 1\n"})

        provider = Scripted(on_build=lambda _: reply({"engine/val.py": "def v():\n    return 1\n", "tests/test_val.py": FAILING, ENGINE: DEAD, TAB: tab("ALICE")}), on_repair=repair)
        client = self.make_client({"replay": provider})
        run = self.build(client, self.link(client))
        self.assertEqual(run["status"], "needs_review")
        self.assertEqual(git(self.mine, "status", "--porcelain"), "")
        self.teammate({TAB: tab("BOB")})
        self.pull()
        self.assertEqual(client.post(f"/api/v1/runs/{run['id']}/retry", json={}).status_code, 202)
        run = self.wait_settled(client, run["id"])
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertIn("BOB and ALICE", (self.mine / TAB).read_text())  # neither version was dropped
        self.assertIn('"BOB"', merged[0])
        self.assertEqual(next(d for d in self.events(run, "build.files_written") if "put back" in d["label"])["skipped"], [TAB])

    def test_a_plan_made_before_a_pull_is_reported_on_approval_without_blocking(self):
        client = self.make_client({"replay": Scripted(on_build=lambda _: reply({"engine/extra.py": "X = 1\n"}))})
        project = self.link(client)
        run_id = self.plan(client, project)
        self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["stale"])
        self.teammate({TAB: tab("BOB")}, "Bob's tab")
        self.pull()
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}").get_json()["stale"]["files"], [TAB])
        approved = client.post(f"/api/v1/runs/{run_id}/approve")
        self.assertEqual((approved.status_code, approved.get_json()["stale"]["commits"][0]["subject"]), (202, "Bob's tab"))
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual([d["files"] for d in self.events(run, "plan.stale")], [[TAB]])
        # Committing one's own earlier work changes the commit but no file: nothing to report.
        second = self.plan(client, project)
        git(self.mine, "add", "-A")
        git(self.mine, "commit", "-q", "-m", "the feature")
        self.assertIsNone(client.post(f"/api/v1/runs/{second}/approve").get_json()["stale"])
        self.wait_settled(client, second)


class FolderStates(LinkedModule):
    def conflict(self):
        self.teammate({TAB: tab("BOB")})
        (self.mine / TAB).write_text(tab("ALICE"))
        git(self.mine, "commit", "-qam", "mine")
        with self.assertRaises(Exception):
            git(self.mine, "pull", "-q", "--no-rebase")

    def test_unresolved_conflicts_refuse_runs_download_preview_and_edits(self):
        client = self.make_client({"replay": Scripted()})
        project = self.link(client)
        planned = self.plan(client, project)
        self.conflict()
        changes = client.get(f"/api/v1/projects/{project}/changes").get_json()
        self.assertIn({"path": TAB, "status": "conflicted"}, changes["changes"])
        self.assertEqual(changes["conflicts"], [TAB])
        for answer in (client.get(f"/api/v1/projects/{project}/download"), client.post(f"/api/v1/projects/{project}/preview"),
                       client.post("/api/v1/runs", json={"goal": "x", "project_id": project}), client.post(f"/api/v1/runs/{planned}/approve"),
                       client.put(f"/api/v1/projects/{project}/files/{TAB}", json={"content": tab("x")})):
            self.assertEqual(answer.status_code, 409, answer.request.path)
            self.assertEqual(answer.get_json()["error"]["code"], "unresolved_conflicts")
            self.assertIn(TAB, answer.get_json()["error"]["message"])

    def test_a_missing_folder_is_reported_and_never_made_again(self):
        client = self.make_client({"replay": Scripted()})
        project = self.link(client)
        self.mine.rename(self.outside / "moved")
        self.assertTrue(client.get(f"/api/v1/projects/{project}").get_json()["folder_missing"])
        self.assertEqual(client.get("/api/v1/projects").status_code, 200)
        refused = client.post("/api/v1/runs", json={"goal": "Add x", "project_id": project})
        self.assertEqual((refused.status_code, refused.get_json()["error"]["code"]), (409, "folder_missing"))
        self.assertIn("folder is missing", refused.get_json()["error"]["message"])
        self.assertFalse(self.mine.exists())

    def test_hidden_files_are_among_the_changes_and_caches_are_not(self):
        client = self.make_client({"replay": Scripted()})
        project = self.link(client)
        (self.mine / ".env").write_text("KEY=1\n")
        (self.mine / ".DS_Store").write_text("x")
        (self.mine / "engine" / "__pycache__").mkdir(exist_ok=True)
        (self.mine / "engine" / "__pycache__" / "m.pyc").write_text("x")
        self.assertEqual(client.get(f"/api/v1/projects/{project}/changes").get_json()["changes"], [{"path": ".env", "status": "added"}])
        self.assertIn("+KEY=1", client.get(f"/api/v1/projects/{project}/diff?path=.env").data.decode())


class ManualEdits(LinkedModule):
    def test_a_save_made_from_an_older_version_is_refused(self):
        client = self.make_client({"replay": Scripted()})
        project = self.link(client)
        opened = client.get(f"/api/v1/projects/{project}/files/{TAB}")
        self.teammate({TAB: tab("BOB")})
        self.pull()
        url = f"/api/v1/projects/{project}/files/{TAB}"
        stale = client.put(url, json={"content": tab("ALICE"), "base_hash": opened.headers["X-File-Hash"]})
        self.assertEqual((stale.status_code, stale.get_json()["error"]["code"]), (409, "file_changed"))
        self.assertIn("BOB", (self.mine / TAB).read_text())
        # From the version on disk it is saved, checked and can be undone, although the project has no run yet.
        fresh = client.put(url, json={"content": tab("BOB, ALICE"), "base_hash": client.get(url).headers["X-File-Hash"]})
        self.assertEqual(fresh.status_code, 200, fresh.get_json())
        self.assertEqual(fresh.get_json()["hash"], client.get(url).headers["X-File-Hash"])
        self.assertTrue(fresh.get_json()["checks"]["passed"])
        self.assertEqual(client.post(f"/api/v1/projects/{project}/revert-edit", json={"edit": fresh.get_json()["edit"]}).status_code, 200)
        self.assertIn('"BOB"', (self.mine / TAB).read_text())
        self.assertEqual(client.put(url, json={"content": "x = 1\n", "base_hash": ""}).status_code, 409)  # "" expects a new file
        self.assertEqual(client.put(url, json={"content": tab("old client")}).status_code, 200)  # no hash: as before

    def test_the_run_route_checks_the_version_too(self):
        client = self.make_client({"replay": Scripted(on_build=lambda _: reply({"engine/extra.py": "X = 1\n"}))})
        run = self.build(client, self.link(client))
        url = f"/api/v1/runs/{run['id']}/files/{TAB}"
        opened = client.get(url).headers["X-File-Hash"]
        (self.mine / TAB).write_text(tab("BOB"))
        self.assertEqual(client.put(url, json={"content": tab("ALICE"), "base_hash": opened}).status_code, 409)
        self.assertEqual(client.put(url, json={"content": tab("ALICE")}).status_code, 200)


class PreviewFollowsThePull(LinkedModule):
    def test_a_running_preview_shows_the_pulled_version(self):
        client = self.make_client({"replay": Scripted()})
        project = self.link(client)
        self.addCleanup(client.delete, f"/api/v1/projects/{project}/preview")
        base = f"/api/v1/projects/{project}/preview"
        first = client.post(base).get_json()
        self.assertEqual(first["state"], "running", first)
        section = next((self.mine / "templates" / "fragment").glob("*.html")).relative_to(self.mine)
        page = lambda info: urllib.request.urlopen(info["url"] + f"fragment/{section.stem}").read().decode()
        page(first)  # Flask keeps the template it rendered
        self.assertEqual(client.get(base).get_json()["url"], first["url"])
        self.teammate({section.as_posix(): (self.theirs / section).read_text() + "<p>BOBNEW</p>\n"})
        self.pull()
        self.assertIn("BOBNEW", page(client.get(base).get_json()))


if __name__ == "__main__":
    unittest.main()
