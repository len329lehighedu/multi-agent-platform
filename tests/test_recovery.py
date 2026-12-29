"""Every stopped run explains itself in plain words and offers actions that lead somewhere."""

import unittest

from module_platform import recovery
from module_platform.domain import RunRecord

# The real error of the first live SINDy run (2026-12-05), shortened.
SINDY_ERROR = ("design_spec rejected after repair: tab 'train' has no file: add {\"path\": \"tabs/train_tab.py\", \"role\": \"tab\"} "
               "to files (files under tabs/ now: none); tab 'test' has no file: add ...")


def run_with(*events) -> RunRecord:
    run = RunRecord.create("Build a module that teaches SINDy. Train, Test and Predict tabs.")
    run.append_event("run.created", {})
    for kind, data in events:
        run.append_event(kind, data)
    return run


class RecoveryTests(unittest.TestCase):
    def test_no_failure_card_sends_the_developer_to_retry_or_start_over(self):
        """Developer (2026-12-15): an error followed by "Retry" / "Start a new run" is rage bait. The agents keep going
        from where they stopped; only a request or plan that cannot work as written is planned again."""
        failures = [("agent.failed", {"agent_id": "builder", "error": SINDY_ERROR}),
                    ("agent.failed", {"agent_id": "researcher", "error": "research_brief: reply cut off at the output limit"}),
                    ("agent.failed", {"agent_id": "tester", "error": "connection reset by peer"}),
                    ("agent.failed", {"agent_id": "tester", "error": "KeyError: 'x'"}),
                    ("build.failed", {"reason": "tests fail", "rolled_back": False}),
                    ("build.failed", {"reason": "tests fail", "rolled_back": True}),
                    ("revision.failed", {"number": 1, "rolled_back": True})]
        for event in failures:
            for can_retry in (True, False):
                info = recovery.explain(run_with(event), can_retry=can_retry)
                labels = [a["label"] for a in info["actions"]]
                self.assertTrue(labels or not can_retry, event)  # there is a way on
                if can_retry or not event[1].get("rolled_back"):  # planned again only when there is no attempt left to go on from
                    self.assertNotIn("new_run", [a["action"] for a in info["actions"]], (event, labels))
                self.assertFalse([l for l in labels if l.startswith("Retry") or "new run" in l.lower() or "start over" in l.lower()], labels)
                if can_retry and event[0] != "revision.failed" and "budget" not in info["kind"]:
                    self.assertEqual(labels[0], "Keep going", (event, labels))

    def test_rejected_artifact_offers_retry_and_a_note_with_the_first_problem(self):
        run = run_with(("agent.failed", {"agent_id": "builder", "error": SINDY_ERROR}))
        info = recovery.explain(run, can_retry=True)
        self.assertEqual(info["kind"], "invalid_artifact")
        self.assertIn("Builder could not get the code design right", info["title"])
        actions = [a["label"] for a in info["actions"]]
        self.assertEqual(actions[:2], ["Keep going", "Keep going with a hint to the Builder"])
        self.assertIn("tab 'train' has no file", info["actions"][1]["prefill"])
        self.assertTrue(info["actions"][1]["note"])

    def test_budget_is_never_offered_a_retry(self):
        run = run_with(("agent.failed", {"agent_id": "researcher",
                                         "error": "Module budget reached: $5.00 spent of $5.00 on this project."}))
        info = recovery.explain(run, can_retry=True)
        self.assertEqual(info["kind"], "budget")
        self.assertNotIn("retry", [a["action"] for a in info["actions"]])

    def test_service_errors_are_temporary(self):
        run = run_with(("agent.failed", {"agent_id": "designer", "error": "Claude request failed: Error code: 529 overloaded"}))
        self.assertEqual(recovery.explain(run, can_retry=True)["kind"], "service")

    def test_failing_tests_after_a_build_suggest_a_change_naming_them(self):
        output = "\x1b[31mFAIL\x1b[0m: test_ac1_support (tests.test_oracle.T)\nERROR: test_upload_empty (tests.test_upload.T)\n"
        run = run_with(("build.checks", {"passed": False, "output": output, "round": 2}),
                       ("build.failed", {"reason": "tests still fail", "rolled_back": False}))
        info = recovery.explain(run)
        self.assertEqual(info["kind"], "tests_fail")
        self.assertIn("test_ac1_support", info["actions"][0]["prefill"])
        self.assertIn("test_upload_empty", info["reason"])

    def test_a_recovered_run_has_nothing_to_explain(self):
        run = run_with(("agent.failed", {"agent_id": "builder", "error": SINDY_ERROR}), ("workflow.retried", {"step": 3}))
        self.assertIsNone(recovery.explain(run, can_retry=False))
        self.assertIsNone(recovery.explain(run_with(("plan.ready", {}))))

    def test_retry_note_reaches_only_the_retried_step(self):
        run = run_with(("agent.failed", {"agent_id": "builder", "error": SINDY_ERROR}),
                       ("workflow.retried", {"step": 3, "note": "Paths are relative to the module folder."}))
        self.assertIn("Paths are relative", recovery.retry_note(run, 3))
        self.assertEqual(recovery.retry_note(run, 4), "")


if __name__ == "__main__":
    unittest.main()
