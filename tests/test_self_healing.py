"""Agents get past their own failures: the developer is never asked to retry what a fresh attempt can fix."""

import json
import unittest
from unittest import mock

from module_platform import healing
from module_platform.providers.base import ModelResponse, ProviderError
from module_platform.workflow import ArtifactRejected
from test_build import BROKEN, ENGINE, FIXTURE, Scripted, reply
from test_workflow import Helpers, Tweaked

ORIGINAL = next(i["content"] for i in json.loads(FIXTURE.read_text())["builder"][1]["artifact"]["files"] if i["path"] == ENGINE)


def broken_build(_text):
    data = json.loads(FIXTURE.read_text())["builder"][1]
    for item in data["artifact"]["files"]:
        if item["path"] == ENGINE:
            item["content"] = BROKEN
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class Busy(Tweaked):
    """The first request from `agent` fails like an overloaded model service."""

    def __init__(self, agent):
        super().__init__()
        self.agent, self.failed = agent, False

    def generate(self, request):
        if request.agent_id == self.agent and not self.failed:
            self.failed = True
            self.requests.append(request)
            raise ProviderError("Claude request failed: Error code: 529 - overloaded_error")
        return super().generate(request)


class HealingRules(unittest.TestCase):
    def test_what_a_fresh_attempt_can_fix(self):
        self.assertTrue(healing.retryable(ArtifactRejected("file_set rejected after repair: x")))
        self.assertTrue(healing.retryable(ProviderError("Claude request failed: overloaded")))
        self.assertTrue(healing.retryable(ProviderError("Claude hit the output limit before finishing")))
        self.assertFalse(healing.retryable(ProviderError("API budget reached: $10.00 spent of $10.00.")))
        self.assertFalse(healing.retryable(ProviderError("CLAUDE_API_KEY is not set")))
        self.assertFalse(healing.retryable(ProviderError("Claude declined this request")))
        self.assertFalse(healing.retryable(ValueError("a bug in the platform")))

    def test_a_busy_service_is_waited_for(self):
        waits = []
        healing.pause(ProviderError("Claude request failed: overloaded"), 0, sleep=waits.append)
        healing.pause(ArtifactRejected("x"), 0, sleep=waits.append)
        self.assertEqual(waits, [healing.TRANSIENT_DELAYS[0]])


@mock.patch.object(healing, "TRANSIENT_DELAYS", ())
class SelfHealingTests(Helpers):
    def types(self, run):
        return [e["type"] for e in run["events"]]

    def test_a_busy_service_during_planning_is_retried_without_the_developer(self):
        provider = Busy("researcher")
        _, _, done = self.run_to_end(provider)
        self.assertEqual(done["status"], "ready_for_review")
        retried = [e["data"] for e in done["events"] if e["type"] == "workflow.retried"]
        self.assertEqual(len(retried), 1)
        self.assertTrue(retried[0]["auto"])
        self.assertNotIn("note", retried[0])  # nothing for the agent to change: the service was busy

    def test_failing_tests_are_diagnosed_and_repaired_again_until_they_pass(self):
        repairs = {"n": 0}

        def repair(_text):
            repairs["n"] += 1
            # the two ordinary repair rounds do not find the cause; the round after the diagnosis does
            return reply({ENGINE: ORIGINAL if repairs["n"] >= 3 else BROKEN})

        provider = Scripted(on_build=broken_build, on_repair=repair)
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        self.assertIn("build.completed", self.types(run))
        self.assertNotIn("build.failed", self.types(run))
        continued = [e["data"] for e in run["events"] if e["type"] == "build.continued"]
        self.assertEqual([c["auto"] for c in continued], [True])
        self.assertIn("build.diagnosed", self.types(run))
        # the repair after the diagnosis is told the earlier repairs did not work
        third = [r for r in provider.requests if r.metadata.get("key") == "file_set:repair"][2]
        self.assertRegex(third.messages[0]["content"], r"Diagnosis of why the tests still fail|earlier repairs did not make the tests pass")
        # the developer's own continues are still available: automatic ones do not use them up
        recovery = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertEqual(recovery["status"], "ready_for_review")

    def test_a_repair_answer_that_never_validates_loses_one_round_not_the_build(self):
        repairs = {"n": 0}

        def repair(_text):
            repairs["n"] += 1
            if repairs["n"] <= 4:  # round 1: the answer, its repair, the fresh try and its repair are all rejected
                data = {"message": "Edited.", "question": None, "handoff_summary": "Edited.", "artifact": {"files": [], "notes": "x"}}
                return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
            return reply({ENGINE: ORIGINAL})

        provider = Scripted(on_build=broken_build, on_repair=repair)
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        self.assertIn("build.repair_skipped", self.types(run))
        self.assertIn("build.completed", self.types(run))

    def test_a_qa_report_that_will_not_validate_does_not_cost_a_passing_build(self):
        provider = Tweaked(("tester", lambda data: data["artifact"].update(results=[])), repeat_bad=True)
        original = provider.generate

        def generate(request):
            # break only the QA report, not the test plan
            if request.agent_id == "tester" and request.metadata.get("key") == "qa_report":
                return original(request)
            response = Tweaked.__mro__[1].generate(provider, request)
            provider.requests.append(request)
            return response

        provider.generate = generate
        client, run_id, plan = self.run_to_end(provider)
        self.assertEqual(plan["status"], "ready_for_review")
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        self.assertIn("qa.skipped", self.types(run))
        self.assertIn("build.completed", self.types(run))


if __name__ == "__main__":
    unittest.main()
