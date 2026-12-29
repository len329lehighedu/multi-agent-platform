"""A plot of the right shape and the wrong size (live Ising, 2026-12-22: 65,536 times too large, 20 tests passed) is named."""

import copy
import json
import unittest

from module_platform import artifacts as checks
from module_platform.build import plan_cases
from module_platform.providers.base import ModelResponse, ProviderError
from test_skills_and_artifacts import CONFIG, PLAN, UI
from test_workflow import Helpers, Tweaked

SIZE = {"plot": "p_predict", "case_id": "T1", "at": "t = 0", "expected": 2.0, "tolerance": "1%"}


class Tester(Tweaked):
    """The first test plan is changed by `edit`; the follow-up question gets `answer` (an artifact, or an exception)."""

    def __init__(self, edit, answer):
        super().__init__()
        self.edit, self.answer, self.plans = edit, answer, []

    def generate(self, request):
        if request.metadata.get("key") != "test_plan":
            return super().generate(request)
        response = super().generate(request)
        self.plans.append(request)
        data = response.structured_output
        if len(self.plans) == 1:
            self.edit(data["artifact"])
        elif isinstance(self.answer, Exception):
            raise self.answer
        else:
            data["artifact"] = copy.deepcopy(self.answer)
        return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class MagnitudeRules(unittest.TestCase):
    def test_every_plot_but_an_image_is_named_until_a_case_pins_it(self):
        plan = {**copy.deepcopy(PLAN), "magnitudes": []}
        ui = copy.deepcopy(UI)
        ids = [p["id"] for t in ui["tabs"] for p in t["plots"]]
        self.assertEqual([p for p, _ in checks.unchecked_magnitudes(ui, plan)], ids)
        ui["tabs"][0]["plots"][0]["kind"] = "correlation_heatmap"
        plan["magnitudes"] = [{"plot": ids[1], "case_id": "T1", "expected": 0}, {"plot": ids[2], "case_id": "T99", "expected": 1},
                              {"plot": ids[3], "skip_reason": "no known value"}]
        self.assertEqual(checks.unchecked_magnitudes(ui, plan), [(ids[2], ""), (ids[3], "no known value")])
        qa = {"results": [{"case_id": "T1", "status": "not_run"}]}
        self.assertIn((ids[1], "its test T1 did not pass or run"), checks.unchecked_magnitudes(ui, plan, qa))
        self.assertEqual(checks.magnitude_lines(ui, {k: v for k, v in plan.items() if k != "magnitudes"}), [])  # an older plan

    def test_a_malformed_list_never_costs_the_plan(self):
        schemas = checks.ArtifactSchemas.load(CONFIG / "schemas")
        for rows in ("x", None, [3, {"case_id": "T1"}, {"plot": "a", "expected": [1, 2], "at": None, "skip_reason": 4}]):
            plan = {**copy.deepcopy(PLAN), "magnitudes": rows}
            checks.tidy_names("test_plan", plan)
            self.assertEqual(schemas.validate("test_plan", plan), [], rows)

    def test_the_builder_is_told_the_sizes(self):
        self.assertIn("- T1: plot p_predict at t = 0 is 2.0 (tolerance 1%; an estimate: correct it when theory gives another value)", plan_cases({**PLAN, "magnitudes": [SIZE]}))


class AskedOnce(Helpers):
    def forget(self, plan):
        plan["magnitudes"] = [m for m in plan["magnitudes"] if m["plot"] != "p_predict"]

    def plan(self, provider):
        client, run_id, done = self.run_to_end(provider)
        self.assertEqual(done["status"], "ready_for_review", done["events"][-2:])
        self.assertEqual([e["data"]["plots"] for e in done["events"] if e["type"] == "magnitudes.asked"], [["p_predict"]])
        self.assertEqual(len(provider.plans), 2)
        return client, run_id, done, client.get(f"/api/v1/runs/{run_id}/artifacts").get_json()["test_plan"]

    def test_the_answer_is_added_to_the_plan(self):
        case = {"id": "T9", "layer": "engine", "criterion_ids": ["AC1"], "description": "The prediction starts at 2", "edge_case": False}
        provider = Tester(self.forget, {"cases": [case], "magnitudes": [{**SIZE, "case_id": "T9"}]})
        _, _, done, plan = self.plan(provider)
        self.assertIn("p_predict", provider.plans[1].messages[-1]["content"])
        self.assertEqual((plan["cases"][-1]["id"], len(plan["cases"]), plan["magnitudes"][-1]["case_id"]), ("T9", len(PLAN["cases"]) + 1, "T9"))
        self.assertNotIn("whose size no test", done["messages"][-1]["content"])

    def test_no_answer_never_blocks_and_is_shown_on_the_plan_and_after_the_build(self):
        for answer in ({"magnitudes": []}, None, {"cases": [{"id": "T9"}], "magnitudes": [SIZE]}, ProviderError("API budget reached: x")):
            client, run_id, done, plan = self.plan(Tester(self.forget, answer))
            self.assertEqual(len(plan["cases"]), len(PLAN["cases"]))
            self.assertIn("Plots whose size no test will confirm (check them by eye)\n- Predict: Where does the model", done["messages"][-1]["content"])
        client.post(f"/api/v1/runs/{run_id}/approve")
        built = self.wait_settled(client, run_id)
        self.assertIn("build.completed", [e["type"] for e in built["events"]])
        self.assertIn("- Predict: Where does the model", built["messages"][-1]["content"].split("Plots whose size no test confirmed (check them by eye):")[1])

    def test_a_plan_sent_back_for_another_fault_is_asked_in_the_same_message(self):
        def edit(plan):
            self.forget(plan)
            plan["oracle_checks"] = []

        provider = Tester(edit, {k: v for k, v in PLAN.items() if k != "magnitudes"})
        self.plan(provider)
        self.assertIn("oracle_checks", provider.plans[1].messages[-1]["content"])
        self.assertIn("p_predict", provider.plans[1].messages[-1]["content"])


if __name__ == "__main__":
    unittest.main()
