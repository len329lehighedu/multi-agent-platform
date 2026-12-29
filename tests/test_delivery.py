"""A person who asks for something always gets something to open, with what is not right yet listed and a way on for each
(decision of 2026-12-28, after a run whose agents repaired for $3 and handed over nothing)."""

import json
import unittest
from types import SimpleNamespace

from module_platform import delivery
from module_platform.domain import RunRecord
from module_platform.providers.base import ProviderError
from test_build import BROKEN, DEAD, ENGINE, Scripted, reply
from test_self_healing import ORIGINAL, broken_build
from test_stopped_runs import StoppedHelpers

SMOKE = "tests/test_engine.py"


class Watched(Scripted):
    """Keeps what each agent was asked, by the request's key."""

    def __init__(self, **handlers):
        super().__init__(**handlers)
        self.asked = []

    def generate(self, request):
        self.asked.append((request.metadata.get("key", ""), request.messages[0]["content"]))
        return super().generate(request)

    def texts(self, key):
        return [text for asked, text in self.asked if asked == key]


class HandedOver(StoppedHelpers):
    def last(self, run, kind):
        return [e["data"] for e in run["events"] if e["type"] == kind][-1]

    def press(self, client, run_id, action, **body):
        response = client.post(f"/api/v1/runs/{run_id}/{action}", json=body)
        self.assertIn(response.status_code, (200, 202), response.get_json())
        return self.wait_settled(client, run_id)

    def change(self, client, run_id, request):
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/chat", json={"content": request}).status_code, 202)
        return self.wait_settled(client, run_id)

    def broken(self):
        """A finished build that opens and has one failing check."""
        provider = Watched(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: BROKEN}))
        client, run_id, run = self.built(provider)
        self.assertEqual((run["status"], run["recovery"]["kind"]), ("ready_for_review", "open_points"))
        return provider, client, run_id, run

    def test_a_try_that_makes_it_worse_or_crashes_leaves_what_was_there(self):
        provider, client, run_id, _ = self.broken()

        def crash(_text):
            raise RuntimeError("a bug in the platform")

        for repair in (lambda _t: reply({ENGINE: DEAD}), crash):
            provider.handlers["repair"] = repair
            run = self.press(client, run_id, "retry")
            self.assertEqual((run["status"], self.text(client, run_id)), ("ready_for_review", BROKEN))
            self.assertEqual((run["recovery"]["kind"], run["recovery"]["actions"][0]["label"]), ("open_points", "Fix these"))
        provider.handlers["repair"] = lambda _t: reply({ENGINE: ORIGINAL})
        run = self.press(client, run_id, "retry")
        self.assertTrue(self.last(run, "build.completed")["checks_passed"])
        self.assertIsNone(run["recovery"])

    def test_the_hint_reaches_the_repair_and_after_a_press_the_part_can_be_written_again(self):
        provider, client, run_id, _ = self.broken()
        self.assertNotIn("restart", [a["action"] for a in client.get(f"/api/v1/runs/{run_id}").get_json()["recovery"]["actions"]])
        provider.asked.clear()
        run = self.press(client, run_id, "retry", note="The slope of the example is exactly 2.")
        self.assertIn("The slope of the example is exactly 2.", provider.texts("file_set:repair")[0])
        self.assertIn("restart", [a["action"] for a in run["recovery"]["actions"]])
        provider.handlers["build"] = None
        run = self.press(client, run_id, "retry", restart=True)
        self.assertTrue(self.last(run, "build.completed")["checks_passed"], self.types(run)[-6:])
        self.assertEqual(self.text(client, run_id), ORIGINAL)

    def test_kept_as_it_is_the_list_goes_away_and_a_change_still_works(self):
        provider, client, run_id, _ = self.broken()
        self.assertIsNone(self.press(client, run_id, "accept")["recovery"])
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/undo", json={}).status_code, 400)
        provider.handlers["revision"] = lambda _t: reply({ENGINE: ORIGINAL})
        self.assertTrue(self.last(self.change(client, run_id, "make the fit right"), "revision.completed")["checks_passed"])

    def test_what_was_asked_reaches_the_repair_of_a_change(self):
        provider = Watched(on_revision=lambda _t: reply({ENGINE: BROKEN}), on_repair=lambda _t: reply({ENGINE: ORIGINAL + "# robust\n"}))
        client, run_id, _ = self.built(provider)
        self.change(client, run_id, "Use a fit that ignores outliers")
        self.assertIn("Use a fit that ignores outliers", provider.texts("file_set:repair")[0])

    def test_the_next_message_is_told_what_the_last_one_left_open(self):
        provider = Watched(on_revision=lambda _t: reply({ENGINE: BROKEN}), on_repair=lambda _t: reply({ENGINE: BROKEN}))
        client, run_id, _ = self.built(provider)
        self.change(client, run_id, "Use a fit that ignores outliers")
        provider.handlers["revision"] = lambda _t: reply({ENGINE: ORIGINAL + "# robust\n"})
        run = self.change(client, run_id, "still broken")
        self.assertIn("Use a fit that ignores outliers", provider.texts("file_set:revision")[-1])
        self.assertIn("Not right yet:", provider.texts("file_set:revision")[-1])
        self.assertTrue(self.last(run, "revision.completed")["checks_passed"])

    def test_a_question_is_answered_and_changes_nothing(self):
        client, run_id, _ = self.built(Watched(on_revision=lambda _t: reply({}, message="The slope is fitted with least squares.", notes="answer only")))
        run = self.change(client, run_id, "How is the slope found?")
        self.assertIn("revision.answered", self.types(run))
        self.assertEqual((run["status"], self.text(client, run_id), run["recovery"]), ("ready_for_review", ORIGINAL, None))

    def module(self, client, run_id):
        builder = client.application.extensions["module_foundry"]["builder"]
        return builder.module_dir(builder.store.get(run_id))

    def test_a_check_that_failed_before_the_change_is_not_blamed_on_it(self):
        provider = Watched(on_revision=lambda _t: reply({"README.md": "# New words\n"}), on_repair=lambda _t: reply({"README.md": "# New words\n"}))
        client, run_id, _ = self.built(provider)
        (self.module(client, run_id) / "tests" / "test_old.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_old(self):\n        self.assertEqual(1, 2)\n")
        run = self.change(client, run_id, "Other words in the README")
        done = self.last(run, "revision.completed")
        self.assertEqual([(p["test"], p["before"]) for p in done["open"]], [("test_old", True)])
        self.assertIn("Already wrong before this work", run["messages"][-1]["content"])
        self.assertLessEqual(provider.builder_calls.count("repair"), 1)  # one repair in passing, not a hunt
        self.assertIn("New words", self.text(client, run_id, "README.md"))

    def test_a_module_without_tests_can_be_changed(self):
        client, run_id, _ = self.built(Watched(on_revision=lambda _t: reply({"README.md": "# New words\n"})))
        for file in (self.module(client, run_id) / "tests").glob("test_*.py"):
            file.unlink()
        run = self.change(client, run_id, "Other words in the README")
        done = self.last(run, "revision.completed")
        self.assertTrue(done["checks_passed"] and done["untested"])
        self.assertIn("only opening it was checked", run["messages"][-1]["content"])

    def test_a_first_answer_that_empties_a_test_does_not_pass_it(self):
        """The tests that exist are what the module promised: emptied in the first answer, they used to be reported as PASSED."""
        empty = "import unittest\nclass EngineTests(unittest.TestCase):\n    def test_fit_recovers_known_line(self):\n        pass\n"

        class Judged(Watched):
            def generate(inner, request):
                if request.metadata.get("key") == "test_judgement":
                    text = request.messages[0]["content"]
                    names = [line.split()[1] for line in text.splitlines() if line.startswith("Test ") and line.endswith("BEFORE:")]
                    data = {"message": "Ruled.", "artifact": {"verdicts": [{"test": n, "fair": False, "reason": "it checks nothing now"} for n in names], "advice": ""}}
                    return SimpleNamespace(text=json.dumps(data), structured_output=data, usage={}, provider_metadata={})
                return super().generate(request)

        client, run_id, _ = self.built(Judged(on_revision=lambda _t: reply({ENGINE: ORIGINAL + "# faster\n", SMOKE: empty})))
        before = self.text(client, run_id, SMOKE)
        self.change(client, run_id, "make it faster")
        self.assertEqual(self.text(client, run_id, SMOKE), before)
        self.assertEqual(self.text(client, run_id), ORIGINAL + "# faster\n")


    def test_a_file_python_cannot_read_never_costs_the_others(self):
        """Only that file is asked for again; when it is still wrong it is written, and the repair, which sees the line, corrects it."""
        def half(_text):
            return reply({ENGINE: "def fit_line(xs, ys):\nreturn 0\n", "README.md": "# New words\n"})

        provider = Watched(on_revision=half, on_repair=lambda _t: reply({ENGINE: ORIGINAL + "# again\n"}))
        client, run_id, _ = self.built(provider)
        run = self.change(client, run_id, "Other words, and a faster fit")
        self.assertEqual(provider.builder_calls.count("revision"), 2)
        self.assertTrue(self.last(run, "revision.completed")["checks_passed"], self.types(run)[-6:])
        self.assertEqual((self.text(client, run_id), self.text(client, run_id, "README.md")), (ORIGINAL + "# again\n", "# New words\n"))

    def test_the_builder_is_told_of_a_test_that_passes_alone(self):
        leaves = ("import unittest\nimport engine.sindy_model as m\nclass A(unittest.TestCase):\n    def test_a_first(self):\n        m.left = True\n"
                  "    def test_b_second(self):\n        self.assertFalse(hasattr(m, 'left'))\n")
        provider = Watched(on_revision=lambda _t: reply({"tests/test_order.py": leaves}), on_repair=lambda _t: reply({"tests/test_order.py": leaves.replace("m.left = True", "pass")}))
        client, run_id, _ = self.built(provider)
        run = self.change(client, run_id, "Add a test")
        self.assertIn("test_b_second: passes when run again alone", provider.texts("file_set:repair")[0])
        self.assertTrue(self.last(run, "revision.completed")["checks_passed"], self.types(run)[-6:])


class Reading(unittest.TestCase):
    def run_with(self, *events):
        run = RunRecord.create("x")
        for kind, data in events:
            run.append_event(kind, data)
        return run

    def test_a_hint_that_is_only_the_diagnosis_sent_back_is_not_the_persons_word(self):
        run = self.run_with(("plan.approved", {}), ("build.diagnosed", {"available": True, "cause": "c", "fix": "Use  g = 1.62."}),
                            ("build.continued", {"note": "Fix this: Use g = 1.62."}), ("build.continued", {"note": "Body B stands on the Moon."}))
        self.assertEqual(delivery.notes(run), ["Body B stands on the Moon."])

    def test_handed_over_work_waits_until_the_person_decides(self):
        done, point = ("build.completed", {"open": [{"test": "t", "says": "s", "before": False}]}), ("build.continued", {})
        waits = lambda *events: delivery.open_work(self.run_with(("plan.approved", {}), *events)) is not None
        self.assertTrue(waits(done))
        self.assertTrue(waits(done, point, ("build.continued", {"auto": True}), ("build.try_stopped", {"error": "x"})))
        self.assertTrue(waits(done, ("revision.requested", {"number": 1}), ("revision.answered", {"number": 1})))
        for after in (point, ("build.accepted", {}), ("build.undone", {}), ("revision.requested", {"number": 1}), ("build.completed", {})):
            self.assertFalse(waits(done, after), after)

    def test_a_failing_check_is_named_in_words_a_person_knows(self):
        known = {"task_spec": {"acceptance_criteria": [{"id": "AC1", "statement": "The Moon throw goes six times as far."}]}, "test_plan": {"cases": []}}
        result = {"output": "", "tests": [{"name": "test_ac1_range", "status": "FAIL"}, {"name": "test_slider_moves_line", "status": "FAIL"}]}
        points = delivery.open_points({"test_ac1_range", "test_slider_moves_line"}, result, known, None, {"test_slider_moves_line"})
        self.assertEqual([(p["says"], p["before"]) for p in points],
                         [("This does not hold yet: The Moon throw goes six times as far.", False), ("This check fails: slider moves line", True)])


if __name__ == "__main__":
    unittest.main()
