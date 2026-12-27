"""Guided setup: a brief agreed with the user before planning (docs/api-contract.md, "Guided setup").

Most people send one line and do not know what they could ask for; the agents used to guess. These tests hold the parts
that must not depend on the model: what the user chose survives every round, a guess is never shown as their words, every
chosen feature gets a criterion, and no failure of the setup stops a run.
"""

import copy
import json
import os
import re
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from module_platform import brief, healing
from module_platform.api import create_app
from module_platform.artifacts import ArtifactSchemas
from module_platform.providers import ReplayProvider
from module_platform.providers.base import ModelResponse, ProviderError
from module_platform.skills import estimate_tokens
from test_workflow import FIXTURE, PROJECT_ROOT, Helpers

THIN = "a module about PCA"
DETAILED = (PROJECT_ROOT / "docs" / "campaign" / "08-pca.txt").read_text(encoding="utf-8")
PROMPT = PROJECT_ROOT / "config" / "agents" / "guided-setup.md"


def question(number, text=None, **changes):
    return {"id": f"Q{number}", "group": "Learners", "question": text or f"Question number {number}?", "why": "it matters",
            "options": [{"value": "a", "label": "Choice A", "explain": "one"}, {"value": "b", "label": "Choice B", "explain": "two"}],
            "recommended": ["a"], "multiple": False, **changes}


def proposal(features=6, questions=(), **changes):
    levels = ["core", "core", "recommended", "recommended", "advanced", "advanced"]
    return {"topic": "Principal component analysis", "understanding": "Learners see how many variables become a few directions.",
            "features": features if isinstance(features, list) else
            [{"title": f"Feature {'ABCDEFGHIJKLMNOP'[i]}", "why": "shows something", "level": levels[i % 6]} for i in range(features)],
            "questions": list(questions), "settled": [], "assumptions": ["runs offline"], "out_of_scope": [], **changes}


class Setup(ReplayProvider):
    """The replay provider with chosen setup rounds (the last repeats); None in the list makes that call fail."""

    def __init__(self, *rounds, task=None):
        super().__init__(FIXTURE)
        self.rounds, self.task, self.requests, self.hold, self.waiting = list(rounds), task, [], None, False

    def asked(self, key="setup_brief"):
        return [r for r in self.requests if r.metadata.get("key") == key]

    def generate(self, request):
        self.requests.append(request)
        key = request.metadata.get("key")
        if key == "setup_brief" and self.rounds:
            if self.hold:
                self.waiting = True
                self.hold.wait(20)
            artifact = self.rounds[min(len(self.asked()), len(self.rounds)) - 1]
            if artifact is None:
                raise ProviderError("Claude request failed: refused for a test")
            data = {"message": "Here is what I suggest.", "artifact": copy.deepcopy(artifact)}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={"replayed": True})
        response = super().generate(request)
        if key == "task_spec" and self.task:
            data = copy.deepcopy(response.structured_output)
            self.task(data, len(self.asked("task_spec")))
            return ModelResponse(text=json.dumps(data), structured_output=data, usage=response.usage)
        return response


class SetupHelpers(Helpers):
    held = None

    def hold_next(self, provider):
        """The next setup call hangs, as when the platform is stopped during it; it is let go when the test ends."""
        def let_go():
            provider.hold.set()
            for thread in threading.enumerate():
                if thread.name.endswith("(_prepare)"):
                    thread.join(10)
        provider.hold, self.held = threading.Event(), provider
        self.addCleanup(let_go)

    def begin(self, provider, prompt=THIN, **extra):
        client = self.make_client({"replay": provider})
        return client, *self.begin_run(client, prompt, **extra)

    def begin_run(self, client, prompt=THIN, **extra):
        run = client.post("/api/v1/runs", json={"goal": prompt, "setup": True, **extra}).get_json()
        self.assertEqual(client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": prompt}).status_code, 202)
        return run["id"], self.wait_settled(client, run["id"])

    def send(self, client, run_id, action, status=202, **body):
        response = client.post(f"/api/v1/runs/{run_id}/brief", json={"action": action, **body})
        self.assertEqual(response.status_code, status, response.get_json())
        return self.wait_settled(client, run_id) if status == 202 else response.get_json()

    def types(self, run):
        return [e["type"] for e in run["events"]]


class ReplayRounds(SetupHelpers):
    def test_thin_prompt_goes_through_two_rounds_to_a_plan_that_has_every_chosen_feature(self):
        client, run_id, run = self.begin(ReplayProvider(FIXTURE), "a module about finding equations from data")
        first = run["brief"]
        self.assertEqual((run["status"], run["stage"], first["round"], first["status"]), ("awaiting_user", "intake", 1, "proposed"))
        self.assertNotIn("workflow.started", self.types(run))
        self.assertTrue(6 <= len(first["questions"]) <= 10 and 6 <= len(first["features"]) <= 12)
        self.assertEqual({f["id"]: f["selected"] for f in first["features"]}["F8"], False, "an advanced feature is offered, not chosen")
        for q in first["questions"]:
            self.assertLessEqual(set(q["recommended"]), {o["value"] for o in q["options"]})
            self.assertTrue(q["why"] and all(o["explain"] for o in q["options"]))

        run = self.send(client, run_id, "refine", features={"F5": False, "F8": True}, answers={"Q1": ["first_year"]}, unsure=["Q4"],
                        notes="It is for a one-hour lab")
        second = run["brief"]
        self.assertEqual(second["round"], 2)
        self.assertNotIn("artifact.rejected", self.types(run))
        self.assertEqual(second["questions"][0]["id"], "Q4")
        self.assertNotEqual(second["questions"][0]["why"], first["questions"][3]["why"], "explained again, not repeated")
        self.assertTrue(1 <= len(second["questions"]) - 1 <= 3, "new questions follow")
        chosen = {f["id"]: f["selected"] for f in second["features"]}
        self.assertEqual((chosen["F5"], chosen["F8"], chosen["F9"]), (False, True, True))

        done = self.send(client, run_id, "confirm")
        self.assertIn("plan.ready", self.types(done))
        self.assertNotIn("question.asked", self.types(done))
        self.assertEqual(done["brief"]["status"], "confirmed")
        spec = client.get(f"/api/v1/runs/{run_id}/artifacts").get_json()["task_spec"]
        self.assertEqual([f["feature_id"] for f in spec["feature_criteria"]], ["F1", "F2", "F3", "F4", "F6", "F7", "F8", "F9"])

    def test_build_summary_says_for_each_feature_whether_it_is_there(self):
        client, run_id, _ = self.begin(ReplayProvider(FIXTURE))
        self.send(client, run_id, "confirm", features={"F1": False})
        client.post(f"/api/v1/runs/{run_id}/approve")
        done = self.wait_settled(client, run_id)
        built = next(e["data"] for e in done["events"] if e["type"] == "build.completed")
        status = {f["id"]: f["status"] for f in built["features"]}
        self.assertNotIn("F1", status)
        self.assertEqual((status["F3"], status["F4"]), ("there", "not_checked"))
        summary = next(m["content"] for m in done["messages"] if "The features you chose:" in m["content"])
        self.assertRegex(summary, r"- Threshold and library controls: there, checked by T5: .*passed.*\(AC3\)")
        self.assertRegex(summary, r"- Check on an unseen trajectory: built from the plan, but no test exercised it")


class Rounds(SetupHelpers):
    def test_thin_prompt_with_too_few_questions_is_asked_for_more_once(self):
        provider = Setup(proposal(questions=[question(1)]), proposal(questions=[question(i) for i in range(1, 8)]))
        _, _, run = self.begin(provider)
        self.assertEqual(len(run["brief"]["questions"]), 7)
        self.assertEqual(len(provider.asked()), 2)
        self.assertIn("ask at least 6", provider.asked()[1].messages[-1]["content"])
        self.assertEqual(provider.asked()[0].metadata["tier"], "strong")
        self.assertIn("ask 6 to 10 questions and propose 6 to 12 features", provider.asked()[0].system_prompt)

    def test_a_brief_that_stays_too_short_is_still_used(self):
        provider = Setup(proposal(questions=[question(1)]))
        _, _, run = self.begin(provider)
        self.assertEqual((len(run["brief"]["questions"]), len(provider.asked())), (1, 2))

    def test_detailed_prompt_is_asked_only_what_it_leaves_open(self):
        provider = Setup(proposal(settled=[
            {"question": "Which data?", "answer": "The wine and digits datasets", "said": "scikit-learn's bundled wine dataset"},
            {"question": "Who is it for?", "answer": "First-year students", "said": "first-year students"},
            {"question": "How is PCA computed?", "answer": "With numpy", "said": "Implement PCA yourself with numpy"}], questions=[question(1, "Who is it for?")]))
        client, run_id, run = self.begin(provider, DETAILED)
        self.assertEqual(len(provider.asked()), 1, "one question is enough for a detailed request")
        self.assertIn("do not ask about it again", provider.asked()[0].system_prompt)
        settled = {s["question"]: s["source"] for s in run["brief"]["settled"]}
        self.assertEqual(settled, {"Which data?": "request", "How is PCA computed?": "request"})
        self.assertIn("Who is it for? First-year students", run["brief"]["assumptions"], "a guess is not the user's word")
        self.assertEqual([q["question"] for q in run["brief"]["questions"]], ["Who is it for?"])

    def test_nothing_open_says_so(self):
        _, _, run = self.begin(Setup(proposal()), DETAILED)
        self.assertEqual((run["brief"]["complete"], run["status"]), (True, "awaiting_user"))
        self.assertIn("Nothing is open", run["messages"][-1]["content"])

    def test_refine_explains_what_the_user_is_unsure_about_and_keeps_every_choice(self):
        first = [question(i) for i in range(1, 7)]
        clearer = question(3, why="Think of wine: thirteen measurements become two.")
        provider = Setup(proposal(questions=first), proposal(0, [question(9, "Something new?")]), proposal(0, [clearer, question(1), question(2)]))
        client, run_id, _ = self.begin(provider)
        run = self.send(client, run_id, "refine", features={"F1": False, "F5": True}, answers={"Q1": ["b"], "Q2": ["a few plots, please"]}, unsure=["Q3"])
        # the first answer ignored the question the user was unsure about, so it was asked for by name
        self.assertIn("unsure about Q3", provider.asked()[2].messages[-1]["content"])
        request = provider.asked()[1].messages[0]["content"]
        for text in ("Q1 Question number 1? -> Choice B (the user's choice)", "-> a few plots, please", "Features they do not want: F1", '"id": "Q3"'):
            self.assertIn(text, request)
        now = run["brief"]
        self.assertEqual({f["id"]: f["selected"] for f in now["features"]}, {"F1": False, "F2": True, "F3": True, "F4": True, "F5": True, "F6": False})
        self.assertEqual({s["id"]: (s["answer"], s["source"]) for s in now["settled"]}["Q1"], ("Choice B", "user"))
        self.assertEqual({s["id"]: s["source"] for s in now["settled"]}["Q4"], "recommended")
        # Q1 was answered with an option: not asked again. Q2 was free text: a follow-up may ask what is meant.
        self.assertEqual([(q["id"], q.get("settles")) for q in now["questions"]], [("Q3", None), ("Q7", ["Q2"])])
        self.assertIn("thirteen measurements", now["questions"][0]["why"])

    def test_contradiction_becomes_a_question_and_the_answer_goes_first_in_the_plan(self):
        first = [question(1, "Who is it for?", options=[{"value": "first_year", "label": "First-year students", "explain": "x"}]),
                 question(2, "How deep is the mathematics?", options=[{"value": "full", "label": "Full derivation", "explain": "x"}])] + [question(i) for i in range(3, 7)]
        way_out = question("", "First-year students and a full derivation pull apart: which way?", settles=["Q1", "Q2", "Q99"],
                           options=[{"value": "short", "label": "A short version, the derivation on request", "explain": "x"}], recommended=["short"])
        provider = Setup(proposal(questions=first), proposal(0, [way_out]))
        client, run_id, _ = self.begin(provider)
        run = self.send(client, run_id, "refine", answers={"Q1": ["first_year"], "Q2": ["full"]})
        self.assertIn("pull against each other", provider.asked()[1].system_prompt)
        self.assertEqual([(q["id"], q["settles"]) for q in run["brief"]["questions"]], [("Q7", ["Q1", "Q2"])])
        self.send(client, run_id, "confirm", answers={"Q7": ["short"]})
        context = provider.asked("task_spec")[0].messages[0]["content"]
        self.assertIn("A short version, the derivation on request (recommended, and the user kept it; where they differ this goes before: "
                      "Who is it for? / How deep is the mathematics?)", context)

    def test_the_third_round_is_the_last_and_keeps_what_the_user_says(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]), proposal(0, [question(20, "Second round?")]), proposal(0, [question(21, "Third round?")]))
        client, run_id, _ = self.begin(provider)
        self.send(client, run_id, "refine")
        run = self.send(client, run_id, "refine")
        self.assertEqual(run["brief"]["round"], 3)
        self.assertIn("No further round follows", provider.asked()[2].system_prompt)
        self.assertNotIn("No further round follows", provider.asked()[1].system_prompt)
        run = self.send(client, run_id, "refine", answers={"Q8": ["b"]}, features={"F2": False}, notes="Use wine data")
        self.assertEqual((len(provider.asked()), run["brief"]["round"], run["status"]), (3, 3, "awaiting_user"))
        self.assertIn("last of 3 rounds", run["messages"][-1]["content"])
        self.assertEqual(run["brief"]["settled"][-1]["answer"], "Choice B")
        done = self.send(client, run_id, "confirm")
        self.assertFalse(done["brief"]["features"][1]["selected"])
        self.assertIn("Use wine data", provider.asked("task_spec")[0].messages[0]["content"])

    def test_confirm_without_answers_takes_the_recommendations_and_says_so(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]))
        client, run_id, _ = self.begin(provider)
        done = self.send(client, run_id, "confirm", unsure=["Q2"])
        self.assertIn("plan.ready", self.types(done))
        self.assertEqual({(s["answer"], s["source"]) for s in done["brief"]["settled"]}, {("Choice A", "recommended")})
        self.assertEqual(len(done["brief"]["settled"]), 6)
        for key in ("task_spec", "research_brief", "ui_spec", "design_spec", "test_plan", "project_plan"):
            self.assertIn("Confirmed brief.", provider.asked(key)[0].messages[0]["content"], key)
        self.assertIn("(recommended, and the user kept it)", provider.asked("task_spec")[0].messages[0]["content"])
        self.assertIn("two confirmed points cannot both hold", provider.asked("research_brief")[0].messages[0]["content"])

    def test_a_chat_message_is_a_note_on_the_open_brief(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]),
                         proposal(features=[{"title": "Images of digits", "why": "x", "level": "advanced", "selected": True},
                                               {"id": "F1", "title": "Feature A", "why": "x", "level": "core", "selected": False, "said": "drop feature A"},
                                               {"id": "F2", "title": "Feature B", "why": "x", "level": "core", "selected": False, "said": "never said this"}],
                                  settled=[{"id": "Q1", "question": "Question number 1?", "answer": "Teachers", "said": "it is for teachers"}]))
        client, run_id, _ = self.begin(provider)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Please drop feature A, it is for teachers, and show digits"})
        run = self.wait_settled(client, run_id)
        self.assertIn("drop feature A", provider.asked()[1].messages[0]["content"])
        self.assertEqual(run["brief"]["round"], 2)
        chosen = {f["title"]: f["selected"] for f in run["brief"]["features"]}
        self.assertEqual((chosen["Feature A"], chosen["Feature B"], chosen["Images of digits"]), (False, True, True))
        self.assertEqual(next(s for s in run["brief"]["settled"] if s["id"] == "Q1")["answer"], "Teachers")

    def test_the_brief_carries_the_choices_and_own_answers_are_not_needed_in_the_notes(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]), proposal(0, [question(3)], changes=[
            {"text": "Shorter guide", "why": "you have one hour"}, {"why": "no text"}]))
        client, run_id, first = self.begin(provider)
        self.assertEqual([first["brief"][k] for k in ("answers", "unsure", "other", "changes")], [{}, [], {}, []])
        self.hold_next(provider)
        body = {"features": {"F2": False}, "answers": {"Q1": ["a"], "Q2": ["b"], "Q3": []}, "unsure": ["Q3"], "other": {"Q4": "both, one after the other", "Q3": "maybe b"},
                "notes": "One hour in total\nMy answer to \u201cQuestion number 4?\u201d: both, one after the other"}
        client.post(f"/api/v1/runs/{run_id}/brief", json={"action": "refine", **body})
        working = client.get(f"/api/v1/runs/{run_id}").get_json()  # while the agent writes, the form still shows what was sent
        self.assertEqual((working["status"], len(working["brief"]["questions"]), working["brief"]["unsure"]), ("active", 6, ["Q3"]))
        self.assertEqual(working["brief"]["other"], {"Q3": "maybe b", "Q4": "both, one after the other"})
        self.assertFalse(working["brief"]["features"][1]["selected"])
        provider.hold.set()
        run = self.wait_settled(client, run_id)
        self.assertEqual([m["content"] for m in run["messages"] if m["role"] == "user"], [THIN, "One hour in total"])
        self.assertIn("they typed: maybe b", provider.asked()[1].messages[0]["content"])
        now = run["brief"]
        self.assertEqual((now["answers"], now["unsure"]), ({"Q1": ["a"], "Q2": ["b"]}, []))
        self.assertEqual(now["changes"], [{"text": "Shorter guide", "why": "you have one hour"}])
        source = {s["id"]: (s["answer"], s["source"]) for s in now["settled"]}
        # The form comes with the recommendation picked: sending it back is not the user saying so.
        self.assertEqual((source["Q1"], source["Q2"], source["Q4"]), (("Choice A", "recommended"), ("Choice B", "user"), ("both, one after the other", "user")))
        self.assertEqual(next(e["data"] for e in reversed(run["events"]) if e["type"] == "brief.proposed"), now)

        done = self.send(client, run_id, "confirm", other={"Q3": "my own words"}, notes="Go")
        confirmed = next(e["data"] for e in done["events"] if e["type"] == "brief.confirmed")
        self.assertEqual({k: confirmed[k] for k in ("features", "answers", "unsure", "other", "notes")},
                         {"features": {}, "answers": {}, "unsure": [], "other": {"Q3": "my own words"}, "notes": "Go"})
        self.assertEqual(done["brief"]["other"]["Q3"], "my own words")
        self.assertIn("my own words (the user's choice)", provider.asked("task_spec")[0].messages[0]["content"])

    def test_an_earlier_decision_can_be_opened_or_changed_again(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]), proposal(0), proposal(0, [question(1)]))
        client, run_id, _ = self.begin(provider)
        self.send(client, run_id, "refine", answers={"Q1": ["b"]})
        run = self.send(client, run_id, "refine", unsure=["Q1"], answers={"Q2": ["b"]})
        self.assertEqual([q["id"] for q in run["brief"]["questions"]], ["Q1"])
        self.assertEqual(next(s["answer"] for s in run["brief"]["settled"] if s["id"] == "Q2"), "Choice B")

    def test_wrong_ids_and_wrong_moments_are_refused_without_changing_anything(self):
        client, run_id, run = self.begin(Setup(proposal(questions=[question(i) for i in range(1, 7)])))
        for body in ({"action": "go"}, {"action": "confirm", "answers": {"Q77": ["a"]}}, {"action": "confirm", "features": {"F1": "yes"}},
                     {"action": "refine", "unsure": ["F1"]}, {"action": "confirm", "answers": ["a"]}):
            self.send(client, run_id, body.pop("action"), status=400, **body)
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}").get_json()["revision"], run["revision"])
        self.send(client, run_id, "confirm")
        self.send(client, run_id, "confirm", status=400)


class NothingIsLost(SetupHelpers):
    def restart(self, provider, old=None):
        """A new platform on the same data; the old one, if a call hangs, has gone quiet first. `old`: the client of a
        platform that was closed (its lock is released, as when a process ends); without it the old one still runs."""
        for _ in range(500):
            if self.held is None or self.held.waiting:
                break
            time.sleep(0.01)
        if old is not None:
            old.application.extensions["module_foundry"]["orchestrator"].store.server.close()
        app = create_app(PROJECT_ROOT, self.data_root, providers={"replay": provider}, stream_poll=0.01)
        app.testing = True
        return app.test_client()

    def test_restart_with_an_open_brief(self):
        client, run_id, before = self.begin(ReplayProvider(FIXTURE))
        client = self.restart(ReplayProvider(FIXTURE), client)
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}").get_json()["brief"], before["brief"])
        run = self.send(client, run_id, "refine", answers={"Q1": ["graduate"]})
        self.assertEqual(run["brief"]["round"], 2)
        client = self.restart(ReplayProvider(FIXTURE), client)
        done = self.send(client, run_id, "confirm")
        self.assertIn("plan.ready", self.types(done))
        self.assertEqual(done["brief"]["settled"][0]["answer"], "Graduate students or researchers")

    def test_restart_while_the_next_round_is_being_written(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]))
        client, run_id, _ = self.begin(provider)
        self.hold_next(provider)
        client.post(f"/api/v1/runs/{run_id}/brief", json={"action": "refine", "answers": {"Q1": ["b"]}, "unsure": ["Q2"], "features": {"F1": False}})
        client = self.restart(ReplayProvider(FIXTURE), client)
        run = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertEqual(run["status"], "awaiting_user")
        self.assertEqual([q["id"] for q in run["brief"]["questions"]], ["Q2"])
        self.assertEqual((run["brief"]["settled"][0]["answer"], run["brief"]["features"][0]["selected"]), ("Choice B", False))

    def test_a_round_another_running_platform_works_on_is_left_alone(self):
        provider = Setup(proposal())
        client = self.make_client({"replay": provider})
        self.hold_next(provider)
        run = client.post("/api/v1/runs", json={"goal": THIN, "setup": True}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": THIN})
        self.assertEqual(self.restart(Setup()).get(f"/api/v1/runs/{run['id']}").get_json()["status"], "active")

    def test_restart_before_the_first_brief(self):
        provider = Setup(proposal())
        client = self.make_client({"replay": provider})
        self.hold_next(provider)
        run = client.post("/api/v1/runs", json={"goal": THIN, "setup": True}).get_json()
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": THIN})
        client = self.restart(ReplayProvider(FIXTURE), client)
        self.assertEqual(client.get(f"/api/v1/runs/{run['id']}").get_json()["status"], "awaiting_user")
        client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "go on"})
        self.assertEqual(self.wait_settled(client, run["id"])["brief"]["round"], 1)


class WhenTheSetupFails(SetupHelpers):
    def test_an_invalid_brief_is_retried_then_the_run_plans_the_old_way(self):
        provider = Setup({"topic": "PCA"})
        client, run_id, run = self.begin(provider)
        self.assertEqual(len(provider.asked()), 2 * (healing.AUTO_RETRIES + 1))
        self.assertIn("rejected by the platform's checks", provider.asked()[2].messages[0]["content"])
        self.assertIn("brief.skipped", self.types(run))
        self.assertIsNone(run["brief"])
        self.assertTrue(any("plans straight from your request" in m["content"] for m in run["messages"]))
        self.assertEqual(run["status"], "awaiting_user")  # the Project Manager's own question, as without a setup
        self.assertIn("question.asked", self.types(run))
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
        self.assertIn("plan.ready", self.types(self.wait_settled(client, run_id)))

    def test_a_later_round_that_fails_gives_the_brief_back_with_the_choices(self):
        provider = Setup(proposal(questions=[question(i) for i in range(1, 7)]), None)
        client, run_id, _ = self.begin(provider)
        run = self.send(client, run_id, "refine", answers={"Q1": ["b"]}, unsure=["Q2"])
        self.assertEqual((run["status"], run["brief"]["round"], run["brief"]["settled"][0]["answer"]), ("awaiting_user", 1, "Choice B"))
        self.assertEqual([q["id"] for q in run["brief"]["questions"]], ["Q2"])
        self.assertIn("plan.ready", self.types(self.send(client, run_id, "confirm")))

    @mock.patch.object(healing, "TRANSIENT_DELAYS", ())
    def test_a_busy_service_is_tried_again(self):
        provider = Setup(proposal())
        calls, original = [], provider.generate

        def busy(request):
            calls.append(request)
            if len(calls) == 1:
                raise ProviderError("Claude request failed: overloaded")
            return original(request)
        provider.generate = busy
        _, _, run = self.begin(provider, DETAILED)
        self.assertEqual(run["brief"]["round"], 1)
        self.assertIn("workflow.retried", self.types(run))


class FeaturesBecomeCriteria(SetupHelpers):
    def spec(self, client, run_id):
        return client.get(f"/api/v1/runs/{run_id}/artifacts").get_json()["task_spec"]

    def test_a_feature_without_a_criterion_is_asked_for_by_name(self):
        def forget(data, call):
            if call == 1:
                data["artifact"]["feature_criteria"] = [f for f in data["artifact"]["feature_criteria"] if f["feature_id"] != "F4"]
        provider = Setup(task=forget)
        client, run_id, _ = self.begin(provider)
        done = self.send(client, run_id, "confirm")
        self.assertIn("plan.ready", self.types(done))
        self.assertIn("F4 'Check on an unseen trajectory'", provider.asked("task_spec")[1].messages[-1]["content"])
        self.assertEqual(len(provider.asked("task_spec")), 2)

    def test_code_writes_the_criterion_when_it_is_still_missing(self):
        agreed = {"features": [{"id": "F1", "title": "Scree plot", "why": "Shows how much each direction keeps", "level": "core", "selected": True},
                               {"id": "F2", "title": "Biplot", "why": "x", "level": "advanced", "selected": False}]}
        spec = {"acceptance_criteria": [{"id": "AC1", "statement": "Something else entirely", "verification": "unit_test"}], "feature_criteria": {"F1": ["AC9"], "F2": ["AC1"]}}
        brief.link_features(agreed, spec)
        self.assertEqual(spec["feature_criteria"], [])
        self.assertIn("F1 'Scree plot'", brief.feature_gaps(agreed, spec)[0])
        self.assertEqual(brief.add_criteria(agreed, spec), ["AC2: Scree plot"])
        self.assertEqual(spec["feature_criteria"], [{"feature_id": "F1", "feature": "Scree plot", "criterion_ids": ["AC2"]}])
        self.assertEqual(brief.feature_gaps(agreed, spec), [])

    def test_the_run_keeps_a_feature_the_project_manager_never_maps(self):
        provider = Setup(task=lambda data, call: data["artifact"].pop("feature_criteria"))
        client, run_id, _ = self.begin(provider)
        client.post(f"/api/v1/runs/{run_id}/brief", json={"action": "confirm"})
        done = self.wait_settled(client, run_id)  # the recorded design knows five criteria, so this replay stops there
        spec = self.spec(client, run_id)
        self.assertEqual(len(spec["feature_criteria"]), 7)
        self.assertEqual(len(spec["acceptance_criteria"]), 12)
        self.assertTrue(any(e["type"] == "artifact.tidied" and "added AC6" in e["data"]["changes"][0] for e in done["events"]))

    def test_one_catch_all_criterion_is_not_enough(self):
        agreed = {"features": [{"id": f"F{i}", "title": f"Part {i}", "why": "x", "level": "core", "selected": True} for i in range(1, 5)]}
        spec = {"acceptance_criteria": [{"id": "AC1"}, {"id": "AC2"}], "feature_criteria": [{"feature_id": f"F{i}", "criterion_ids": ["AC1"]} for i in range(1, 4)]
                + [{"feature_id": "F4", "criterion_ids": ["AC1", "AC2"]}]}
        brief.link_features(agreed, spec)
        gaps = brief.feature_gaps(agreed, spec)
        self.assertEqual(len(gaps), 1)
        self.assertIn("AC1 alone stands for F1 'Part 1', F2 'Part 2', F3 'Part 3'", gaps[0])


class FeatureRuns(SetupHelpers):
    def test_setup_of_an_addition_knows_the_module_and_stays_short(self):
        provider = Setup()
        client = self.make_client({"replay": provider})
        project = client.post("/api/v1/projects", json={"name": "Equations"}).get_json()["id"]
        first, _ = self.begin_run(client, "a module about finding equations", project_id=project)
        self.send(client, first, "confirm")
        client.post(f"/api/v1/runs/{first}/approve")
        self.wait_settled(client, first)

        provider.rounds = [proposal(questions=[question(i) for i in range(1, 9)], features=[
            {"title": "Known systems to start from", "why": "x", "level": "core"}, {"title": "Noise slider", "why": "x", "level": "core"},
            {"title": "Noise comparison plot", "why": "x", "level": "recommended"}])]
        provider.requests.clear()
        run_id, run = self.begin_run(client, "add noise", project_id=project)
        self.assertEqual(run["kind"], "feature")
        self.assertEqual([f["title"] for f in run["brief"]["features"]], ["Noise slider", "Noise comparison plot"], "what exists is not proposed again")
        self.assertEqual(len(run["brief"]["questions"]), 5)
        request = provider.asked()[0]
        self.assertIn("The module below already works", request.system_prompt)
        self.assertIn("ask 3 to 5 questions and propose 2 to 6 features", request.system_prompt)
        for text in ("a module about finding equations", "thr_s:slider", "engine/", "Upper-level undergraduates"):
            self.assertIn(text, request.messages[0]["content"])

    def test_a_direct_change_run_has_no_setup(self):
        client = self.make_client({"replay": Setup()})
        project = client.post("/api/v1/projects", json={"name": "Changed"}).get_json()
        Path(project["module_dir"], "Changed.py").write_text("from bokeh.io import curdoc\ncurdoc()\n")
        run = client.post("/api/v1/runs", json={"goal": "bigger title", "project_id": project["id"], "mode": "change", "setup": True}).get_json()
        self.assertEqual(run["kind"], "change")
        self.assertNotIn("setup", run["events"][0]["data"])


class WithoutSetup(SetupHelpers):
    def test_a_run_without_setup_plans_at_once_and_is_told_nothing_new(self):
        provider = Setup()
        client = self.make_client({"replay": provider})
        run_id = self.start(client)
        paused = self.wait_settled(client, run_id)
        self.assertEqual((paused["stage"], paused["brief"]), ("planning", None))
        self.assertEqual(provider.asked(), [])
        request = provider.asked("task_spec")[0]
        self.assertNotIn("feature_criteria", request.system_prompt.split("Reply with one JSON object")[1] + request.messages[0]["content"])
        self.assertNotIn("guided", request.metadata)
        self.assertIn("the request is ambiguous about the goal", request.messages[0]["content"])
        self.send(client, run_id, "confirm", status=400)

    def test_the_board_says_what_the_setup_waits_for(self):
        client = self.make_client({"replay": ReplayProvider(FIXTURE)})
        project = client.post("/api/v1/projects", json={"name": "Board"}).get_json()["id"]
        self.begin_run(client, project_id=project)
        shown = client.get(f"/api/v1/projects/{project}").get_json()
        self.assertEqual((shown["column"], shown["reason"]), ("needs_you", "Planning it with you: 8 questions to look at"))


class Tidying(unittest.TestCase):
    def tidy(self, raw, **kw):
        result, weak, changes = brief.tidy(raw, kw.pop("before", None), kw.pop("said", THIN), **kw)
        schemas = ArtifactSchemas.load(PROJECT_ROOT / "config" / "schemas")
        self.assertEqual(schemas.validate("setup_brief", result), [])
        return result, weak, changes

    def test_clear_slips_are_fixed_without_asking_the_model(self):
        result, _, changes = self.tidy(proposal(features=[
            "Scree plot", {"id": "F1", "title": "Biplot", "why": "x", "level": "Must have"}, {"id": "F1", "title": "scree  plot", "why": "x", "level": "core"},
            {"title": "Kernel", "why": "x", "level": "nice extra (advanced)"}], questions=[
            question(1, options=["First-year students", {"label": "Graduates"}, "Other", "Not sure"], recommended="Graduates"),
            question(1, "A second one with the same id?", recommended=["Something not listed"]),
            question(1, "Several at once?", recommended=["a", "b"]),
            question(4, "No recommendation?", recommended=None),
            question(5, "No options at all?", options=[], recommended=[]), {"id": "Q9"}]))
        self.assertEqual([(f["id"], f["title"], f["level"], f["selected"]) for f in result["features"]],
                         [("F1", "Scree plot", "recommended", True), ("F2", "Biplot", "core", True), ("F3", "Kernel", "advanced", False)])
        q = result["questions"]
        self.assertEqual([x["id"] for x in q], ["Q1", "Q2", "Q3", "Q4"])
        self.assertEqual([o["value"] for o in q[0]["options"]], ["first_year_students", "graduates"])
        self.assertEqual(q[0]["recommended"], ["graduates"])
        self.assertEqual((q[1]["options"][-1]["label"], q[1]["recommended"]), ("Something not listed", ["something_not_listed"]))
        self.assertTrue(q[2]["multiple"])
        self.assertEqual(q[3]["recommended"], ["a"])
        self.assertTrue(changes)

    def test_too_many_are_cut_and_advanced_features_go_first(self):
        result, _, _ = self.tidy(proposal(16, [question(i) for i in range(1, 15)]))
        self.assertEqual((len(result["questions"]), len(result["features"])), (10, 12))
        self.assertEqual({f["level"] for f in result["features"]}, {"core", "recommended"})

    def test_quoted_words_must_be_the_users(self):
        self.assertTrue(brief.stated("bundled wine dataset", DETAILED))
        self.assertFalse(brief.stated("art", "a chart about PCA"))
        self.assertFalse(brief.stated("", THIN))
        self.assertFalse(brief.stated("for first-year students", THIN))

    def test_titles_in_other_alphabets_stay_apart(self):
        result, _, _ = self.tidy(proposal(features=[{"title": "主成分", "why": "说明一下", "level": "core"}, {"title": "碎石图", "why": "说明一下", "level": "core"}]))
        self.assertEqual(len(result["features"]), 2)

    def test_the_prompt_stays_small_and_leaves_no_placeholder(self):
        text = PROMPT.read_text(encoding="utf-8")
        self.assertLessEqual(estimate_tokens(text), 1500)
        self.assertEqual(set(re.findall(r"{(\w+)}", text)), {"words", "questions", "features", "questions_max", "round", "rounds"})


if __name__ == "__main__":
    unittest.main()
