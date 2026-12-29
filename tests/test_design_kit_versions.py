"""A module keeps the plot style file it was built with; one nobody edited is brought up to date when its layout does not fit."""

import unittest
from pathlib import Path
from unittest.mock import patch

from module_platform import design_kit
from test_build import Scripted, reply
from test_workflow import Helpers

PRESENT = "5b40862857c945b1"
OLD = design_kit.MODULE_THEME.replace("grid-template-columns: minmax(0, 1fr); ", "")
FITS = {"app_width": 1280, "root_width": 1240, "plots": 3, "widest_plot": 880, "past_right_edge": 0}
PAST = {**FITS, "past_right_edge": 4}


def shot(layout):
    return {"shots": [], "console_errors": [], "app_rendered": True, "missing_tabs": [], "layout": {"Simulate": layout}}


class Versions(unittest.TestCase):
    def test_the_present_theme_is_recorded_so_that_it_can_be_replaced_later(self):
        self.assertEqual(PRESENT, design_kit.fingerprint(design_kit.MODULE_THEME),
                         f"MODULE_THEME changed: add {PRESENT} to EARLIER_THEMES and set PRESENT here to the new value")
        self.assertNotIn(PRESENT, design_kit.EARLIER_THEMES)


class BroughtUpToDate(Helpers):
    def finish(self, client, run_id):
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        return self.wait_settled(client, run_id)

    def built(self, name, theme, looks):
        provider = Scripted()
        provider.handlers["visual"] = lambda content: reply({"templates/fragment/storyline.html": "<div>fixed</div>\n"})
        client = self.make_client({"fake": provider})
        project = client.post("/api/v1/projects", json={"name": name}).get_json()
        path, looks = Path(project["module_dir"]) / "module_theme.py", list(looks)

        def look(run, out_dir, titles):
            if len(looks) == 2:  # the module's own file, as it was before the first look
                path.write_text(theme, encoding="utf-8")
            return looks.pop(0)

        client.application.extensions["module_foundry"]["builder"].screenshots = look
        run_id = client.post("/api/v1/runs", json={"goal": "Build the module", "project_id": project["id"]}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Build the module"})
        with patch.object(design_kit, "EARLIER_THEMES", {design_kit.fingerprint(OLD)}):
            run = self.finish(client, run_id)
        self.assertEqual("ready_for_review", run["status"], run["events"][-3:])
        return provider, run, path

    def test_an_unedited_earlier_theme_is_replaced_and_no_model_is_asked(self):
        """Live (2026-12-28): two paid visual fixes changed nothing, because the fault was in this file, which the Builder may not write."""
        provider, run, path = self.built("Earlier", OLD, [shot(PAST), shot(FITS)])
        self.assertEqual(design_kit.MODULE_THEME, path.read_text(encoding="utf-8"))
        self.assertFalse([r for r in provider.requests if r.metadata.get("key") == "file_set:visual"])
        self.assertIn("plot style file", [e["data"]["label"] for e in run["events"] if e["type"] == "build.files_written"])

    def test_a_theme_somebody_edited_is_left_alone(self):
        mine = OLD.replace("MAIN_HEIGHT = 500", "MAIN_HEIGHT = 420")
        provider, run, path = self.built("Edited", mine, [shot(PAST), shot(FITS)])
        self.assertEqual(mine, path.read_text(encoding="utf-8"))
        self.assertTrue([r for r in provider.requests if r.metadata.get("key") == "file_set:visual"])


if __name__ == "__main__":
    unittest.main()
