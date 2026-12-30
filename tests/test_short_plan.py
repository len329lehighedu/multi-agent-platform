"""The part of the plan a person reads is short, plain and never in the way of the plan itself."""

import json
import unittest
from pathlib import Path

from module_platform.artifacts import SHORT_WORDS, ArtifactSchemas, tidy_short

ROOT = Path(__file__).parents[1]


def tidied(short):
    plan = {"short": short}
    tidy_short(plan)
    return plan.get("short")


class ShortPlanTests(unittest.TestCase):
    def test_references_go_and_what_a_lesson_speaks_of_stays(self):
        short = tidied({"will_do": ["AC4: Compare the curves (T-E05, O-02)", "See how O2 (O2 and CO2) binds at T1"], "checks": [{"criterion_id": "AC4", "text": "AC4 The curves match"}], "watch": []})
        self.assertEqual(short["will_do"], ["Compare the curves", "See how O2 (O2 and CO2) binds at T1"])
        self.assertEqual(short["checks"], [{"criterion_id": "AC4", "text": "The curves match"}])

    def test_a_long_line_is_cut_and_long_lists_too(self):
        short = tidied({"will_do": ["word " * 60] * 20, "watch": ["a"] * 9})
        self.assertEqual((len(short["will_do"]), len(short["watch"]), short["checks"]), (8, 4, []))
        self.assertEqual(len(short["will_do"][0].split()), SHORT_WORDS)
        self.assertTrue(short["will_do"][0].endswith("\u2026"))

    def test_whatever_is_written_there_never_sends_a_plan_back(self):
        schemas = ArtifactSchemas.load(ROOT / "config" / "schemas")
        plan = next(answer["artifact"] for answer in json.loads((ROOT / "config" / "replay" / "demo.json").read_text(encoding="utf-8"))["project_manager"]
                    if "success_definition" in (answer.get("artifact") or {}))
        for given in ("text", None, [], {}, {"will_do": "one line"}, {"will_do": [None, 3, {}]}, {"checks": {"AC1": "x"}}, {"checks": ["x", {"text": "no id"}, {"criterion_id": 4, "text": "four"}]}):
            changed = {**plan, "short": given}
            tidy_short(changed)
            self.assertEqual(schemas.validate("project_plan", changed), [], given)

    def test_the_recorded_plan_has_a_line_for_every_criterion(self):
        plan = next(answer["artifact"] for answer in json.loads((ROOT / "config" / "replay" / "demo.json").read_text(encoding="utf-8"))["project_manager"]
                    if "success_definition" in (answer.get("artifact") or {}))
        self.assertEqual([c["criterion_id"] for c in plan["short"]["checks"]], [s["criterion_id"] for s in plan["success_definition"]])
        before = json.dumps(plan["short"])
        tidy_short(plan)
        self.assertEqual(json.dumps(plan["short"]), before)


if __name__ == "__main__":
    unittest.main()
