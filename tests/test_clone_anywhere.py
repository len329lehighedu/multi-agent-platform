"""The platform on a teammate's computer: any project name, macOS, Windows or Linux.

Windows and Linux branches are simulated here by patching; `.github/workflows/tests.yml` runs the suite on the real systems."""

import io
import os
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from module_platform import visual
from module_platform.build import ModuleBuilder, failure_digest
from module_platform.environment import _other_interpreter
from module_platform.layout import entry_stem, python_for, scaffold
from module_platform.preview import PreviewManager
from test_workflow import Helpers, Tweaked

APP = "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hi'))\n"


class NameTests(Helpers):
    def test_names_work_on_every_system(self):
        for name, stem in {"Gas Laws": "Gas_Laws", "Nhiệt động học": "Nhiet_dong_hoc", "Đạo hàm": "Dao_ham", "Éléments finis": "Elements_finis",
                           "熱力学": "module", "熱力学 PCA": "PCA", "3D plots": "m_3D_plots", "Con": "m_Con", "lpt1": "m_lpt1",
                           "lambda": "m_lambda", "x² + 1": "x2_1", "!!!": "module"}.items():
            self.assertEqual(entry_stem(name), stem)
            self.assertTrue(stem.isascii() and stem.isidentifier(), stem)
            self.assertEqual(entry_stem(stem), stem)  # the Builder is told the name from the folder, not from the project

    def test_a_project_with_a_vietnamese_name_previews_and_downloads(self):
        """2026-12-27: the download failed (a raw name in a header), and Bokeh answered 404 for the app."""
        client = self.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Nhiệt động học"}).get_json()
        module = Path(project["module_dir"])
        (module / f"{module.name}.py").write_text(APP, encoding="utf-8")
        info = client.post(f"/api/v1/projects/{project['id']}/preview").get_json()
        client.delete(f"/api/v1/projects/{project['id']}/preview")
        self.assertEqual(info["state"], "running", info)
        response = client.get(f"/api/v1/projects/{project['id']}/download")
        header = response.headers["Content-Disposition"]
        header.encode("ascii")
        self.assertIn('filename="Nhiet_dong_hoc.zip"', header)
        self.assertEqual(unquote(header.split("filename*=UTF-8''")[1]), "Nhiệt_động_học.zip")
        self.assertIn("Nhiet_dong_hoc/Nhiet_dong_hoc.py", zipfile.ZipFile(io.BytesIO(response.data)).namelist())

    def test_a_linked_module_bokeh_cannot_serve_says_what_to_rename(self):
        module = Path(tempfile.mkdtemp()) / "Mod"
        module.mkdir()
        (module / "Nhiệt.py").write_text(APP, encoding="utf-8")
        info = PreviewManager().start("p", module)
        self.assertEqual(info["state"], "failed")
        self.assertIn("for example to Nhiet.py", info["message"])


class ChildProcessTests(unittest.TestCase):
    def setUp(self):
        self.module = Path(tempfile.mkdtemp()) / "Mod"
        (self.module / "tests").mkdir(parents=True)

    def test_checks_read_any_output_and_run_the_module_in_utf8(self):
        """On Windows an accented letter in a test's output ended the build with a UnicodeDecodeError."""
        (self.module / "tests" / "test_a.py").write_text(
            "import sys, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n"
            "        sys.stderr.buffer.write(b'caf\\xe9 '); print('x ≤ é', file=sys.stderr)\n"
            "        self.assertEqual(sys.flags.utf8_mode, 1)\n        self.fail('Δ')\n", encoding="utf-8")
        result = ModuleBuilder._run_checks(self.module)
        self.assertFalse(result["passed"])
        self.assertIn("x ≤ é", result["output"])
        self.assertIn("AssertionError: Δ", result["output"])

    def test_a_windows_traceback_points_at_the_module_and_not_the_library(self):
        log = ('Traceback (most recent call last):\n  File "C:\\work\\Gas\\tabs\\fit.py", line 7, in run\n    fit()\n'
               '  File "C:\\Python313\\Lib\\json\\decoder.py", line 3, in decode\n    raise x\nValueError: bad\n')
        self.assertEqual(visual.server_errors(log), ['File "C:\\work\\Gas\\tabs\\fit.py", line 7, in run: ValueError: bad'])
        failures = "".join(f"\n{'=' * 70}\nERROR: test_{n} (test_a.T)\n{'-' * 70}\n{log}" for n in "ab")
        self.assertIn("in run]", failure_digest(failures))

    def test_a_modules_own_environment_is_found_on_windows(self):
        python = self.module / "venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(python_for(self.module), str(python))
        with mock.patch("sys.platform", "linux"):  # a Windows environment on a shared disk cannot run here
            self.assertNotEqual(python_for(self.module), str(python))

    def test_an_interpreter_that_cannot_run_is_not_fatal(self):
        self.assertTrue(_other_interpreter(str(self.module / "missing"), ())[0])

    def test_command_txt_serves_every_system(self):
        (self.module / "Mod.py").write_text(APP, encoding="utf-8")
        for page in (False, True):
            if page:
                (self.module / "templates").mkdir()
                (self.module / "templates" / "index.html").write_text("{{ script | safe }}", encoding="utf-8")
                (self.module / "command.txt").unlink()
            scaffold(self.module)
            text = (self.module / "command.txt").read_text(encoding="utf-8")
            self.assertIn("Python 3.12 or newer", text)
            start = "flask_app.py" if page else "-m bokeh serve --show Mod.py"
            self.assertRegex(text, rf"macOS, Linux: +python3 {start}")
            self.assertRegex(text, rf"Windows: +python {start}")


class BrowserTests(unittest.TestCase):
    """The browser check was off on Windows and Linux even with a browser installed: only macOS paths were known."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(Path, "home", return_value=self.root).start()

    def on(self, system, **environment):
        mock.patch("sys.platform", system).start()
        mock.patch.dict("os.environ", {**environment, "MODULE_FOUNDRY_VISUAL": "on"}, clear=True).start()

    def put(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
        target.chmod(0o755)
        return str(target)

    def test_windows_finds_chrome_then_edge(self):
        self.on("win32", **{"PROGRAMFILES": str(self.root / "PF"), "PROGRAMFILES(X86)": str(self.root / "PF86"), "LOCALAPPDATA": str(self.root / "Local")})
        self.assertEqual((visual.installed_browsers(), visual.available()), ([], False))
        edge = self.put("PF86/Microsoft/Edge/Application/msedge.exe")
        chrome = self.put("Local/Google/Chrome/Application/chrome.exe")
        self.assertEqual((visual.installed_browsers(), visual.available()), ([chrome, edge], True))

    @unittest.skipIf(os.name == "nt", "looks up programs without .exe")
    def test_linux_finds_chromium_on_the_path(self):
        self.on("linux", PATH=str(self.root / "bin"))
        with mock.patch.object(visual, "Path", side_effect=lambda p: self.root / "none" if str(p) == "/opt/google/chrome/chrome" else Path(p)):
            self.assertEqual(visual.installed_browsers(), [])
            chromium = self.put("bin/chromium-browser")
            self.assertEqual(visual.installed_browsers(), [chromium])

    def test_playwrights_own_browser_is_found_where_each_system_keeps_it(self):
        with mock.patch.object(visual, "installed_browsers", return_value=[]):
            for system, folder, environment in (("linux", ".cache", {}), ("linux", "xdg", {"XDG_CACHE_HOME": str(self.root / "xdg")}),
                                                ("win32", "Local", {"LOCALAPPDATA": str(self.root / "Local")}), ("darwin", "Library/Caches", {})):
                self.on(system, **environment)
                self.assertFalse(visual.available(), (system, folder))
                self.put(f"{folder}/ms-playwright/chromium_headless_shell-1187/shell")
                self.assertTrue(visual.available(), (system, folder))
            self.on("linux", PLAYWRIGHT_BROWSERS_PATH=str(self.root / "own"))
            self.assertFalse(visual.available())
            self.put("own/chromium-1187/chrome")
            self.assertTrue(visual.available())


if __name__ == "__main__":
    unittest.main()
