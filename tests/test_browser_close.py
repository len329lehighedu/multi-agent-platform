"""The screenshots are used as soon as they are made, whatever the browser does afterwards."""

import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from module_platform import visual

# A stand-in for Playwright whose browser never closes, with a helper process that keeps the output streams open.
STUCK = """
import subprocess, sys, time
from contextlib import contextmanager
from unittest.mock import MagicMock

@contextmanager
def sync_playwright():
    subprocess.Popen([sys.executable, "-c", "import time; time.sleep(25)"])
    p = MagicMock()
    page = p.chromium.launch.return_value.new_page.return_value
    page.locator.return_value.count.return_value = 0
    page.locator.return_value.locator.return_value.count.return_value = 0
    page.evaluate.side_effect = lambda _script: {"plots": 1}
    p.chromium.launch.return_value.close.side_effect = lambda: time.sleep(60)
    yield p
"""


class BrowserThatDoesNotClose(unittest.TestCase):
    def capture(self, code, **patches):
        with tempfile.TemporaryDirectory() as folder:
            package = Path(folder) / "playwright"
            package.mkdir()
            (package / "__init__.py").write_text("", encoding="utf-8")
            (package / "sync_api.py").write_text(code, encoding="utf-8")
            began = time.monotonic()
            with patch.dict(os.environ, {"PYTHONPATH": folder}), patch.multiple(visual, **patches):
                found = visual.capture("http://localhost:1/", Path(folder) / "screens", [""])
            return found, time.monotonic() - began

    def test_the_result_does_not_wait_for_it(self):
        """In use (2026-12-28) every screenshot was there after 20 seconds, and the build waited five more minutes for the browser to close."""
        found, took = self.capture(STUCK, CAPTURE=visual.CAPTURE.replace("CLOSING = 5", "CLOSING = 0.5"))
        self.assertEqual({"plots": 1}, {k: v for k, v in found["layout"][""].items() if k == "plots"}, found)
        self.assertLess(took, 20)

    def test_the_time_limit_holds_while_a_helper_keeps_the_streams_open(self):
        stuck = STUCK.replace("    p = MagicMock()", "    time.sleep(60)\n    p = MagicMock()", 1)
        found, took = self.capture(stuck, TIMEOUT=3)
        self.assertIn("took longer than 3s", found["error"])
        self.assertLess(took, 20)

    def test_a_lost_server_is_told_from_a_fault_of_the_module(self):
        self.assertTrue(visual.lost_server({"console_errors": ["WebSocket connection to 'ws://127.0.0.1:5/a/ws' failed: net::ERR_CONNECTION_REFUSED"]}))
        self.assertTrue(visual.lost_server({"error": "Page.goto: net::ERR_CONNECTION_REFUSED at http://127.0.0.1:5/"}))
        self.assertFalse(visual.lost_server({"console_errors": ["Label(p1).x given invalid value"]}))


if __name__ == "__main__":
    unittest.main()
