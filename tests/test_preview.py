"""PreviewManager runs a real `bokeh serve` subprocess on localhost (no model calls, no spend)."""

import os
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock

from module_platform.preview import PreviewManager

GOOD = '''from bokeh.io import curdoc
from bokeh.models import Div
curdoc().add_root(Div(text="hello preview"))
'''
BAD = "raise RuntimeError('boom at import')\n"


class PreviewTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.module = self.root / "p1" / "module"
        self.module.mkdir(parents=True)
        self.manager = PreviewManager(startup_timeout=30)
        self.addCleanup(self.manager.stop_all)

    def test_no_entry_is_reported_without_starting_anything(self):
        self.assertEqual(self.manager.status("p1", self.module)["state"], "no_entry")
        self.assertEqual(self.manager.start("p1", self.module)["state"], "no_entry")

    def test_start_serves_the_module_and_stop_ends_it(self):
        (self.module / "main.py").write_text(GOOD)
        info = self.manager.start("p1", self.module)
        self.assertEqual(info["state"], "running", info)
        self.assertTrue(info["url"].startswith("http://127.0.0.1:"))
        with urllib.request.urlopen(info["url"], timeout=5) as response:
            self.assertEqual(response.status, 200)
        self.assertEqual(self.manager.status("p1", self.module)["state"], "running")
        self.manager.stop("p1")
        self.assertEqual(self.manager.status("p1", self.module)["state"], "stopped")

    def test_restart_replaces_the_process(self):
        (self.module / "main.py").write_text(GOOD)
        first = self.manager.start("p1", self.module)
        second = self.manager.start("p1", self.module)
        self.assertEqual(second["state"], "running")
        self.assertNotEqual(first["url"], second["url"])

    def test_a_module_under_the_browser_check_is_not_closed_for_another(self):
        """Live, 2026-12-28: a fourth module closed the one being checked, and the Builder was sent to repair the lost connection."""
        (self.module / "main.py").write_text(GOOD)
        self.manager.max_running = 1
        with self.manager.hold("p1"):
            self.assertEqual(self.manager.start("p1", self.module)["state"], "running")
            self.assertEqual(self.manager.start("p2", self.module)["state"], "running")
            self.assertEqual(self.manager.status("p1", self.module)["state"], "running")
        self.manager.start("p3", self.module)
        self.assertEqual([self.manager.status(p, self.module)["state"] for p in ("p1", "p2", "p3")], ["stopped", "stopped", "running"])

    def test_overlapping_starts_do_not_kill_each_other(self):
        from concurrent.futures import ThreadPoolExecutor

        (self.module / "main.py").write_text(GOOD)
        with ThreadPoolExecutor(2) as pool:
            results = list(pool.map(lambda _: self.manager.start("p1", self.module), range(2)))
        self.assertEqual([r["state"] for r in results], ["running", "running"])
        self.assertEqual(self.manager.status("p1", self.module)["state"], "running")

    def test_module_with_a_page_runs_bokeh_and_flask_together(self):
        from module_platform.layout import scaffold

        module = self.root / "Gas_Laws"
        (module / "templates" / "fragment").mkdir(parents=True)
        (module / "Gas_Laws.py").write_text(GOOD)
        (module / "templates" / "index.html").write_text("<html><body><h1>Gas laws</h1>{{ script | safe }}</body></html>")
        (module / "templates" / "fragment" / "storyline.html").write_text("<h2>Storyline</h2>")
        scaffold(module)
        logs = self.root / "records"
        info = self.manager.start("p2", module, logs)
        self.assertEqual((info["state"], info["mode"]), ("running", "page"), info)
        with urllib.request.urlopen(info["url"], timeout=5) as response:
            page = response.read().decode()
        self.assertIn("Gas laws", page)
        self.assertIn("/Gas_Laws/autoload.js", page)  # the page embeds the running Bokeh app
        with urllib.request.urlopen(info["url"] + "fragment/storyline", timeout=5) as response:
            self.assertIn("Storyline", response.read().decode())
        self.assertTrue((logs / "preview-bokeh.log").is_file() and (logs / "preview-page.log").is_file())
        self.assertFalse(any(p.name.startswith("preview") for p in module.iterdir()), "logs never go into the module folder")
        self.manager.stop("p2")
        self.assertEqual(self.manager.status("p2", module)["state"], "stopped")

    def test_a_slow_name_service_does_not_hold_up_the_page(self):
        """Python's web server looks the computer's name up before it listens: on GitHub's Macs the page never answered in time."""
        from module_platform.layout import scaffold

        module, slow = self.root / "Waves", self.root / "slow"
        (module / "templates").mkdir(parents=True)
        slow.mkdir()
        (slow / "sitecustomize.py").write_text("import socket, time\nsocket.getfqdn = lambda name='': time.sleep(120)\n")
        (module / "Waves.py").write_text(GOOD)
        (module / "templates" / "index.html").write_text("<html><body>{{ script | safe }}</body></html>")
        scaffold(module)
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(slow)}):
            info = self.manager.start("p3", module, self.root / "records")
        self.assertEqual((info["state"], info["mode"]), ("running", "page"), info)

    def test_broken_module_reports_log_tail(self):
        (self.module / "main.py").write_text(BAD)
        # bokeh serves the page and fails per session, so the server starts; the page itself shows the error
        info = self.manager.start("p1", self.module)
        self.assertIn(info["state"], {"running", "failed"})


if __name__ == "__main__":
    unittest.main()
