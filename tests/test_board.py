"""The home page's pipeline board: each project lands in the column of its latest run."""

import unittest

from module_platform.board import project_state, run_names, short_goal
from module_platform.domain import RunRecord
from test_workflow import Helpers, Tweaked


class BoardTests(Helpers):
    def project(self, client, name="Board"):
        return client.post("/api/v1/projects", json={"name": name}).get_json()

    def summary(self, client, project_id):
        return client.get(f"/api/v1/projects/{project_id}").get_json()

    def test_columns_follow_the_run(self):
        client = self.make_client({"replay": Tweaked()})
        project = self.project(client)
        empty = self.summary(client, project["id"])
        self.assertEqual((empty["column"], empty["strip"]), ("planning", ["todo"] * 6))

        run = client.post("/api/v1/runs", json={"goal": "Build a module where learners discover equations from pendulum data.", "project_id": project["id"]}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Discover equations from pendulum data"})
        self.wait_settled(client, run["id"])
        asked = self.summary(client, project["id"])
        self.assertEqual(asked["column"], "needs_you")
        self.assertIn("waiting", asked["strip"])

        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Use built-in systems"})
        self.wait_settled(client, run["id"])
        plan = self.summary(client, project["id"])
        self.assertEqual((plan["column"], plan["reason"]), ("needs_you", "Plan ready for your approval"))
        # The run is stored as ready for review here, but the list must not call it built.
        self.assertEqual((plan["runs"][0]["needs_you"], plan["runs"][0]["built"]), (True, False))

        client.post(f"/api/v1/runs/{run['id']}/approve")
        self.wait_settled(client, run["id"])
        built = self.summary(client, project["id"])
        self.assertEqual(built["column"], "ready")
        self.assertEqual(built["strip"], ["done"] * 6)
        self.assertEqual(built["versions"], 1)
        self.assertEqual((built["runs"][0]["needs_you"], built["runs"][0]["built"], built["runs"][0]["name"]), (False, True, "First module build"))
        self.assertTrue(built["has_module"])
        self.assertEqual(built["summary"], "Discover equations from pendulum data.")


class ShortGoalTests(unittest.TestCase):
    def test_drops_boilerplate_and_keeps_the_first_sentence(self):
        self.assertEqual(short_goal("Build a module where learners explore kNN. Train tab: sliders."), "Explore kNN.")
        self.assertTrue(short_goal("x" * 300).endswith("…"))


class ModuleTitle(unittest.TestCase):
    def test_an_opened_module_is_not_named_after_its_first_feature(self):
        """Live (2026-12-28): the library called a projectile module "Fix the Compare tab display when Mars is selected"."""
        for kind, title in (("feature", None), ("module", "Mars on the Compare tab")):
            run = RunRecord(id="1", goal="g", created_by="t", created_at="2026-12-01", updated_at="2026-12-01", kind=kind)
            run.append_event("artifact.accepted", {"name": "task_spec", "artifact": {"title": "Mars on the Compare tab"}})
            self.assertEqual(title, project_state([run], 3, None)["title"])


class RunNameTests(unittest.TestCase):
    """The names in the left column and in the module's feature list."""

    def names(self, *runs, project="SINDy rebuild"):
        records = []
        for i, (kind, goal, title) in enumerate(runs):
            day = f"2026-12-0{i + 1}"
            run = RunRecord(id=str(i), goal=goal, created_by="t", created_at=day, updated_at=day, kind=kind)
            if title:
                run.append_event("artifact.accepted", {"name": "task_spec", "artifact": {"title": title}})
            records.append(run)
        named = run_names(records, project)
        return [named[str(i)] for i in range(len(records))]

    def test_a_feature_has_a_name_and_not_the_sentence_that_asked_for_it(self):
        self.assertEqual(self.names(
            ("module", "Build a module that teaches SINDy.", "Learning SINDy"),
            ("feature", "I want to add splits.", "Train/validation split types for SINDy"),
            ("feature", "I want to add it.", "Ensemble (bootstrap) SINDy feature for the SINDy module"),
            ("feature", "Compare both.", "Small-angle vs nonlinear pendulum comparison tab"),
            ("feature", "I want to add the bootstrap tab using ensembles. Then test it.", None),
            ("change", "Make the title larger", None),
        ), ["First module build", "Train/validation split types", "Ensemble (bootstrap) SINDy", "Small-angle vs nonlinear pendulum comparison tab",
            "Bootstrap tab using ensembles", "Make the title larger"])

    def test_a_name_that_says_something_else_after_for_is_kept(self):
        self.assertEqual(self.names(("feature", "x", "Noise slider for the pendulum")), ["Noise slider for the pendulum"])

    def test_the_same_feature_asked_for_again_is_told_apart(self):
        self.assertEqual(self.names(("feature", "x", "Bootstrap tab"), ("feature", "x", "Noise slider"), ("feature", "x", "bootstrap tab")),
                         ["Bootstrap tab, try 1", "Noise slider", "Bootstrap tab, try 2"])


if __name__ == "__main__":
    unittest.main()
