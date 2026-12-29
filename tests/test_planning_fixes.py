"""The plan keeps up with the person (audit, 2026-12-28): an answer reaches every later step with its question, a number the planner made up
is an estimate, a wrong size is worked out by code, a criterion can be corrected before approval, and a plan that can be used is never refused."""

import copy
import json
import unittest

from module_platform import artifacts as checks
from module_platform import brief, usable
from module_platform.formula import evaluate
from module_platform.providers.base import ModelResponse
from module_platform.workflow import condense
from test_skills_and_artifacts import BRIEF, CONFIG, DESIGN, PLAN, PROJECT, TASK, UI
from test_workflow import Helpers, Tweaked

QUESTION = "AC1 asks for 5%, which this data cannot reach. I recommend 12% instead, or shall I keep it?"
STEPS = ("task_spec", "research_brief", "ui_spec", "design_spec", "test_plan", "project_plan")


class Edited(Tweaked):
    """Replays the demo plan with `edits[key](data, call)` applied to every answer of that step."""

    def __init__(self, **edits):
        super().__init__()
        self.edits, self.calls, self.last = edits, {}, {}

    def generate(self, request):
        key = request.metadata.get("key")
        if key in self.edits and key in self.last:  # the replay has one answer per step: give it again
            self.requests.append(request)
            data = copy.deepcopy(self.last[key])
        else:
            data = copy.deepcopy(super().generate(request).structured_output)
            if key in STEPS and data.get("artifact"):
                self.last[key] = copy.deepcopy(data)
        if key in self.edits and data.get("artifact"):
            self.calls[key] = self.calls.get(key, 0) + 1
            self.edits[key](data, self.calls[key])
        return ModelResponse(text=json.dumps(data), structured_output=data, usage={"output_tokens": 1})

    def prompt(self, key):
        return next(r for r in reversed(self.requests) if r.metadata.get("key") == key).messages[0]["content"]


def asks(changed=None):
    """A Researcher that asks about AC1 first, and returns `changed` with the brief once it has the answer."""
    def edit(data, call):
        if call == 1:
            data.update(message="One limit needs you.", question=QUESTION, artifact=None)
        elif changed is not None:
            data["changed_criteria"] = changed
    return edit


class PlanCase(Helpers):
    def plan(self, provider, answers=("Use built-in systems",), goal="Discover equations from pendulum data"):
        client = self.make_client({"replay": provider})
        run_id = self.start(client, goal)
        run = self.wait_settled(client, run_id)
        for answer in answers:
            self.assertEqual(run["status"], "awaiting_user", run["events"][-1])
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": answer})
            run = self.wait_settled(client, run_id)
        return client, run_id, run

    def events(self, run, kind):
        return [e["data"] for e in run["events"] if e["type"] == kind]

    def criterion(self, client, run_id, cid="AC1"):
        task = client.get(f"/api/v1/runs/{run_id}/artifacts").get_json()["task_spec"]
        return next(c for c in task["acceptance_criteria"] if c["id"] == cid)


class AnswersReachThePlan(PlanCase):
    ANSWERS = ("Use built-in systems", "Use your recommended answer.")

    def test_every_later_step_sees_the_question_with_its_answer(self):
        provider = Edited(research_brief=asks())
        _, _, run = self.plan(provider, self.ANSWERS)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-1])
        for key in STEPS[1:]:
            text = provider.prompt(key)
            self.assertIn(f"You were asked: One limit needs you.\n\n{QUESTION} The person answered: Use your recommended answer.", text, key)
            self.assertIn("built-in simulated systems with known equations, or upload", text, key)
            self.assertNotIn("- Use your recommended answer.", text, key)  # never alone

    def test_what_the_answer_changes_is_the_criterion_from_then_on(self):
        new = "Fitting a noise-free built-in system recovers its known coefficients within 12%"
        provider = Edited(research_brief=asks([{"criterion_id": "AC1", "statement": new, "why": "the data cannot reach 5%"}, {"criterion_id": "AC99", "statement": "x"}, 3]))
        client, run_id, run = self.plan(provider, self.ANSWERS)
        change, = self.events(run, "criterion.changed")
        self.assertEqual((change["criterion_id"], change["statement"], change["why"], change["by"]), ("AC1", new, "the data cannot reach 5%", "local-user"))
        self.assertIn("within 5%", change["before"])
        for key in STEPS[2:]:
            self.assertIn(new, provider.prompt(key), key)
        accepted = next(e["artifact"] for e in self.events(run, "artifact.accepted") if e["name"] == "task_spec")
        self.assertIn("within 5%", accepted["acceptance_criteria"][0]["statement"])  # history stays
        self.assertEqual(checks.binding_numbers(self.criterion(client, run_id)), {12, 0.12})

    def test_an_estimate_the_question_only_repeats_stays_an_estimate(self):
        def ask(data, call):
            if call == 1:
                data.update(question="AC1 asks for 5% on 200 points, which is impossible. I recommend 12%. Is that right?", artifact=None)
            else:
                data["changed_criteria"] = [{"criterion_id": "AC1", "statement": "Recovered within 12% on noise below 5%", "why": "agreed"}]

        client, run_id, _ = self.plan(Edited(research_brief=ask), ("Use built-in systems", "yes"))
        self.assertEqual(checks.binding_numbers(self.criterion(client, run_id)), {12, 0.12})

    def test_a_number_the_person_gave_is_not_moved_by_an_answer_about_something_else(self):
        def ask(data, call):
            if call == 1:
                data.update(question="Should learners set the noise level? I recommend yes.", artifact=None)
            else:
                data["changed_criteria"] = [{"criterion_id": "AC1", "statement": "Coefficients are recovered within 40%", "why": "easier"}]

        client, run_id, run = self.plan(Edited(research_brief=ask), ("Use built-in systems", "yes"), goal="Recover the coefficients within 5%")
        self.assertEqual(self.events(run, "criterion.changed"), [])
        self.assertEqual(checks.binding_numbers(self.criterion(client, run_id)), {5, 0.05})

    def test_amend_criterion_and_decisions_are_there_for_the_build(self):
        client, run_id, _ = self.plan(Edited())
        workflow = client.application.extensions["module_foundry"]["workflow"]
        store = workflow.orchestrator.store
        self.assertEqual(len(workflow.decisions(store.get(run_id))), 1)
        workflow.amend_criterion(run_id, "AC1", "Known coefficients are recovered within 8%", "the step size allows no better", "tester")
        criterion = workflow.artifacts(store.get(run_id))["task_spec"]["acceptance_criteria"][0]
        self.assertEqual((criterion["source"], checks.binding_numbers(criterion)), ("planner", set()))  # an estimate that was corrected
        workflow.amend_criterion(run_id, "AC1", "Known coefficients are recovered within 9%", "accepted", "local-user")
        run = store.get(run_id)
        self.assertEqual(checks.binding_numbers(workflow.artifacts(run)["task_spec"]["acceptance_criteria"][0]), {9, 0.09})
        self.assertEqual({k: run.events[-1].data[k] for k in run.events[-1].data},
                         {"criterion_id": "AC1", "before": "Known coefficients are recovered within 8%", "statement": "Known coefficients are recovered within 9%",
                          "why": "accepted", "by": "local-user"})
        self.assertIn("within 9%", workflow.decisions(run)[-1])
        for wrong in (("AC99", "x"), ("AC1", "  ")):
            with self.assertRaises(ValueError):
                workflow.amend_criterion(run_id, *wrong, "why", "local-user")


class WhoseNumbers(PlanCase):
    def sources(self, said, *criteria):
        task = {"acceptance_criteria": [{"id": f"AC{i}", **c} for i, c in enumerate(criteria, 1)]}
        brief.mark_sources(task, said)
        return [(c["source"], checks.binding_numbers(c)) for c in task["acceptance_criteria"]]

    def test_digits_in_a_name_are_no_numbers(self):
        self.assertEqual(checks.statement_numbers("The relative L2 error of PC1 (AC3, R2, R^2, x0, 3D) is below 0.08 in 5cm steps"), {0.08, 5})
        self.assertEqual(checks.statement_numbers("within 15%, 5 percent or 1e-6."), {15, 0.15, 5, 0.05, 1e-6})
        old = {"id": "AC1", "statement": "L2 error below 0.08 for 200 points"}
        self.assertEqual(checks.binding_numbers(old), {0.08, 200})  # a plan from before `source`

    def test_only_numbers_found_in_the_persons_words_bind(self):
        said = "The compare tab looks weird when I pick mars.\nKeep the error below 0.08 please"
        self.assertEqual(self.sources(
            said,
            {"statement": "The peak matches the closed form within 1e-6"},
            {"statement": "The peak matches within 1e-6", "quote": "within 1e-6", "source": "user"},     # made up
            {"statement": "The error is below 0.06", "quote": "Keep the error below 0.06 please"},        # nearly their words, another number
            {"statement": "The relative L2 error stays below 0.08 on 200 points", "quote": "error below 0.08"},
            {"statement": "The error stays below 0.08"},                                                  # theirs, though not quoted
            {"statement": "The compare tab shows Mars", "quote": "The compare tab looks weird when I pick mars"}),
            [("planner", set()), ("planner", set()), ("planner", set()), ("user", {0.08}), ("user", {0.08}), ("user", set())])

    def test_other_ways_to_write_a_number_and_chance_matches(self):
        self.assertEqual(self.sources("Je veux une erreur sous 0,08", {"statement": "The error is below 0.08"}), [("user", {0.08})])
        self.assertEqual(self.sources("I want 3 tabs", {"statement": "Results agree to 3 digits"}, {"statement": "The app has 3 tabs"}),
                         [("planner", set()), ("user", {3})])

    def test_the_plan_says_which_numbers_are_estimates_and_a_bad_quote_never_costs_it(self):
        def quotes(data, call):
            for criterion, quote in zip(data["artifact"]["acceptance_criteria"], ("within 5%", 7, ["a"], None, "Discover equations from pendulum data")):
                criterion.update(quote=quote, source="the user, surely")

        client, run_id, run = self.plan(Edited(task_spec=quotes))
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(self.events(run, "artifact.rejected"), [])
        text = run["messages"][-1]["content"]
        self.assertRegex(text, r"- AC1: .*\[our estimate, not a number you gave\]")
        self.assertRegex(text, r"- AC2: .*\[our suggestion\]")
        self.assertRegex(text, r"- AC5: .*\[you asked for this\]")
        self.assertIn("An estimate was made before anything ran.", text)
        self.assertEqual(self.criterion(client, run_id)["source"], "planner")

    def test_a_change_to_the_display_needs_no_science(self):
        task = {**copy.deepcopy(TASK), "acceptance_criteria": [{"id": "AC1", "statement": "The compare plot keeps both paths in view", "verification": "ui_contract_test"}]}
        plan = {**copy.deepcopy(PLAN), "oracle_checks": []}
        for case in plan["cases"]:
            case["criterion_ids"] = ["AC1"]
        self.assertEqual(checks.ArtifactSchemas.load(CONFIG / "schemas").validate("task_spec", task) + checks.check_test_plan(task, BRIEF, plan), [])


    def test_a_small_change_is_not_sent_back_for_empty_form_fields(self):
        """Seven of twenty rejected answers in the live runs of 2026-12-28 were these: a change that adds no setting and no tab, or a
        list of names left out."""
        schemas = checks.ArtifactSchemas.load(CONFIG / "schemas")
        research = {**{k: v for k, v in BRIEF.items() if k != "covers"}, "hyperparameters": []}
        self.assertEqual(schemas.validate("research_brief", research) + checks.check_research(TASK, research), [])
        self.assertEqual(schemas.validate("design_spec", {**DESIGN, "tabs": [], "engine_api": []}), [])


class Sizes(PlanCase):
    def test_only_plain_arithmetic_is_worked_out(self):
        self.assertAlmostEqual(evaluate("20**2*sin(2*radians(45))/24.8"), 16.129, 3)
        self.assertEqual((evaluate("-2^3 + sqrt(4)"), evaluate("log(exp(2))")), (-6, 2))
        for wrong in ("", None, 3, "v**2/g", "__import__('os')", "(1).real", "9**9**9**9", "1/0", "sqrt(-1)", "(-8)**0.5", "sin()", "sin(1, 2)", "sin(x=1)",
                      "True", "'a'", "[1]", "1 if 1 else 2", "16.1 m", "(" * 200, "1e999", "pi(2)", "sin"):
            self.assertIsNone(evaluate(wrong), wrong)

    def fill(self, **entry):
        plan = {"magnitudes": [{"plot": "p", "case_id": "T1", **entry}]}
        changes = checks.tidy_names("test_plan", plan)
        return plan["magnitudes"][0], changes

    def test_code_fills_and_corrects_the_size(self):
        jupiter = "20**2*sin(2*radians(45))/24.8"
        entry, changes = self.fill(expression=jupiter, expected=40.7)  # Earth's value, live run 2edb10c0
        self.assertAlmostEqual(entry["expected"], 16.129, 3)
        self.assertIn("40.7 -> 16.129", changes[0])
        for given in ({}, {"expected": 16.1}, {"expected": "16.13"}):
            entry, changes = self.fill(expression=jupiter, **given)
            self.assertAlmostEqual(entry["expected"], 16.129, 3)
            self.assertEqual(changes, [])
        self.assertEqual(self.fill(expression=jupiter, expected="about 16.1 m")[0]["expected"], "about 16.1 m")
        self.assertEqual(self.fill(expression="sin(pi)", expected=0)[0]["expected"], 0)

    def test_a_formula_that_is_none_is_dropped_and_costs_nothing(self):
        entry, changes = self.fill(expression="v**2/g", expected=3)
        self.assertEqual((entry["expected"], "expression" in entry, len(changes)), (3, False, 1))

        def wrong(data, call):
            for size, expression in zip(data["artifact"]["magnitudes"], ("40/2.5", ["x"], "import os")):
                size["expression"] = expression

        client, run_id, run = self.plan(Edited(test_plan=wrong))
        self.assertEqual((run["status"], self.events(run, "artifact.rejected")), ("ready_for_review", []))
        self.assertEqual(client.get(f"/api/v1/runs/{run_id}/artifacts").get_json()["test_plan"]["magnitudes"][0]["expected"], 16)


class CorrectThePlan(PlanCase):
    def test_a_criterion_is_reworded_before_approval_and_not_after(self):
        client, run_id, run = self.plan(Edited())
        url = f"/api/v1/runs/{run_id}/criteria"
        before = len(run["events"])
        response = client.post(url, json={"criterion_id": "AC1", "statement": "Coefficients are recovered\nwithin 10%"})
        self.assertEqual((response.status_code, response.get_json()["status"]), (200, "ready_for_review"))
        self.assertIn("AC1 now reads: Coefficients are recovered within 10%", response.get_json()["messages"][-1]["content"])
        self.assertEqual(checks.binding_numbers(self.criterion(client, run_id)), {10, 0.1})
        self.assertEqual(client.post(url, json={"criterion_id": "AC1", "statement": "Coefficients are recovered within 10%"}).status_code, 200)
        run = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertEqual(len(run["events"]), before + 2)  # the change and its message, once
        for wrong in ({"criterion_id": "AC9", "statement": "x"}, {"criterion_id": "AC1", "statement": ""}, {}):
            self.assertEqual(client.post(url, json=wrong).status_code, 400)
        client.post(f"/api/v1/runs/{run_id}/approve")
        built = self.wait_settled(client, run_id)
        self.assertIn("build.completed", [e["type"] for e in built["events"]])
        self.assertEqual(client.post(url, json={"criterion_id": "AC1", "statement": "Something else"}).status_code, 400)

    def test_not_before_there_is_a_plan(self):
        client = self.make_client({"replay": Edited()})
        run_id = self.start(client)
        self.wait_settled(client, run_id)
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/criteria", json={"criterion_id": "AC1", "statement": "x"}).status_code, 400)


class UsablePlans(PlanCase):
    """After every retry, what can be used is used; only what the build cannot do without stops the step."""

    def test_advice_never_stops_the_plan_and_is_told(self):
        def no_edge(data, call):
            for case in data["artifact"]["cases"]:
                case["edge_case"] = False
                case["criterion_ids"] = [c for c in case["criterion_ids"] if c != "AC5"] or ["AC1"]
            data["artifact"]["oracle_checks"] = []

        provider = Edited(test_plan=no_edge)
        client, run_id, run = self.plan(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-1])
        self.assertEqual(provider.calls["test_plan"], 6)  # every retry is used first
        noted, = self.events(run, "artifact.accepted_with_notes")
        self.assertEqual((noted["agent_id"], noted["name"], len(noted["notes"])), ("tester", "test_plan", 3))
        text = run["messages"][-1]["content"]
        self.assertIn("Open remarks (the module can be built with these)\n- No test is planned for AC5: try it yourself", text)
        self.assertEqual(sum(e.get("usage", {}).get("output_tokens", 0) for kind in ("agent.billed", "agent.completed")
                             for e in self.events(run, kind) if e["agent_id"] == "tester"), 6)  # each call counted once
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.assertIn("build.completed", [e["type"] for e in self.wait_settled(client, run_id)["events"]])

    def test_every_step_with_a_fault_that_stays_still_ends_in_a_plan_that_builds(self):
        def spoil(change):
            return lambda data, call: change(data["artifact"])

        faults = {
            "task_spec": lambda a: (a.pop("budget"), a.update(tags=["magic", "time_series"], learner_audience=None)),
            "research_brief": lambda a: (a.pop("oracle"), a.update(covers=[])),
            "ui_spec": lambda a: a["sections"][0].update(outline=["only one"], purpose=""),
            "design_spec": lambda a: (a["criteria_map"].pop(), a["files"].append({"path": "../x.py", "role": "engine", "responsibility": "outside"})),
            "test_plan": lambda a: a["cases"][0].update(layer="somewhere", criterion_ids="AC1"),
            "project_plan": lambda a: (a.clear(), a.update(summary=3)),
        }
        provider = Edited(**{key: spoil(change) for key, change in faults.items()})
        client, run_id, run = self.plan(provider)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-1])
        text = run["messages"][-1]["content"]
        for expected in ("The research brief names no independent check for AC1.",
                         "left out: ../x.py", "Algorithm: " + BRIEF["method"]["name"], "- AC5: "):
            self.assertIn(expected, text)
        self.assertRegex(text, r"The task spec leaves these open: .*budget")
        client.post(f"/api/v1/runs/{run_id}/approve")
        built = self.wait_settled(client, run_id)
        self.assertIn("build.completed", [e["type"] for e in built["events"]], built["events"][-1])

    def test_what_the_build_cannot_do_without_still_stops_with_a_way_on(self):
        provider = Edited(design_spec=lambda data, call: data["artifact"].update(files=[]) if call <= 6 else None)
        client, run_id, run = self.plan(provider)
        self.assertEqual(run["status"], "failed")
        shown = client.get(f"/api/v1/runs/{run_id}").get_json()
        self.assertTrue(shown["can_retry"])
        self.assertEqual(shown["recovery"]["actions"][0]["label"], "Keep going")
        client.post(f"/api/v1/runs/{run_id}/retry", json={})
        self.assertEqual(self.wait_settled(client, run_id)["status"], "ready_for_review")

    def settle(self, name, artifact, existing=None):
        schemas = checks.ArtifactSchemas.load(CONFIG / "schemas")
        known = dict(zip(STEPS, copy.deepcopy((TASK, BRIEF, UI, DESIGN, PLAN, PROJECT))))
        found = usable.settle(name, artifact, schemas.schema(name), known, existing, "Goal", "Demo.py")
        if found is None:
            return None
        self.assertEqual([e for e in schemas.validate(name, found[0]) if "too short" not in e and "at least" not in e], [], name)
        known[name] = found[0]
        for each in STEPS:
            condense(each, known[each])
        checks.render_plan(known["task_spec"], known["project_plan"], checks.magnitude_lines(known["ui_spec"], known["test_plan"]), found[1])
        return found

    def test_any_field_missing_or_of_the_wrong_kind_is_mended(self):
        def paths(value, path=()):
            for key in (value if isinstance(value, dict) else range(min(len(value), 2)) if isinstance(value, list) else ()):
                yield path + (key,)
                yield from paths(value[key], path + (key,))

        needed = {("task_spec", "acceptance_criteria"), ("research_brief", "method"), ("research_brief", "method", "name"), ("ui_spec", "tabs"),
                  ("design_spec", "files"), ("test_plan", "cases")}
        tried = 0
        for name, good in zip(STEPS, (TASK, BRIEF, UI, DESIGN, PLAN, PROJECT)):
            for path in paths(good):
                for wrong in (None, "", "zzz", 3, [], {}, [3, "a", None, {}], {"a": 1}):
                    spoiled = copy.deepcopy(good)
                    holder = spoiled
                    for key in path[:-1]:
                        holder = holder[key]
                    holder[path[-1]] = wrong
                    tried += 1
                    if self.settle(name, spoiled) is None:
                        self.assertIn((name, *path), needed, wrong)
        self.assertGreater(tried, 2000)
        for name in STEPS[:-1]:
            self.assertIsNone(self.settle(name, "text"), name)
            self.assertIsNone(self.settle(name, {}), name)
        self.assertEqual(self.settle("project_plan", None)[0]["algorithm"]["name"], BRIEF["method"]["name"])

    def test_a_repaired_artifact_passes_the_checks_that_need_a_repair(self):
        ui = copy.deepcopy(UI)
        ui["sections"] = [{**s, "name": n} for s, n in zip(ui["sections"] * 2, ("About us", "About us", "42"))]
        ui["tabs"] = [{**copy.deepcopy(ui["tabs"][0]), "id": "Train it!"}, {**copy.deepcopy(ui["tabs"][0]), "id": "train_it"}]
        for plot in ui["tabs"][0]["plots"]:
            plot["role"] = "main"
        found, _ = self.settle("ui_spec", ui)
        self.assertEqual([e for e in checks.check_ui(TASK, BRIEF, found) if "has no control" not in e], [])
        self.assertEqual([t["id"] for t in found["tabs"]], ["train_it", "train_it_2"])
        design = {"files": [{"path": "Demo/engine/a.py"}, {"path": ".env"}, {"path": "flask_app.py"}, {"path": "tabs/x.py", "role": "entry"}]}
        found, notes = self.settle("design_spec", design)
        self.assertEqual([e for e in checks.check_design(TASK, BRIEF, found, None, UI) if not e.startswith("criteria_map")], [])
        self.assertEqual([f["path"] for f in found["files"] if f["role"] == "entry"], ["Demo.py"])
        self.assertTrue(any(".env" in note for note in notes))
        existing = {"Demo.py", "engine/a.py", "tests/test_a.py", "templates/index.html"}
        found, _ = self.settle("design_spec", {"files": [{"path": "engine/a.py", "role": "engine", "responsibility": "more"}]}, existing)
        self.assertNotIn("Demo.py", [f["path"] for f in found["files"]])


if __name__ == "__main__":
    unittest.main()
