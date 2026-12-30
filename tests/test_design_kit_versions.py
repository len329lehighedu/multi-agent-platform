"""A module keeps the plot style file it was built with; one nobody edited is brought up to date when its layout does not fit."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from module_platform import design_kit
from module_platform.visual import raw_formulas
from test_build import Scripted, reply
from test_workflow import Helpers

PRESENT = "daa0dbbd0eaac8eb"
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


class Colours(unittest.TestCase):
    def test_any_name_has_a_colour_and_keeps_it(self):
        """The kit named only machine learning's colours: six of eight new modules failed their first tests on COLORS["wave1"] (live, 2026-12-28)."""
        made = {}
        exec(design_kit.MODULE_THEME, made)
        colors = made["COLORS"]
        self.assertEqual("#1f77b4", colors["train"])
        own = {name: colors[name] for name in ("supply", "demand", "tax")}
        self.assertEqual(3, len(set(own.values()) - {colors["train"], colors["truth"], colors["prediction"], colors["validation"]}))
        self.assertEqual(own, {name: colors[name] for name in ("tax", "demand", "supply")})
        self.assertTrue(all(colors[f"n{i}"].startswith("#") for i in range(20)))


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
        mine = OLD.replace("MAIN_HEIGHT = 420", "MAIN_HEIGHT = 380")
        provider, run, path = self.built("Edited", mine, [shot(PAST), shot(FITS)])
        self.assertEqual(mine, path.read_text(encoding="utf-8"))
        self.assertTrue([r for r in provider.requests if r.metadata.get("key") == "file_set:visual"])


class FormulasOnThePage(unittest.TestCase):
    def test_latex_outside_its_marks_is_found_and_the_rest_is_not(self):
        """Live (2026-12-28): the heading of a delivered pendulum module showed its formula as typed."""
        with tempfile.TemporaryDirectory() as folder:
            pages = Path(folder) / "templates" / "fragment"
            pages.mkdir(parents=True)
            (pages / "storyline.html").write_text(r"<h2>How accurate is T = 2\pi\sqrt{L/g} at large swings?</h2>", encoding="utf-8")
            (pages / "method.html").write_text(r"""{# \theta #}<p>\(T = 2\pi\sqrt{L/g}\) and $\theta$, \[ \frac{a}{b}
                \] $$\alpha$$ \begin{align} \beta \end{align} <code>\gamma</code> C:\n</p>""", encoding="utf-8")
            found = raw_formulas(Path(folder))
            self.assertEqual(["templates/fragment/storyline.html"], [f["where"] for f in found])
            self.assertIn(r"2\pi\sqrt{L/g}", found[0]["problem"])


if __name__ == "__main__":
    unittest.main()
