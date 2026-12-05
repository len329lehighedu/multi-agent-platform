"""Regression tests built from artifacts that live runs rejected (tests/fixtures/rejected/).

Each fixture is a real agent output that the platform refused although the agent's intent was right.
After the platform fix, the same artifact must pass (or be repaired by normalization)."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from module_platform import artifacts as checks
from module_platform.workspaces import provided_files_note

FIXTURES = Path(__file__).parent / "fixtures" / "rejected"


def load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FolderPrefixTests(unittest.TestCase):
    def test_sindy_design_with_folder_prefix_passes_after_normalization(self):
        case = load("sindy_folder_prefix.json")
        design = copy.deepcopy(case["design_spec"])
        before = checks.check_design(case["task_spec"], case["research_brief"], design, None, case["ui_spec"])
        self.assertTrue(any("drop the 'SINDy_rebuild/'" in e for e in before), before)
        changed = checks.strip_folder_prefix(design, case["folder"])
        self.assertEqual(len(changed), len(design["files"]))
        self.assertIn("tabs/train_tab.py", {f["path"] for f in design["files"]})
        self.assertEqual(checks.check_design(case["task_spec"], case["research_brief"], design, None, case["ui_spec"]), [])

    def test_strip_folder_prefix_handles_file_sets_and_dot_slash(self):
        file_set = {"files": [{"path": "Gas/engine/m.py", "content": "x"}, {"path": "./tests/t.py", "content": "y"},
                              {"path": "Gas.py", "content": "z"}], "delete": ["Gas/old.py"]}
        checks.strip_folder_prefix(file_set, "Gas")
        self.assertEqual([f["path"] for f in file_set["files"]], ["engine/m.py", "tests/t.py", "Gas.py"])
        self.assertEqual(file_set["delete"], ["old.py"])

    def test_other_nesting_gets_a_message_that_says_what_to_write(self):
        case = load("sindy_folder_prefix.json")
        design = copy.deepcopy(case["design_spec"])
        checks.strip_folder_prefix(design, case["folder"])
        for item in design["files"]:
            item["path"] = "src/" + item["path"]
        errors = checks.check_design(case["task_spec"], case["research_brief"], design, None, case["ui_spec"])
        self.assertIn("drop the 'src/' in front", errors[0])


class PlaceholderTests(unittest.TestCase):
    def test_gitkeep_in_a_design_is_a_placeholder_the_workflow_drops(self):
        self.assertTrue(checks.hidden_placeholder("data/.gitkeep"))
        self.assertFalse(checks.hidden_placeholder("data/points.csv"))


class ProvidedDataTests(unittest.TestCase):
    def test_note_lists_csv_columns_and_rows_of_provided_files_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "data").mkdir()
            (root / "data" / "ocm.csv").write_text("Temp,CH4_conv,C2y\n700,10,2\n750,12,3\n800,15,4\n", encoding="utf-8")
            (root / "engine").mkdir()
            (root / "engine" / "model.py").write_text("x = 1\n", encoding="utf-8")
            note = provided_files_note(root, ["data/ocm.csv"])
            self.assertIn("data/ocm.csv", note)
            self.assertIn("3 data rows", note)
            self.assertIn("Temp,CH4_conv,C2y", note)
            self.assertNotIn("engine/model.py", note)
            self.assertEqual(provided_files_note(root, []), "")


class ServerErrorTests(unittest.TestCase):
    def test_callback_error_in_a_real_bokeh_log_names_the_module_frame(self):
        from module_platform import visual
        log = (Path(__file__).parent / "fixtures" / "bokeh_callback_error.log").read_text(encoding="utf-8")
        errors = visual.server_errors(log)
        self.assertEqual(len(errors), 1)
        self.assertIn("broken.py\", line 5, in engine_fit", errors[0])
        self.assertTrue(errors[0].endswith("IndexError: list index out of range"))
        self.assertEqual(visual.server_errors("2026 200 GET /app\n"), [])


if __name__ == "__main__":
    unittest.main()
