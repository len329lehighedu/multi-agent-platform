"""What the Builder reads when it extends a module or repairs a failure.

Live failure (2026-12-10, SINDy + bootstrap Ensemble SINDy): the feature was rolled back after three test rounds.
1. The feature changed `train_tab_layout` to return `(layout, actions)`, but the entry that passes it to TabPanel
   was not among the files the Builder read, so the app broke.
2. A test asserted a status message after Train; the failure output named only the test file, so each repair
   showed the Builder that file alone. It edited the test twice and never saw the tab code that was wrong.
3. The rolled-back code was gone, so nobody could look at it afterwards.
"""

import tempfile
import types
import unittest
from pathlib import Path

from module_platform.build import ModuleBuilder
from module_platform.domain import RunRecord
from module_platform.workspaces import Snapshot, importers, local_imports, related_files

ASSERTION_ONLY = """======================================================================
FAIL: test_ac3_tab_shows_message_for_zero_replicates (test_bootstrap_validation.TestAC3.test_ac3_tab_shows_message_for_zero_replicates)
----------------------------------------------------------------------
Traceback (most recent call last):
  File "/data/SINDy_rebuild/tests/test_bootstrap_validation.py", line 52, in test_ac3_tab_shows_message_for_zero_replicates
    self.assertIn("between 1", _status_text(controls))
AssertionError: 'between 1' not found in ''
"""


def make_module(root: Path) -> Path:
    files = {
        "SINDy_rebuild.py": "from tabs.train_tab import train_tab_layout\nfrom bokeh.models import TabPanel\n",
        "tabs/__init__.py": "",
        "tabs/train_tab.py": "from .bootstrap_helpers import status_for\nfrom engine.model import Engine\nimport numpy as np\n",
        "tabs/bootstrap_helpers.py": "def status_for(n):\n    return ''\n",
        "engine/__init__.py": "",
        "engine/model.py": "class Engine:\n    pass\n",
        "tests/test_bootstrap_validation.py": "from tabs.train_tab import train_tab_layout\nimport unittest\n",
        "templates/base.html": "<html></html>",
    }
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


class ImportGraphTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.module = make_module(Path(self.tmp.name))

    def tearDown(self):
        self.tmp.cleanup()

    def test_local_imports_follow_absolute_and_relative_imports_and_skip_libraries(self):
        self.assertEqual(local_imports(self.module, "tabs/train_tab.py"),
                         {"tabs/bootstrap_helpers.py", "engine/model.py"})

    def test_callers_of_a_changed_tab_include_the_entry(self):
        self.assertEqual(importers(self.module, {"tabs/train_tab.py"}),
                         {"SINDy_rebuild.py", "tests/test_bootstrap_validation.py"})

    def test_a_failing_test_brings_the_code_it_exercises(self):
        found = related_files(self.module, {"tests/test_bootstrap_validation.py"})
        self.assertIn("tabs/train_tab.py", found)
        self.assertIn("tabs/bootstrap_helpers.py", found)  # two levels: test -> tab -> helper

    def test_repair_context_for_an_assertion_failure_shows_the_tab_code(self):
        existing = {p.relative_to(self.module).as_posix() for p in self.module.rglob("*") if p.is_file()}
        block = ModuleBuilder._repair_files(self.module, existing, ASSERTION_ONLY, {"tabs/train_tab.py"})
        self.assertIn("--- tests/test_bootstrap_validation.py", block)
        self.assertIn("--- tabs/train_tab.py", block)
        self.assertIn("--- tabs/bootstrap_helpers.py", block)
        self.assertNotIn("templates/base.html", block)


class SameFailureNoteTests(unittest.TestCase):
    def note_for(self, last_files):
        run = RunRecord.create("Add bootstrap")
        run.append_event("build.checks", {"passed": False, "output": ASSERTION_ONLY})
        run.append_event("build.files_written", {"files": last_files})
        run.append_event("build.checks", {"passed": False, "output": ASSERTION_ONLY})
        fake = types.SimpleNamespace(store=types.SimpleNamespace(get=lambda _id: run))
        return ModuleBuilder._same_failure_note(fake, run.id, ASSERTION_ONLY)

    def test_a_test_only_repair_that_did_not_help_points_at_the_code(self):
        note = self.note_for(["tests/test_bootstrap_validation.py"])
        self.assertIn("test_ac3_tab_shows_message_for_zero_replicates still fails", note)
        self.assertIn("code under test", note)

    def test_no_note_when_the_last_repair_changed_code(self):
        self.assertEqual(self.note_for(["tabs/train_tab.py"]), "")


class AttemptKeptTests(unittest.TestCase):
    def test_a_rolled_back_change_keeps_what_it_wrote_for_diagnosis(self):
        with tempfile.TemporaryDirectory() as tmp:
            module, records = make_module(Path(tmp) / "m"), Path(tmp) / "records"
            snapshot = Snapshot(records / "snapshot")
            snapshot.begin({"why": "feature"})
            snapshot.record(module, ["tabs/train_tab.py", "engine/bootstrap.py"])
            (module / "tabs/train_tab.py").write_text("NEW TAB", encoding="utf-8")
            (module / "engine/bootstrap.py").write_text("NEW ENGINE", encoding="utf-8")
            kept = snapshot.keep_attempt(module, records / "attempts" / "1")
            snapshot.restore(module)
            self.assertEqual(kept, ["engine/bootstrap.py", "tabs/train_tab.py"])
            self.assertEqual((records / "attempts/1/tabs/train_tab.py").read_text(), "NEW TAB")
            self.assertFalse((module / "engine/bootstrap.py").exists())
            self.assertNotEqual((module / "tabs/train_tab.py").read_text(), "NEW TAB")


class FeatureDesignTests(unittest.TestCase):
    def test_a_feature_need_not_rewrite_the_existing_files_its_design_lists(self):
        """Live (SINDy bootstrap re-run): the first file_set was rejected for not rewriting engine/stlsq.py and other files
        the feature design listed only because it builds on them; that cost a full extra Builder call."""
        from module_platform import artifacts as checks
        design = {"files": [{"path": "engine/stlsq.py", "role": "engine"}, {"path": "engine/ensemble.py", "role": "engine"}]}
        file_set = {"files": [{"path": "engine/ensemble.py", "content": "def bag():\n    return 1\n"}], "notes": ""}
        self.assertEqual([e for e in checks.check_file_set(file_set, design, {"engine/stlsq.py"}) if "design file" in e], [])
        self.assertIn("design file not written: engine/stlsq.py", checks.check_file_set(file_set, design, None))

    def test_a_feature_planned_for_an_existing_tab_does_not_become_a_second_tab(self):
        """Live (2026-12-27): "the least invasive way" was a new tab, and the same two plots ended up in both."""
        from module_platform import artifacts as checks
        design = {"files": [{"path": "engine/qq.py", "role": "engine"}, {"path": "tabs/fit_tab.py", "role": "tab"}]}
        written = lambda *paths: {"files": [{"path": p, "content": "x = 1\n"} for p in ("engine/qq.py", *paths)], "notes": ""}
        existing = {"tabs/fit_tab.py", "tabs/other_tab.py"}
        errors = checks.check_file_set(written("tabs/residual_fit_tab.py"), design, existing)
        self.assertEqual(len(errors), 1)
        self.assertIn("puts this into tabs/fit_tab.py", errors[0])
        for allowed in (("tabs/fit_tab.py",), ("tabs/fit_tab.py", "tabs/extra_tab.py"), ("tabs/other_tab.py",), ("tabs/helpers.py",)):
            self.assertEqual(checks.check_file_set(written(*allowed), design, existing), [], allowed)

    def test_checks_without_a_test_are_not_called_a_repair(self):
        from module_platform import artifacts as checks
        qa = {"verdict": "needs_repair", "defects": [], "results": [{"case_id": "T1", "status": "passed", "evidence": "ok"}, {"case_id": "T2", "status": "not_run", "evidence": "no test"}]}
        text = checks.render_build_summary({}, qa, ["a.py"], {"passed": True}, "v1")
        self.assertIn("Nothing failed. 1 planned check(s) have no test yet (T2)", text)
        self.assertNotIn("needs repair", text)
        qa["defects"] = [{"severity": "minor", "actual": "The legend is long", "expected": "a short one"}]
        text = checks.render_build_summary({}, qa, ["a.py"], {"passed": True}, "v1")
        self.assertIn("The legend is long", text)
        self.assertIn("1 planned check(s) have no test yet (T2)", text)
        self.assertNotIn("needs repair", text)


if __name__ == "__main__":
    unittest.main()
