"""The agents work as a team: they ask each other, correct their own part, put their heads together when stuck, and the Project Manager
accepts the work by the code. The user: "that is what multi-agent means" (2026-12-28)."""

import copy
import json
import unittest

from module_platform import colleagues
from module_platform.providers.base import ModelResponse, ProviderError
from test_workflow import Helpers, Tweaked


def answer(message, corrected=None, decided="settled"):
    data = {"message": message, "question": None, "handoff_summary": decided, "artifact": {"corrected": corrected or {}}}
    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


class Team(Tweaked):
    """`asks`: agent -> (colleague, question), asked once instead of its artifact. `answers`: colleague -> their ModelResponse."""

    def __init__(self, asks=None, answers=None, forever=False):
        super().__init__()
        self.asks, self.answers, self.forever = dict(asks or {}), answers or {}, forever

    def generate(self, request):
        if request.metadata.get("key") == "colleague":
            self.requests.append(request)
            given = self.answers[request.agent_id]
            if isinstance(given, Exception):
                raise given
            return given
        key = (request.agent_id, request.metadata.get("key"))
        if key in self.asks:
            to, question = self.asks[key] if self.forever else self.asks.pop(key)
            self.requests.append(request)
            data = {"message": "I need something first.", "question": None, "handoff_summary": "asks", "artifact": None, "ask_colleague": {"to": to, "question": question}}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
        return super().generate(request)

    def last(self, key):
        return [r for r in self.requests if r.metadata.get("key") == key][-1]


class Planning(Helpers):
    def plan(self, provider):
        client, run_id, run = self.run_to_end(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        return run, {e["data"]["name"]: e["data"]["artifact"] for e in run["events"] if e["type"] == "artifact.accepted"}

    def test_a_colleague_answers_and_the_asker_goes_on(self):
        provider = Team({("designer", "ui_spec"): ("researcher", "Which noise level is realistic?")}, {"researcher": answer("Two percent of the spread.")})
        run, _ = self.plan(provider)
        asked, told = ([e["data"] for e in run["events"] if e["type"] == kind] for kind in ("team.asked", "team.answered"))
        self.assertEqual([(a["from"], a["to"]) for a in asked], [("designer", "researcher")])
        self.assertEqual(told[0]["answer"], "Two percent of the spread.")
        self.assertIn("Two percent of the spread.", provider.last("ui_spec").messages[-1]["content"])
        self.assertIn("researcher to designer: settled", provider.last("test_plan").messages[0]["content"])  # every later step knows
        self.assertNotIn("artifact.rejected", [e["type"] for e in run["events"]])

    def test_the_project_manager_has_a_part_corrected_before_the_plan(self):
        """A module about an outbreak that students should "see happen" was planned without anything that moves (live, 2026-12-28)."""
        base = {e["data"]["name"]: e["data"]["artifact"] for e in self.run_to_end(Tweaked())[2]["events"] if e["type"] == "artifact.accepted"}
        tabs = copy.deepcopy(base["ui_spec"]["tabs"])
        tabs[0]["controls"].append({"id": "play", "type": "toggle", "label": "Play"})
        provider = Team({("project_manager", "project_plan"): ("designer", "Nothing can be played, and they want to see it happen.")},
                        {"designer": answer("You are right: a Play button.", {"tabs": tabs, "nonsense": 1})})
        run, parts = self.plan(provider)
        self.assertIn("play", [c["id"] for c in parts["ui_spec"]["tabs"][0]["controls"]])
        self.assertNotIn("nonsense", parts["ui_spec"])
        self.assertEqual(next(e["data"]["changed"] for e in run["events"] if e["type"] == "team.answered"), ["tabs"])
        self.assertIn("plan.ready", [e["type"] for e in run["events"]])

    def test_those_who_wrote_before_are_told_and_our_own_criterion_is_corrected(self):
        """The Project Manager proved a claim of the Researcher wrong; the test plan and the criterion still held it (live, 2026-12-28)."""
        base = {e["data"]["name"]: e["data"]["artifact"] for e in self.run_to_end(Tweaked())[2]["events"] if e["type"] == "artifact.accepted"}
        risks = [*base["research_brief"]["risks"], "0.9 is slower than 0.5 here"]
        ours = next(c for c in base["task_spec"]["acceptance_criteria"] if c.get("source") != "user")

        class Corrects(Team):
            def generate(inner, request):
                response = super().generate(request)
                if request.metadata.get("key") == "project_plan" and response.structured_output.get("artifact"):
                    data = {**copy.deepcopy(response.structured_output), "changed_criteria": [{"criterion_id": ours["id"], "statement": "Momentum 0.5 needs fewer steps than none.", "why": "0.9 does not"}]}
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return response

        cases = copy.deepcopy(base["test_plan"]["cases"])
        cases[0]["description"] = "Momentum 0.5 against none, by the number of steps."
        provider = Corrects({("project_manager", "project_plan"): ("researcher", "0.9 is slower, by the characteristic equation.")},
                            {"researcher": answer("You are right.", {"risks": risks}, "0.5 instead of 0.9"), "builder": answer("Nothing changes."), "tester": answer("One case follows.", {"cases": cases})})
        run, parts = self.plan(provider)
        self.assertEqual([e["data"]["to"] for e in run["events"] if e["type"] == "team.asked"], ["researcher", "builder", "tester"])
        told = next(r for r in provider.requests if r.metadata.get("key") == "colleague" and r.agent_id == "tester").messages[0]["content"]
        self.assertIn("0.5 instead of 0.9", told)
        self.assertIn(f"{ours['id']} now reads: Momentum 0.5 needs fewer steps than none.", told)
        self.assertIn("Momentum 0.5", parts["test_plan"]["cases"][0]["description"])
        kinds = [e["type"] for e in run["events"]]
        self.assertLess(kinds.index("criterion.changed"), kinds.index("plan.ready"))

    def test_a_correction_that_breaks_the_part_is_not_taken(self):
        provider = Team({("tester", "test_plan"): ("designer", "Is there a plot?")}, {"designer": answer("No.", {"tabs": []})})
        run, parts = self.plan(provider)
        self.assertTrue(parts["ui_spec"]["tabs"])
        told = next(e["data"] for e in run["events"] if e["type"] == "team.answered")
        self.assertEqual(told["changed"], [])
        self.assertTrue(told["refused"])  # nobody reads that it was changed
        self.assertEqual(len([r for r in provider.requests if r.metadata.get("key") == "colleague"]), 2)  # given back once, with the reasons
        self.assertIn("ui_spec could not be changed", provider.last("test_plan").messages[-1]["content"])

    def test_a_slip_in_a_correction_is_put_right_by_code(self):
        """The Designer's Play button and pulsing map were agreed and then lost, because one control had a type of another name (live, 2026-12-28)."""
        base = {e["data"]["name"]: e["data"]["artifact"] for e in self.run_to_end(Tweaked())[2]["events"] if e["type"] == "artifact.accepted"}
        tabs = copy.deepcopy(base["ui_spec"]["tabs"])
        tabs[0]["controls"].append({"id": "rings", "type": "Toggle", "label": "Show rings"})
        provider = Team({("tester", "test_plan"): ("designer", "Can they be shown?")}, {"designer": answer("A switch.", {"tabs": tabs})})
        _, parts = self.plan(provider)
        self.assertIn(("rings", "toggle"), [(c["id"], c["type"]) for c in parts["ui_spec"]["tabs"][0]["controls"]])

    def test_questions_end_and_a_silent_colleague_costs_nothing(self):
        for given in (answer("Again: yes."), ProviderError("upstream unavailable")):
            provider = Team({("designer", "ui_spec"): ("researcher", "Sure?")}, {"researcher": given}, forever=True)
            _, _, run = self.run_to_end(provider)
            self.assertEqual(sum(e["type"] == "team.asked" for e in run["events"]), colleagues.PER_STEP)
            self.assertNotEqual(run["status"], "active")

    def test_what_was_said_during_a_repair_ends_when_the_checks_pass(self):
        """Live, 2026-12-29: "the error blocks 11 tests" stayed a settled decision, and the Project Manager sent repaired work back for it."""
        from module_platform.domain import RunRecord
        run = RunRecord.create("Add a tab")
        said = lambda text: run.append_event("team.answered", {"from": "builder", "to": "tester", "decided": text})
        said("one slider per flow")
        run.append_event("plan.approved", {})
        run.append_event("build.checks", {"passed": False})
        said("the scatter error blocks 11 tests")
        self.assertEqual(len(colleagues.agreed(run)), 2)
        run.append_event("build.checks", {"passed": True})
        self.assertEqual(colleagues.agreed(run), ["tester to builder: one slider per flow"])
        said("the marks are grey")
        self.assertEqual([line.split(": ")[1] for line in colleagues.agreed(run)], ["one slider per flow", "the marks are grey"])

    def test_who_can_be_asked(self):
        ask = lambda to, question="why?": colleagues.wanted({"ask_colleague": {"to": to, "question": question}}, "builder")
        self.assertEqual(ask("Project Manager"), ("project_manager", "why?"))
        self.assertIsNone(ask("builder"))
        self.assertIsNone(ask("the user"))
        self.assertIsNone(ask("tester", ""))
        self.assertIsNone(colleagues.wanted({"ask_colleague": None}, "builder"))


class Building(Helpers):
    def test_the_team_is_heard_when_a_repair_did_not_help(self):
        client = self.make_client({"fake": Team(answers={"tester": answer("The test is right."), "researcher": answer("It must be 9.81, not 9.8.")})})
        run_id = self.run_to_end_with(client)
        builder = client.application.extensions["module_foundry"]["builder"]
        views = builder._views(run_id, {"output": "FAIL: test_g"}, [{"cause": "a rounding", "fix": "round less", "refused": False}])
        self.assertIn("- tester: The test is right.", views)
        self.assertIn("- researcher: It must be 9.81, not 9.8.", views)
        run = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertEqual([e["data"]["to"] for e in run["events"] if e["type"] == "team.asked"], ["tester", "researcher"])

    def run_to_end_with(self, client):
        run_id = client.post("/api/v1/runs", json={"goal": "Discover equations"}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Discover equations"})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        return run_id

    def test_an_approved_plan_is_not_corrected_behind_the_users_back(self):
        client = self.make_client({"fake": Team(answers={"designer": answer("I would drop it.", {"sections": []})})})
        run_id = self.run_to_end_with(client)
        flow = client.application.extensions["module_foundry"]["builder"].w
        colleagues.ask(flow, run_id, "builder", "designer", "Do we need the page?")
        run = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertEqual([e["data"]["changed"] for e in run["events"] if e["type"] == "team.answered"], [[]])


if __name__ == "__main__":
    unittest.main()
