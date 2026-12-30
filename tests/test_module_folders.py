"""Module folders: in the platform (created or uploaded, downloaded as a zip) or, through the API, a developer's own folder."""

import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from module_platform import build as build_module
from module_platform.workspaces import Snapshot, file_index, resolve_module_path
from test_build import BROKEN, DEAD, Scripted, reply
from test_projects import ENGINE
from test_workflow import PROJECT_ROOT, Helpers, Tweaked


def git(folder, *args):
    return subprocess.run(["git", "-c", "user.name=Dev", "-c", "user.email=dev@example.com", *args], cwd=folder,
                          capture_output=True, text=True, check=True).stdout


class FolderRules(unittest.TestCase):
    def test_folder_must_be_a_real_place_outside_the_platform(self):
        outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, outside, True)
        path, existing = resolve_module_path(str(outside / "Gas_Laws"), [PROJECT_ROOT])
        self.assertEqual((path.name, existing), ("Gas_Laws", False))
        for bad, why in ((str(PROJECT_ROOT / "modules" / "x"), "outside the platform"), ("relative/x", "absolute"),
                         (str(outside / "missing" / "x"), "parent folder"), (str(Path.home()), "home folder"),
                         (str(PROJECT_ROOT.parent), "outside the platform"), ("", "required")):
            with self.assertRaises(ValueError, msg=bad) as caught:
                resolve_module_path(bad, [PROJECT_ROOT])
            self.assertIn(why, str(caught.exception))

    def test_snapshot_undoes_only_what_the_change_wrote(self):
        module = Path(tempfile.mkdtemp())
        records = Path(tempfile.mkdtemp())
        (module / "a.py").write_text("a = 1\n")
        (module / "mine.txt").write_text("developer's notes\n")
        snapshot = Snapshot(records / "snapshot")
        snapshot.begin()
        snapshot.record(module, ["a.py", "new.py"])
        (module / "a.py").write_text("a = 2\n")
        (module / "new.py").write_text("x = 1\n")
        (module / "mine.txt").write_text("edited meanwhile\n")
        self.assertEqual(snapshot.restore(module), ["a.py", "new.py"])
        self.assertEqual((module / "a.py").read_text(), "a = 1\n")
        self.assertFalse((module / "new.py").exists())
        self.assertEqual((module / "mine.txt").read_text(), "edited meanwhile\n")
        self.assertFalse(snapshot.active)

    def test_module_runs_with_its_own_environment_when_it_has_one(self):
        import sys
        from module_platform.layout import python_for, requirement_imports

        module = Path(tempfile.mkdtemp()) / "Mod"
        module.mkdir()
        self.assertEqual(python_for(module), sys.executable)
        (module / "requirements.txt").write_text("Flask==3.1\nscikit-learn==1.9\ngunicorn==26\n# comment\n")
        self.assertEqual(requirement_imports(module), ["flask", "sklearn"])
        python = module / ".venv" / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
        python.parent.mkdir(parents=True)
        python.write_text("")
        self.assertEqual(python_for(module), str(python))

    def test_file_index_summarises_without_reading_everything(self):
        module = Path(tempfile.mkdtemp())
        (module / "engine").mkdir()
        (module / "engine" / "model.py").write_text('"""Fits the model."""\ndef fit():\n    pass\nclass Engine:\n    pass\n')
        (module / "data.csv").write_text("x\n1\n")
        index = file_index(module)
        self.assertIn("engine/model.py", index)
        self.assertIn("Fits the model.; defines fit, Engine", index)
        self.assertIn("data and images (not readable): 1 file(s)", index)


class InPlatformTests(Helpers):
    """Create a module or upload an existing one; agents change the platform's copy; download it as a zip."""

    def upload(self, client, files, name=""):
        from io import BytesIO
        data = {"name": name, "files": [(BytesIO(content), path) for path, content in files.items()]}
        return client.post("/api/v1/projects/upload", data=data, content_type="multipart/form-data")

    def finish(self, client, run_id):
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        return self.wait_settled(client, run_id)

    def start(self, client, project_id, goal):
        run = client.post("/api/v1/runs", json={"goal": goal, "project_id": project_id}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": goal})
        return run["id"]

    def test_created_module_is_named_after_the_project_and_downloads_as_a_runnable_zip(self):
        import io
        import zipfile

        client = self.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Gas Laws"}).get_json()
        self.assertFalse(project["external"])
        self.assertEqual(Path(project["module_dir"]).name, "Gas_Laws")
        run_id = self.start(client, project["id"], "Build the module")
        run = self.finish(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        response = client.get(f"/api/v1/projects/{project['id']}/download")
        self.assertEqual(response.status_code, 200)
        self.assertIn('filename="Gas_Laws.zip"', response.headers["Content-Disposition"])
        names = zipfile.ZipFile(io.BytesIO(response.data)).namelist()
        self.assertTrue(all(n.startswith("Gas_Laws/") for n in names))
        for expected in ("Gas_Laws/flask_app.py", "Gas_Laws/command.txt", "Gas_Laws/templates/index.html", f"Gas_Laws/{ENGINE}"):
            self.assertIn(expected, names)
        self.assertFalse(any("__pycache__" in n or "/." in n for n in names))

        # changes are measured against the first build
        self.assertEqual(client.get(f"/api/v1/projects/{project['id']}/changes").get_json()["changes"], [])
        provider_edit = client.put(f"/api/v1/runs/{run_id}/files/{ENGINE}", json={"content": "def fit_line(xs, ys):\n    return 2.0, 1.0\n"})
        self.assertEqual(provider_edit.status_code, 200)
        changes = client.get(f"/api/v1/projects/{project['id']}/changes").get_json()
        self.assertEqual((changes["since"], changes["changes"]), ("first build", [{"path": ENGINE, "status": "modified"}]))
        self.assertIn("+    return 2.0, 1.0", client.get(f"/api/v1/projects/{project['id']}/diff?path={ENGINE}").data.decode())

    def test_uploaded_folder_is_copied_cleaned_and_extended_as_a_feature(self):
        maker = self.make_client({"replay": Tweaked()})
        made = maker.post("/api/v1/projects", json={"name": "Made"}).get_json()
        self.finish(maker, self.start(maker, made["id"], "Build the module"))
        source = Path(made["module_dir"])
        files = {f"Pendulum/{p.relative_to(source).as_posix()}": p.read_bytes() for p in source.rglob("*") if p.is_file()}
        files["Pendulum/.git/config"] = b"[core]"
        files["Pendulum/engine/__pycache__/x.pyc"] = b"x"
        files["Pendulum/.DS_Store"] = b"x"

        client = self.make_client({"replay": Tweaked()})
        response = self.upload(client, files)
        self.assertEqual(response.status_code, 201, response.get_json())
        project = response.get_json()
        self.assertEqual(project["name"], "Pendulum")
        self.assertTrue(project["has_module"])
        module = Path(project["module_dir"])
        self.assertTrue((module / ENGINE).is_file())
        self.assertFalse((module / ".git").exists() or (module / ".DS_Store").exists() or (module / "engine" / "__pycache__").exists())
        changes = client.get(f"/api/v1/projects/{project['id']}/changes").get_json()
        self.assertEqual((changes["since"], changes["changes"]), ("upload", []))
        run = client.get(f"/api/v1/runs/{self.start(client, project['id'], 'Add a bootstrap tab')}").get_json()
        self.assertEqual(run["kind"], "feature")
        self.wait_settled(client, run["id"])

    def test_uploaded_module_takes_a_direct_change_without_a_plan(self):
        maker = self.make_client({"replay": Tweaked()})
        made = maker.post("/api/v1/projects", json={"name": "Made"}).get_json()
        self.finish(maker, self.start(maker, made["id"], "Build the module"))
        source = Path(made["module_dir"])
        files = {f"Pendulum/{p.relative_to(source).as_posix()}": p.read_bytes() for p in source.rglob("*") if p.is_file()}
        new_tab = "def layout(engine):\n    return {'title': 'Fit', 'controls': ['x'], 'plots': ['p']}\n"
        provider = Scripted(on_revision=lambda content: reply({"tabs/train_tab.py": new_tab}))
        client = self.make_client({"replay": provider})
        project = self.upload(client, files).get_json()
        run = client.post("/api/v1/runs", json={"goal": "Rename the train tab", "project_id": project["id"], "mode": "change"}).get_json()
        self.assertEqual((run["kind"], run["stage"], run["status"]), ("change", "review", "ready_for_review"))
        self.assertEqual(client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Rename the train tab to Fit"}).status_code, 202)
        done = self.wait_settled(client, run["id"])
        self.assertEqual(done["status"], "ready_for_review", done["events"][-3:])
        self.assertIn("revision.completed", [e["type"] for e in done["events"]])
        self.assertEqual(provider.builder_calls, ["revision", "tests"])  # no planning agents, no design; a test of the change is asked for once
        prompt = next(r for r in reversed(provider.requests) if r.metadata.get("key") == "file_set:revision").messages[0]["content"]
        self.assertIn("written outside the platform", prompt)
        changes = client.get(f"/api/v1/projects/{project['id']}/changes").get_json()["changes"]
        self.assertIn({"path": "tabs/train_tab.py", "status": "modified"}, changes)

    def test_zip_upload_and_unsafe_uploads(self):
        import io
        import zipfile

        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("Kinetics/kinetics.py", "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div())\n")
            archive.writestr("__MACOSX/Kinetics/._kinetics.py", "junk")
        client = self.make_client({"replay": Tweaked()})
        project = self.upload(client, {"Kinetics.zip": buffer.getvalue()}).get_json()
        self.assertEqual((project["name"], project["entry"], project["files"]), ("Kinetics", "kinetics.py", 1))
        self.assertEqual(self.upload(client, {"../evil.py": b"x"}).status_code, 400)
        self.assertEqual(self.upload(client, {"a/.git/config": b"x"}).status_code, 400)  # nothing left to import
        self.assertEqual(self.upload(client, {"bad.zip": b"not a zip"}).status_code, 400)


class FlaskAppTests(unittest.TestCase):
    def test_python_flask_app_starts_the_page_and_the_bokeh_server(self):
        import os
        import re
        import signal
        import sys
        import time
        import urllib.request
        from module_platform.layout import scaffold

        module = Path(tempfile.mkdtemp()) / "Demo"
        (module / "templates" / "fragment").mkdir(parents=True)
        (module / "Demo.py").write_text("from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hi'))\n")
        (module / "templates" / "index.html").write_text("<html><body>{{ script | safe }}</body></html>")
        (module / "templates" / "fragment" / "about.html").write_text("<h2>About</h2>")
        self.assertEqual(scaffold(module), ["flask_app.py", "command.txt"])
        port = _free_port()
        env = {**os.environ, "PORT": str(port), "BROWSER": "true"}  # BROWSER=true: no real browser window in tests
        env.pop("BOKEH_URL", None)
        process = subprocess.Popen([sys.executable, "flask_app.py"], cwd=module, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                   start_new_session=True)
        self.addCleanup(lambda: process.poll() is None and (os.killpg(process.pid, signal.SIGKILL) if hasattr(os, "killpg") else process.kill()))
        page = ""
        for _ in range(80):
            try:
                page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1).read().decode()
                break
            except OSError:
                time.sleep(0.25)
        app_url = re.search(r"bokeh-absolute-url=(http://127\.0\.0\.1:\d+/Demo)", page)
        self.assertTrue(app_url, page[:300])
        for _ in range(80):
            try:
                self.assertEqual(urllib.request.urlopen(app_url.group(1), timeout=1).status, 200)
                break
            except OSError:
                time.sleep(0.25)
        else:
            self.fail("the Bokeh server did not start")
        if sys.platform == "win32":  # no signal to catch there: closing the window ends both processes
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True, check=True)
        else:
            process.send_signal(signal.SIGTERM)  # a kill or a closed terminal; Ctrl+C (SIGINT) exits the same way
        process.wait(timeout=15)
        time.sleep(1)
        with self.assertRaises(OSError):
            urllib.request.urlopen(app_url.group(1), timeout=1)

    def test_the_start_script_does_not_build_the_app_to_see_whether_it_is_there(self):
        """Live, 2026-12-29: it asked up to 120 times with one second for the answer, and Bokeh builds the app for each; a module of seven seconds stayed blank."""
        import os
        import re
        import signal
        import sys
        import urllib.request
        from module_platform.layout import ASKS_THE_APP, ASKS_THE_SERVER, NO_LOOKUP, scaffold

        module = Path(tempfile.mkdtemp()) / "Demo"
        (module / "templates").mkdir(parents=True)
        (module / "Demo.py").write_text("import time\nfrom bokeh.io import curdoc\nfrom bokeh.models import Div\nopen('built.txt', 'a').write('x')\ntime.sleep(2)\n"
                                        "curdoc().add_root(Div(text='hi'))\n")
        (module / "templates" / "index.html").write_text("<html><body>{{ script | safe }}</body></html>")
        scaffold(module)
        start = module / "flask_app.py"
        now = start.read_text(encoding="utf-8")
        start.write_text(now.replace(ASKS_THE_SERVER, ASKS_THE_APP).replace(NO_LOOKUP, ""), encoding="utf-8")  # as modules made before have it
        self.assertEqual((scaffold(module), start.read_text(encoding="utf-8"), scaffold(module)), (["flask_app.py"], now, []))
        port = _free_port()
        env = {**os.environ, "PORT": str(port), "BROWSER": "true", "PYTHONUNBUFFERED": "1"}
        env.pop("BOKEH_URL", None)
        process = subprocess.Popen([sys.executable, "flask_app.py"], cwd=module, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(lambda: process.poll() is None and (os.killpg(process.pid, signal.SIGKILL) if hasattr(os, "killpg") else subprocess.run(
            ["taskkill", "/F", "/T", "/PID", str(process.pid)], capture_output=True)))
        self.assertTrue(any("Module running at" in line for line in iter(process.stdout.readline, "")))
        self.assertFalse((module / "built.txt").exists())
        page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=30).read().decode()
        urllib.request.urlopen(re.search(r"bokeh-absolute-url=(http://127\.0\.0\.1:\d+/Demo)", page)[1], timeout=60).read()
        self.assertEqual((module / "built.txt").read_text(), "x")


def _free_port():
    import socket
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class ExternalFolderTests(Helpers):
    def setUp(self):
        self.outside = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.outside, True)

    def project(self, client, folder, name=""):
        response = client.post("/api/v1/projects", json={"name": name, "module_path": str(folder)})
        self.assertEqual(response.status_code, 201, response.get_json())
        return response.get_json()

    def plan(self, client, project_id, goal="Build the module"):
        run = client.post("/api/v1/runs", json={"goal": goal, "project_id": project_id}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": goal})
        if self.wait_settled(client, run["id"])["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run["id"])
        return run["id"]

    def build(self, client, project_id, goal="Build the module"):
        run_id = self.plan(client, project_id, goal)
        approved = client.post(f"/api/v1/runs/{run_id}/approve")
        assert approved.status_code == 202, approved.get_json()
        return run_id, self.wait_settled(client, run_id)

    def test_new_module_is_built_in_its_own_folder_and_runs_on_its_own(self):
        client = self.make_client({"replay": Tweaked()})
        folder = self.outside / "Pendulum_SINDy"
        project = self.project(client, folder)
        self.assertEqual((project["name"], project["external"], project["module_dir"]), ("Pendulum_SINDy", True, str(folder.resolve())))
        run_id, run = self.build(client, project["id"])
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertTrue((folder / ENGINE).is_file())
        self.assertTrue((folder / "templates" / "index.html").is_file())
        written = next(e for e in run["events"] if e["type"] == "build.files_written")
        self.assertEqual(written["data"]["scaffolded"], ["templates/base.html", "static/css/module.css", "flask_app.py", "command.txt"])
        self.assertIn("python3 flask_app.py", (folder / "command.txt").read_text())
        self.assertIn('ENTRY = "pendulum_sindy.py"', (folder / "flask_app.py").read_text())
        self.assertFalse((folder / ".git").exists(), "the platform must never create commits in a module folder")
        self.assertFalse(any(p.name.startswith("preview") for p in folder.iterdir()))
        summary = client.get(f"/api/v1/projects/{project['id']}").get_json()
        self.assertEqual((summary["entry"], summary["has_page"]), ("pendulum_sindy.py", True))

        self.assertEqual(client.delete(f"/api/v1/projects/{project['id']}").status_code, 200)
        self.assertTrue((folder / ENGINE).is_file(), "deleting a project never deletes the developer's module folder")

    def test_two_projects_cannot_share_a_folder_and_bad_folders_are_refused(self):
        client = self.make_client({"replay": Tweaked()})
        self.project(client, self.outside / "A", "First")
        self.assertEqual(client.post("/api/v1/projects", json={"name": "Second", "module_path": str(self.outside / "A")}).status_code, 400)
        self.assertEqual(client.post("/api/v1/projects", json={"name": "Inside", "module_path": str(PROJECT_ROOT / "x")}).status_code, 400)
        checked = client.post("/api/v1/module-folder", json={"module_path": str(self.outside / "B")}).get_json()
        self.assertEqual((checked["exists"], checked["has_files"]), (False, False))

    def test_existing_module_is_extended_and_a_failed_change_touches_nothing_else(self):
        class BreaksEngine(Scripted):
            def generate(inner, request):
                key = request.metadata.get("key", "")
                if key == "file_set:repair":
                    return reply({ENGINE: DEAD}, "still broken")
                if key == "file_set:build":
                    response = super().generate(request)
                    for item in response.structured_output["artifact"]["files"]:
                        if item["path"] == ENGINE:
                            item["content"] = DEAD
                    return response
                return super().generate(request)

        # A module that exists before the platform sees it: built elsewhere, then opened as a project.
        maker = self.make_client({"replay": Tweaked()})
        source = self.outside / "Made"
        self.build(maker, self.project(maker, source)["id"])
        folder = self.outside / "Existing"
        shutil.copytree(source, folder)
        (folder / "NOTES.md").write_text("developer's own file\n")
        good = (folder / ENGINE).read_text()

        client = self.make_client({"replay": BreaksEngine()})
        project = self.project(client, folder)
        run_id, run = self.build(client, project["id"], "Add a bootstrap tab")
        self.assertEqual(run["kind"], "feature")
        self.assertEqual(run["status"], "needs_review")
        self.assertEqual((folder / ENGINE).read_text(), good)
        self.assertEqual((folder / "NOTES.md").read_text(), "developer's own file\n")
        restored = next(e for e in run["events"] if e["type"] == "module.restored")
        self.assertIn(ENGINE, restored["data"]["files"])
        self.assertNotIn("NOTES.md", restored["data"]["files"])

    def test_a_failed_feature_is_diagnosed_and_continued_from_its_attempt(self):
        """Live failure (SINDy bootstrap, 2026-12-10): a rolled-back feature left the developer with only "try again".
        Now the Builder diagnoses it, the card offers to continue, and the attempt is picked up instead of redone."""
        from module_platform.providers.base import ModelResponse
        import json

        class Diagnosed(Scripted):
            fixed = None

            def generate(inner, request):
                key = request.metadata.get("key", "")
                if key == "diagnosis":
                    data = {"message": "found it", "question": None, "handoff_summary": "found it", "artifact": {
                        "cause": "fit_line returns zeros instead of the least-squares line.", "at_fault": "code",
                        "fix": "In engine/model.py, compute slope and intercept with least squares.", "files": [ENGINE]}}
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                if key == "file_set:repair":
                    inner.requests.append(request)
                    return reply({ENGINE: inner.fixed or DEAD}, "repair")
                if key == "file_set:build":
                    response = super().generate(request)
                    for item in response.structured_output["artifact"]["files"]:
                        if item["path"] == ENGINE:
                            item["content"] = DEAD
                    return response
                return super().generate(request)

        maker = self.make_client({"replay": Tweaked()})
        source = self.outside / "Made"
        self.build(maker, self.project(maker, source)["id"])
        folder = self.outside / "Existing"
        shutil.copytree(source, folder)
        good = (folder / ENGINE).read_text()

        provider = Diagnosed()
        client = self.make_client({"replay": provider})
        run_id, run = self.build(client, self.project(client, folder)["id"], "Add a bootstrap tab")
        self.assertEqual(run["status"], "needs_review")
        self.assertEqual((folder / ENGINE).read_text(), good)  # rolled back
        restored = next(e for e in run["events"] if e["type"] == "module.restored")
        self.assertEqual((Path(restored["data"]["attempt"]) / ENGINE).read_text(), DEAD)  # the attempt is kept
        detail = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertTrue(detail["can_retry"])
        self.assertEqual(detail["recovery"]["kind"], "feature_rolled_back")
        self.assertIn("fit_line returns zeros", detail["recovery"]["reason"])
        self.assertEqual(detail["recovery"]["actions"][0]["label"], "Keep going")

        provider.fixed = good + "\n# fixed after the diagnosis\n"
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry", json={"note": "Use numpy.polyfit."}).status_code, 202)
        done = self.wait_settled(client, run_id)
        self.assertEqual(done["status"], "ready_for_review", [e["type"] for e in done["events"]][-8:])
        self.assertIn("build.completed", [e["type"] for e in done["events"]])
        self.assertTrue((folder / ENGINE).read_text().endswith("# fixed after the diagnosis\n"))
        repair_prompt = next(r for r in reversed(provider.requests) if r.metadata.get("key") == "file_set:repair").messages[0]["content"]
        self.assertIn("least squares", repair_prompt)       # the diagnosis reaches the repair
        self.assertIn("Use numpy.polyfit.", repair_prompt)  # and so does the developer's note
        self.assertIsNone(client.get(f"/api/v1/runs/{run_id}").get_json()["recovery"])

    def test_a_second_platform_process_cannot_build_the_same_module(self):
        """Live (2026-12-10): two servers on the same data built one project at once; the claim lived only in memory."""
        import json
        import os
        client = self.make_client({"replay": Tweaked()})
        project = self.project(client, self.outside / "Locked")
        run_id = self.plan(client, project["id"])
        records = self.data_root / "workspaces" / "projects" / project["id"]  # the platform's records, not the module
        records.mkdir(parents=True, exist_ok=True)
        lock = records / "build.lock"
        lock.write_text(json.dumps({"pid": os.getppid(), "run_id": "otherrun"}), encoding="utf-8")  # a live process
        refused = client.post(f"/api/v1/runs/{run_id}/approve")
        self.assertEqual(refused.status_code, 400)
        self.assertIn("another platform process", refused.get_json()["error"]["message"])
        lock.write_text(json.dumps({"pid": 999999, "run_id": "gone"}), encoding="utf-8")  # a process that no longer runs
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/approve").status_code, 202)
        self.assertEqual(self.wait_settled(client, run_id)["status"], "ready_for_review")
        import time
        for _ in range(200):  # released just after the run's last event
            if not lock.exists():
                break
            time.sleep(0.01)
        self.assertFalse(lock.exists())

    def test_git_is_read_only_and_uncommitted_work_is_reported(self):
        client = self.make_client({"replay": Tweaked()})
        folder = self.outside / "repo" / "Gas_Laws"
        folder.mkdir(parents=True)
        (folder / "README.md").write_text("# Gas laws\n")
        git(folder.parent, "init", "-q")
        git(folder.parent, "add", "-A")
        git(folder.parent, "commit", "-q", "-m", "start")
        (folder / "README.md").write_text("# Gas laws\nwork in progress\n")
        project = self.project(client, folder)
        changes = client.get(f"/api/v1/projects/{project['id']}/changes").get_json()
        self.assertTrue(changes["repo"])
        self.assertEqual(changes["changes"], [{"path": "README.md", "status": "modified"}])
        diff = client.get(f"/api/v1/projects/{project['id']}/diff?path=README.md").data.decode()
        self.assertIn("+work in progress", diff)

        run_id, run = self.build(client, project["id"])
        types = [e["type"] for e in run["events"]]
        self.assertIn("module.uncommitted", types)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertEqual(git(folder.parent, "rev-list", "--count", "HEAD").strip(), "1", "the platform must not commit")
        listed = {c["path"]: c["status"] for c in client.get(f"/api/v1/projects/{project['id']}/changes").get_json()["changes"]}
        self.assertEqual(listed[ENGINE], "added")
        self.assertIn(f"+++ b/{ENGINE}", client.get(f"/api/v1/projects/{project['id']}/diff?path={ENGINE}").data.decode())

    def test_large_module_change_reads_only_the_chosen_files(self):
        original = build_module.READ_ALL_LIMIT
        build_module.READ_ALL_LIMIT = 100
        self.addCleanup(setattr, build_module, "READ_ALL_LIMIT", original)
        provider = Scripted(on_revision=lambda content: reply({"tabs/train_tab.py": "def layout(engine):\n    return {'title': 'Train', 'controls': ['x'], 'plots': ['p']}\n"}))
        client = self.make_client({"replay": provider})
        project = self.project(client, self.outside / "Big")
        run_id, run = self.build(client, project["id"])
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Rename the train tab title"}).status_code, 202)
        run = self.wait_settled(client, run_id)
        picked = next(e for e in run["events"] if e["type"] == "build.files_read")
        self.assertEqual(picked["data"]["paths"], ["tabs/train_tab.py", "tests/test_ui_contracts.py"])
        prompt = provider.requests[-1].messages[0]["content"] if provider.requests[-1].metadata.get("key") == "file_set:revision" else \
            next(r for r in reversed(provider.requests) if r.metadata.get("key") == "file_set:revision").messages[0]["content"]
        self.assertIn("--- tabs/train_tab.py", prompt)
        self.assertNotIn("--- engine/sindy_model.py", prompt)
        self.assertIn("File map of the whole module", prompt)


if __name__ == "__main__":
    unittest.main()


class VisualReviewTests(Helpers):
    """After the checks pass the Designer reviews screenshots and the Builder fixes what it found, once."""

    start, finish = InPlatformTests.start, InPlatformTests.finish

    def test_designer_review_leads_to_one_checked_fix(self):
        import json as _json
        from module_platform.providers.base import ModelResponse

        fixed_story = '<div class="sv-page"><h2>A shorter title</h2></div>\n'

        class Fake(Scripted):
            def generate(inner, request):
                if request.metadata.get("key") == "visual_review":
                    content = request.messages[0]["content"]
                    if "after your last look" in content[0]["text"]:  # the look after the fix: it is gone
                        inner.relook = content[0]["text"]
                        data = {"message": "Fixed.", "question": None, "handoff_summary": "fixed", "artifact": {"verdict": "looks_right", "issues": []}}
                        return ModelResponse(text=_json.dumps(data), structured_output=data, usage={})
                    inner.review = content
                    data = {"message": "One issue.", "question": None, "handoff_summary": "1 issue", "artifact": {"verdict": "fix", "issues": [
                        {"where": "page", "problem": "The storyline title is cut off.", "fix": "templates/fragment/storyline.html: shorten the title"}]}}
                    return ModelResponse(text=_json.dumps(data), structured_output=data, usage={})
                return super().generate(request)

        provider = Fake()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": fixed_story})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        shot = Path(tempfile.mkdtemp()) / "page.jpg"
        shot.write_bytes(b"jpeg")
        captured = []

        def screenshots(run, out_dir, titles):
            captured.append(titles)
            return {"shots": [{"name": "page", "what": "the page", "path": str(shot)}], "console_errors": [],
                    "app_rendered": True, "missing_tabs": []}

        builder.screenshots = screenshots
        project = client.post("/api/v1/projects", json={"name": "Visual"}).get_json()
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        # looked at again after the fix, by the Designer, told what it had found
        self.assertEqual(captured, [["Train & Validate", "Test", "Predict"]] * 2)
        self.assertIn("The storyline title is cut off.", provider.relook)
        self.assertEqual([e["data"]["verdict"] for e in run["events"] if e["type"] == "visual.reviewed"], ["fix", "looks_right"])
        events = {e["type"]: e["data"] for e in run["events"]}
        self.assertTrue(events["visual.fixed"]["passed"])
        self.assertEqual((Path(project["module_dir"]) / "templates/fragment/storyline.html").read_text(), fixed_story)
        self.assertTrue(any(block.get("type") == "image" for block in provider.review))
        summary = [m["content"] for m in run["messages"] if m["role"] == "agent"][-1]
        self.assertIn("Visual review: 1 issue(s) found and fixed", summary)

    def test_squeezed_plots_are_measured_fixed_and_measured_again(self):
        """Live (damped pendulum, 2026-12-15): the root Tabs did not stretch, so every plot was 80-160px wide in a
        1280px app; the Designer's fix was never looked at again and the module shipped that way."""
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": "<div>fixed</div>\n"})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        squeezed = {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}
        wide = {"app_width": 1280, "root_width": 1240, "plots": 3, "widest_plot": 880, "past_right_edge": 0}
        looks = iter([{"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": squeezed}},
                      {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": wide}}])
        builder.screenshots = lambda run, out_dir, titles: next(looks)
        project = client.post("/api/v1/projects", json={"name": "Squeezed"}).get_json()
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        self.assertEqual(len([e for e in run["events"] if e["type"] == "visual.captured"]), 2)
        fix_request = [r for r in provider.requests if r.metadata.get("key") == "file_set:visual"][0]
        self.assertIn("widest is 160px of the 1280px", fix_request.messages[0]["content"])
        self.assertIn('Tabs(..., sizing_mode=\"stretch_width\")', fix_request.messages[0]["content"])

    def test_the_design_kit_stretches_the_root_tabs(self):
        from bokeh.document import Document
        from bokeh.models import Div, Row, TabPanel, Tabs
        from module_platform.design_kit import MODULE_THEME
        space: dict = {}
        exec(MODULE_THEME, space)
        doc, tabs = Document(), Tabs(tabs=[TabPanel(child=Div(text="x"), title="A")])
        doc.theme = space["THEME"]
        doc.add_root(tabs)
        self.assertEqual(tabs.sizing_mode, "stretch_width")
        # One tab with three fixed readouts in a row made every tab run past the right edge below 1400 px (live, 2026-12-28).
        # Bokeh's own rule is `:host(.bk-above)`: a plain `:host` never won against it (test_browser_close measures it).
        self.assertIn(":host(.bk-above), :host(.bk-below) { grid-template-columns: minmax(0, 1fr); }", tabs.stylesheets[0])
        readouts = Row(Div(text="a", width=320), Div(text="b", width=320))
        doc.add_root(readouts)
        self.assertIn(".bk-Div, .bk-Figure, .bk-DataTable { flex-shrink: 1; min-width: 0; }", readouts.stylesheets[0])

    def test_an_app_that_does_not_draw_is_fixed_and_looked_at_again(self):
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": "<div>fixed</div>\n"})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        looks = iter([{"shots": [], "console_errors": ["a: expected a 2D array, not undefined"], "app_rendered": False, "missing_tabs": []},
                      {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": []}])
        builder.screenshots = lambda run, out_dir, titles: next(looks)
        project = client.post("/api/v1/projects", json={"name": "Blank"}).get_json()
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        captured = [e["data"] for e in run["events"] if e["type"] == "visual.captured"]
        self.assertEqual([c["app_rendered"] for c in captured], [False, True])
        fix_request = [r for r in provider.requests if r.metadata.get("key") == "file_set:visual"][0]
        self.assertIn("expected a 2D array", fix_request.messages[0]["content"])
        summary = next(m["content"] for m in reversed(run["messages"]) if "Visual review" in m["content"])
        self.assertIn("1 issue(s) found and fixed", summary)

    def test_a_fix_that_stops_the_app_drawing_is_undone(self):
        """Live (MCMC, 2026-12-15): a visual fix passed the tests but its colour column made BokehJS throw
        "invalid color array"; two more rounds could not fix it and the module shipped blank."""
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": "<div>broken look</div>\n"})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        squeezed = {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}
        looks = iter([{"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": squeezed}},
                      {"shots": [], "console_errors": ["Error rendering Bokeh items: Error: invalid color array"],
                       "app_rendered": False, "missing_tabs": []},
                      {"shots": [], "console_errors": ["Error rendering Bokeh items: Error: invalid color array"],
                       "app_rendered": False, "missing_tabs": []}])
        builder.screenshots = lambda run, out_dir, titles: next(looks)
        project = client.post("/api/v1/projects", json={"name": "Undone"}).get_json()
        story = Path(project["module_dir"]) / "templates/fragment/storyline.html"
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        self.assertEqual(len([e for e in run["events"] if e["type"] == "visual.captured"]), 3)  # its repair did not help either
        restored = [e["data"]["why"] for e in run["events"] if e["type"] == "module.restored"]
        self.assertTrue(any("browser" in why and "invalid color array" in why for why in restored), restored)
        self.assertNotEqual(story.read_text(), "<div>broken look</div>\n")
        summary = next(m["content"] for m in reversed(run["messages"]) if "Visual review" in m["content"])
        self.assertIn("so it was undone", summary)

    def test_a_fix_that_breaks_the_app_is_repaired_before_it_is_undone(self):
        """Live (random walk, 2026-12-28): one label with a name where a number belongs threw away five right corrections."""
        provider, texts = Scripted(), iter(["<div>broken look</div>\n", "<div>good look</div>\n"])
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": next(texts)})
        client = self.make_client({"fake": provider})
        fine = {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": []}
        looks = iter([{**fine, "layout": {"Simulate": {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}}},
                      {**fine, "app_rendered": False, "console_errors": ['Label(p1728).x given invalid value: "theory"']}, fine])
        client.application.extensions["module_foundry"]["builder"].screenshots = lambda run, out_dir, titles: next(looks)
        project = client.post("/api/v1/projects", json={"name": "Repaired"}).get_json()
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        self.assertEqual("ready_for_review", run["status"], run["events"][-4:])
        self.assertEqual("<div>good look</div>\n", (Path(project["module_dir"]) / "templates/fragment/storyline.html").read_text())
        self.assertFalse([e for e in run["events"] if e["type"] == "module.restored" and "visual" in e["data"]["why"]])
        asked = [r.messages[0]["content"] for r in provider.requests if r.metadata.get("key") == "file_set:visual"]
        self.assertIn('given invalid value: "theory"', asked[1])

    def test_the_browsers_own_file_input_text_is_not_an_issue(self):
        """Live (Bayesian regression): the native file input showed the machine's language and the Designer asked to fix it twice."""
        from module_platform import visual
        from module_platform.build import NATIVE_TEXT, REVIEW_FORMAT
        self.assertIn('locale="en-US"', visual.CAPTURE)
        self.assertIn("file input", REVIEW_FORMAT)
        self.assertTrue(NATIVE_TEXT.search("The file input shows Vietnamese button and placeholder text"))
        self.assertTrue(NATIVE_TEXT.search("Train tab: upload control text is in the wrong language"))
        self.assertFalse(NATIVE_TEXT.search("The upload tab's plot has no axis labels"))

    def test_a_feature_still_goes_back_whole_after_a_visual_fix(self):
        """A visual fix began its own snapshot in the feature's folder, wiping the feature's: a feature undone after
        it would have kept every file the feature wrote before the fix."""
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": "<div>fixed look</div>\n"})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        builder.screenshots = None
        project = client.post("/api/v1/projects", json={"name": "Whole"}).get_json()
        self.assertEqual(self.finish(client, self.start(client, project["id"], "Build the module"))["status"], "ready_for_review")
        module = Path(project["module_dir"])
        before = {p.relative_to(module).as_posix(): p.read_bytes() for p in module.rglob("*") if p.is_file()}
        squeezed = {"app_width": 1280, "root_width": 480, "plots": 3, "widest_plot": 160, "past_right_edge": 0}
        wide = {**squeezed, "root_width": 1240, "widest_plot": 880}
        looks = iter([{"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": squeezed}},
                      {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": wide}}])
        builder.screenshots = lambda run, out_dir, titles: next(looks)

        def crash(*args, **kwargs):
            raise RuntimeError("the Tester's service went away")

        builder._verify_healing = crash
        run = self.finish(client, self.start(client, project["id"], "Add a bootstrap tab"))
        self.assertEqual(run["kind"], "feature")
        self.assertIn("visual.fixed", [e["type"] for e in run["events"]])
        self.assertEqual(run["events"][-2]["data"].get("why"), "failed feature", run["events"][-3:])
        after = {p.relative_to(module).as_posix(): p.read_bytes() for p in module.rglob("*") if p.is_file()}
        self.assertEqual(sorted(after), sorted(before))
        self.assertEqual([k for k in before if before[k] != after[k]], [])

    def test_sliders_count_as_content_when_centering_is_measured(self):
        """Live (A/B testing module, 2026-12-22): four sliders on the left read as empty space, and a fix was asked for."""
        import re
        from module_platform import visual
        if not visual.available():
            self.skipTest("needs a browser")
        from playwright.sync_api import sync_playwright
        measure = re.search(r"MEASURE = r'''(.+?)'''", visual.CAPTURE, re.S)[1]
        part = lambda tag, kind, left, width, top=0: f"<{tag} class='{kind}' style='position:absolute;display:block;left:{left}px;top:{top}px;width:{width}px;height:100px'></{tag}>"
        page_of = lambda *parts: "<body style='margin:0'><div id='module-app' style='position:relative;width:1200px;height:400px'>" + "".join(parts) + "</div>"
        with sync_playwright() as p:
            browser = p.chromium.launch(**({"executable_path": visual.installed_browsers()[0]} if visual.installed_browsers() else {}))
            page = browser.new_page()

            def seen(*parts):
                page.set_content(page_of(*parts))
                return page.evaluate(measure)
            beside = seen(part("div", "noUi-target", 20, 300), part("canvas", "", 344, 836))
            under = seen(part("div", "noUi-target", 20, 340), part("canvas", "", 344, 836))
            above = seen(part("div", "noUi-target", 20, 340, 120), part("canvas", "", 344, 836))
            clipped = seen("<div style='position:absolute;width:320px;height:200px;overflow:hidden'>" + part("div", "noUi-target", 10, 320) + "</div>", part("canvas", "", 344, 836))
            browser.close()
        self.assertEqual((beside["left_gap"], beside["right_gap"], beside["widest_plot"], beside["cut_controls"]), (20, 20, 836, 0))
        self.assertEqual([m["cut_controls"] for m in (under, above, clipped)], [1, 0, 1])

    def test_the_capture_opens_the_first_listed_tab_too(self):
        """Live (pendulum feature, 2026-12-16): a feature's plan lists only its new tab; the capture skipped clicking the
        first listed tab, so it shot the module's Simulate tab twice and the Designer approved a tab it never saw."""
        from module_platform import visual
        loop = visual.CAPTURE[visual.CAPTURE.index("for index, title in enumerate(titles):"):]
        self.assertNotIn("if index:", loop[:loop.index("header.first.click")])

    def test_the_capture_hears_the_bokeh_server_from_the_start(self):
        """Live (logistic map, 2026-12-16): the reply listener was added after the page had opened Bokeh's websocket, so
        it heard nothing and every button waited the full 45 s: 190 s a capture instead of about 17 s."""
        from module_platform import visual
        self.assertLess(visual.CAPTURE.index('page.on("websocket"'), visual.CAPTURE.index("page.goto("))

    def test_skills_find_bokeh_models_with_a_selector_that_works(self):
        """`layout.select(ColumnDataSource)` raises "no attribute 'items'" on Bokeh 3.8; the rule said to use it."""
        from bokeh.layouts import column
        from bokeh.models import ColumnDataSource
        from bokeh.plotting import figure
        rule = (Path(__file__).resolve().parents[1] / "config/skills/code-conventions/SKILL.md").read_text()
        self.assertNotIn("layout.select(ColumnDataSource)", rule)
        plot = figure()
        plot.line("x", "y", source=ColumnDataSource(dict(x=[1], y=[1])))
        self.assertEqual(len(list(column(plot).select({"type": ColumnDataSource}))), 1)

    def test_a_fix_is_kept_when_the_app_still_draws(self):
        from module_platform.build import ModuleBuilder
        before = {"app_rendered": True, "console_errors": [], "missing_tabs": []}
        self.assertIsNone(ModuleBuilder.broke_in_browser(before, dict(before)))
        self.assertIsNone(ModuleBuilder.broke_in_browser({**before, "app_rendered": False}, {**before, "app_rendered": False}))
        self.assertIn("tabs disappeared: Predict", ModuleBuilder.broke_in_browser(before, {**before, "missing_tabs": ["Predict"]}))

    def test_missing_app_is_found_by_code_and_a_failing_fix_is_undone(self):
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"engine/sindy_model.py": BROKEN})
        client = self.make_client({"fake": provider})
        builder = client.application.extensions["module_foundry"]["builder"]
        builder.screenshots = lambda run, out_dir, titles: {"shots": [], "console_errors": ["boom"], "app_rendered": False, "missing_tabs": ["Test"]}
        project = client.post("/api/v1/projects", json={"name": "NoApp"}).get_json()
        run = self.finish(client, self.start(client, project["id"], "Build the module"))
        events = {e["type"]: e["data"] for e in run["events"]}
        problems = [i["problem"] for i in events["visual.reviewed"]["issues"]]
        # the browser's own error is what the Builder sees; tabs "missing" from an app that never drew are not reported
        self.assertEqual(problems, ["The app does not draw in the browser; BokehJS reported: boom"])
        self.assertFalse(events["visual.fixed"]["passed"])
        self.assertNotEqual((Path(project["module_dir"]) / "engine/sindy_model.py").read_text(), BROKEN)
        self.assertEqual(run["status"], "ready_for_review")
