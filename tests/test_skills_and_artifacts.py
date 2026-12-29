import copy
import json
import tempfile
import unittest
from pathlib import Path

from module_platform import artifacts as checks
from module_platform.agents import AgentCatalog
from module_platform.artifacts import ArtifactSchemas
from module_platform.skills import SkillLibrary, estimate_tokens, report

CONFIG = Path(__file__).resolve().parents[1] / "config"
DEMO = json.loads((CONFIG / "replay" / "demo.json").read_text())
TASK = DEMO["project_manager"][1]["artifact"]
BRIEF = DEMO["researcher"][0]["artifact"]
DESIGN = DEMO["builder"][0]["artifact"]
UI = DEMO["designer"][0]["artifact"]
PLAN = DEMO["tester"][0]["artifact"]
PROJECT = DEMO["project_manager"][2]["artifact"]
MAX_PROMPT_TOKENS = 2900  # raised for the four things every plot holds and one whole example tab (2026-12-28)


class SkillTests(unittest.TestCase):
    def setUp(self):
        self.catalog = AgentCatalog.load(CONFIG / "agents")
        self.library = SkillLibrary(CONFIG / "skills")

    def test_manifest_matches_skill_library(self):
        self.library.validate(self.catalog)
        self.assertEqual(self.catalog.ids(), ("project_manager", "researcher", "designer", "builder", "tester"))
        used = {s for a in self.catalog.ids() for s in self.catalog.get(a).skills}
        self.assertEqual(used, set(self.library.ids()), "every skill belongs to exactly one agent")

    def test_agent_prompts_stay_within_budget(self):
        for agent_id in self.catalog.ids():
            agent = self.catalog.get(agent_id)
            worst = self.library.compose(agent, tags=tuple(r.when_tag for r in agent.references))
            self.assertLessEqual(worst.tokens_est, MAX_PROMPT_TOKENS, agent_id)

    def test_every_agent_is_told_that_the_module_is_in_english(self):
        for agent_id in self.catalog.ids():
            self.assertIn("is in English", self.library.compose(self.catalog.get(agent_id)).text, agent_id)

    def test_references_load_by_tag_only(self):
        researcher = self.catalog.get("researcher")
        without = self.library.compose(researcher, tags=("tabular",))
        with_tag = self.library.compose(researcher, tags=("equation_discovery",))
        self.assertEqual(without.references, ())
        self.assertEqual(len(with_tag.references), 1)
        self.assertGreater(with_tag.tokens_est, without.tokens_est)
        builder = self.library.compose(self.catalog.get("builder"))
        self.assertEqual(len(builder.references), 1)  # "*" is always loaded

    def test_subset_excludes_other_skills_and_references(self):
        pm = self.library.compose(self.catalog.get("project_manager"), only=("plan-synthesis",))
        self.assertEqual(pm.skills, ("plan-synthesis",))
        self.assertNotIn("Intake and scoping", pm.text)

    def test_skill_text_comes_after_role_prompt_for_cache_stability(self):
        text = self.library.compose(self.catalog.get("tester")).text
        self.assertTrue(text.startswith("# Tester"))
        self.assertLess(text.index("# Skills"), text.index("Test design"))

    def test_unknown_skill_and_bad_frontmatter_fail_fast(self):
        with self.assertRaises(ValueError):
            self.library.get("nope")
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "bad").mkdir()
            (Path(tmp) / "bad" / "SKILL.md").write_text("no frontmatter")
            with self.assertRaisesRegex(ValueError, "frontmatter"):
                SkillLibrary(Path(tmp))

    def test_report_lists_every_agent(self):
        text = report(CONFIG)
        for agent_id in self.catalog.ids():
            self.assertIn(agent_id, text)
        self.assertGreater(estimate_tokens("one two three four"), 4)


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.schemas = ArtifactSchemas.load(CONFIG / "schemas")

    def test_fixture_artifacts_are_valid_and_consistent(self):
        for name, art in (("task_spec", TASK), ("research_brief", BRIEF), ("ui_spec", UI), ("design_spec", DESIGN), ("test_plan", PLAN), ("project_plan", PROJECT)):
            self.assertEqual(self.schemas.validate(name, art), [], name)
        self.assertEqual(checks.check_research(TASK, BRIEF), [])
        self.assertEqual(checks.check_ui(TASK, BRIEF, UI), [])
        self.assertEqual(checks.check_design(TASK, BRIEF, DESIGN, None, UI), [])
        self.assertEqual(checks.check_test_plan(TASK, BRIEF, PLAN), [])
        self.assertEqual(checks.check_plan(TASK, BRIEF, PROJECT), [])

    def test_schema_reports_missing_wrong_type_and_enum(self):
        bad = copy.deepcopy(TASK)
        del bad["title"]
        bad["tags"] = ["magic"]
        bad["budget"]["max_repair_cycles"] = "two"
        errors = self.schemas.validate("task_spec", bad)
        self.assertTrue(any("title: missing" in e for e in errors))
        self.assertTrue(any("tags[0]" in e for e in errors))
        self.assertTrue(any("max_repair_cycles" in e for e in errors))
        self.assertEqual(self.schemas.validate("task_spec", "text"), ["task_spec: expected object"])

    def test_bool_is_not_a_number(self):
        bad = copy.deepcopy(BRIEF)
        bad["compute_budget"]["train_seconds_max"] = True
        self.assertTrue(self.schemas.validate("research_brief", bad))

    def test_defaults_may_be_numbers_or_strings_but_not_objects(self):
        ui = copy.deepcopy(UI)
        ui["tabs"][0]["controls"][1]["default"] = 2
        self.assertEqual(self.schemas.validate("ui_spec", ui), [])
        ui["tabs"][0]["controls"][1]["default"] = {"a": 1}
        self.assertTrue(self.schemas.validate("ui_spec", ui))

    def test_ui_checks(self):
        ui = copy.deepcopy(UI)
        ui["tabs"][0]["controls"] = [c for c in ui["tabs"][0]["controls"] if c.get("hyperparameter") != "threshold"]
        ui["tabs"][0]["plots"] = ui["tabs"][0]["plots"] * 5
        ui["sections"] = [s for s in ui["sections"] if s["name"] != "questions"] + [{"name": "Bad Name", "label": "x", "purpose": "purpose", "outline": ["a", "b"]}]
        errors = " | ".join(checks.check_ui(TASK, BRIEF, ui))
        self.assertIn("'threshold'", errors)
        self.assertIn("maximum is 9", errors)
        self.assertIn("ends with 'questions'", errors)
        self.assertIn("'Bad Name' must be a lowercase file name", errors)

    def test_what_the_user_asked_for_is_not_sent_back(self):
        """Side-by-side plots, no quiz, a drawing without axes, a small table to download and a one-file change are all fine (seven of fifteen
        plans were sent back for the first alone, 2026-12-28)."""
        ui = copy.deepcopy(UI)
        ui["sections"], ui["left_out"] = [s for s in ui["sections"] if s["name"] != "questions"] or ui["sections"][:1], ["questions section: the user asked for no quiz."]
        if len(ui["sections"]) < 2:
            ui["sections"].append({**ui["sections"][0], "name": "method"})
        plot = ui["tabs"][0]["plots"][0]
        ui["tabs"][0]["plots"] = [{**plot, "id": "a", "role": "main", "x": "", "y": ""}, {**plot, "id": "b", "role": "main"}]
        self.assertEqual(self.schemas.validate("ui_spec", ui), [])
        self.assertEqual([e for e in checks.check_ui(TASK, BRIEF, ui) if "hyperparameter" not in e], [])
        for plot in ui["tabs"][0]["plots"]:
            plot["role"] = "diagnostic"
        checks.tidy_names("ui_spec", ui)
        self.assertEqual([p["role"] for p in ui["tabs"][0]["plots"]], ["main", "diagnostic"])
        design = copy.deepcopy(DESIGN)
        design["files"].append({"path": "data/houses.csv", "role": "data", "responsibility": "a table to download"})
        self.assertNotIn("houses", " ".join(checks.check_design(TASK, BRIEF, design, None, UI)))
        design["files"] = design["files"][:1]
        self.assertEqual(self.schemas.validate("design_spec", design), [])
        brief = copy.deepcopy(BRIEF)
        brief["output_type"], brief["method"]["rejected"] = "simulation", []
        brief["data_contract"].pop("split")
        self.assertEqual(self.schemas.validate("research_brief", brief), [])

    def test_grouped_numbers_are_read_whole(self):
        self.assertEqual(checks.statement_numbers("Uses 10,000 steps"), {10000.0})
        self.assertLessEqual({1250000.0, 5.0, 0.05}, checks.said_numbers("invest 1,250,000 at 5%"))
        self.assertEqual(checks.statement_numbers("x in (1,100)"), {1.0, 100.0})
        self.assertIn(0.08, checks.said_numbers("under 0,08"))

    def test_a_price_is_not_a_formula(self):
        page = lambda text: {"files": [{"path": "templates/fragment/storyline.html", "content": text}]}
        prices = page("<p>From $1,000 to $1,629 at $x$ and $5$.</p><script>a = '$1 $2'</script>")
        self.assertEqual(checks.tidy_pages(prices), ["templates/fragment/storyline.html"])
        self.assertEqual(prices["files"][0]["content"], f"<p>From {checks.MONEY}1,000 to {checks.MONEY}1,629 at $x$ and $5$.</p><script>a = '$1 $2'</script>")
        for fine in ("<p>$E = mc^2$ and $$x < 3$$</p>", r"<p>\(x\)</p>"):
            self.assertEqual(checks.tidy_pages(page(fine)), [])
        powers = page(r"<p title='n^2'>n^2, (a+b)^2 and 10^6 but \(n^2\) and $x^2$ and <code>x^2</code></p>")
        checks.tidy_pages(powers)
        self.assertEqual(powers["files"][0]["content"], r"<p title='n^2'>n<sup>2</sup>, (a+b)<sup>2</sup> and 10<sup>6</sup> but \(n^2\) and $x^2$ and <code>x^2</code></p>")

    def test_a_board_keeps_its_shape(self):
        tab = {"files": [{"path": "tabs/a_tab.py", "content": "p = figure(width=600, height=600, match_aspect=True)\n"}]}
        self.assertEqual(checks.stretch_layout(tab), [])

    def test_design_checks_against_the_ui_spec(self):
        design = copy.deepcopy(DESIGN)
        design["files"] = [f for f in design["files"] if f["path"] not in ("tabs/predict_tab.py", "templates/fragment/questions.html")
                           and not f["path"].startswith("tests/")]
        errors = " | ".join(checks.check_design(TASK, BRIEF, design, None, UI))
        self.assertIn("tabs/predict_tab.py", errors)
        self.assertIn("section 'questions' has no file", errors)
        self.assertIn("tests/ is required", errors)

    def test_new_page_must_use_the_design_kit(self):
        own = {"files": [{"path": "templates/index.html", "content": "<html><body>{{ script | safe }}</body></html>"},
                         {"path": "templates/fragment/a.html", "content": "<style>h2{}</style><h2>A</h2>"}], "notes": "n"}
        errors = checks.check_kit_usage(own)
        self.assertEqual(len(errors), 2)
        kit = {"files": [{"path": "templates/index.html", "content": '{% extends "base.html" %}\n{% set sections = [] %}'}], "notes": "n"}
        self.assertEqual(checks.check_kit_usage(kit), [])

    def test_research_must_cover_oracle_criteria(self):
        brief = copy.deepcopy(BRIEF)
        brief["covers"] = []
        self.assertTrue(checks.check_research(TASK, brief))

    def test_test_plan_needs_coverage_edge_case_and_oracle(self):
        plan = copy.deepcopy(PLAN)
        plan["cases"] = [c for c in plan["cases"] if c["id"] != "T8"]
        for case in plan["cases"]:
            case["edge_case"] = False
        plan["oracle_checks"] = []
        errors = " | ".join(checks.check_test_plan(TASK, BRIEF, plan))
        self.assertIn("AC5", errors)
        self.assertIn("edge case", errors)
        self.assertIn("oracle", errors)

    def test_a_criterion_checked_by_a_person_is_covered_by_naming_it_in_not_runnable(self):
        """Live (2026-12): plans that listed a manual criterion where the skill says to were rejected with "no test case covers AC6"."""
        task, plan = copy.deepcopy(TASK), copy.deepcopy(PLAN)
        task["acceptance_criteria"].append({"id": "AC6", "statement": "The text reads well.", "verification": "manual"})
        self.assertEqual(checks.check_test_plan(task, BRIEF, plan), ["no test case covers AC6"])
        plan["not_runnable"].append("AC60: something else")
        self.assertEqual(checks.check_test_plan(task, BRIEF, plan), ["no test case covers AC6"])
        plan["not_runnable"].append("AC6: a teacher reads the page and checks each section")
        self.assertEqual(checks.check_test_plan(task, BRIEF, plan), [])
        task["acceptance_criteria"][-1]["verification"] = "unit_test"  # what a test can check still needs one
        self.assertEqual(checks.check_test_plan(task, BRIEF, plan), ["no test case covers AC6"])

    def test_layers_the_tester_invents_are_settled_by_code(self):
        task, plan = copy.deepcopy(TASK), copy.deepcopy(PLAN)
        task["acceptance_criteria"].append({"id": "AC6", "statement": "The text reads well.", "verification": "manual"})
        plan["cases"][1]["layer"] = "unit"
        plan["cases"].append({"id": "T9", "layer": "manual", "criterion_ids": ["AC6"], "description": "A teacher reads the page", "edge_case": False})
        self.assertTrue(self.schemas.validate("test_plan", plan))
        self.assertEqual(len(checks.tidy_names("test_plan", plan)), 2)
        self.assertEqual(self.schemas.validate("test_plan", plan) + checks.check_test_plan(task, BRIEF, plan), [])
        self.assertEqual((plan["cases"][1]["layer"], len(plan["cases"])), ("engine", len(PLAN["cases"])))
        self.assertIn("T9 (AC6), checked by a person: A teacher reads the page", plan["not_runnable"][-1])

    def test_files_a_design_only_forgot_to_list_are_added_by_code(self):
        design = copy.deepcopy(DESIGN)
        design["files"] = [f for f in design["files"] if f["path"] not in ("tabs/predict_tab.py", "templates/fragment/questions.html")]
        errors = checks.check_design(TASK, BRIEF, design, None, UI)
        self.assertEqual(checks.add_missing_files(design, errors), ["tabs/predict_tab.py", "templates/fragment/questions.html"])
        self.assertEqual(self.schemas.validate("design_spec", design) + checks.check_design(TASK, BRIEF, design, None, UI), [])
        # with any other fault the design goes back to the Builder as it is
        design["files"] = [f for f in design["files"] if f["path"] != "tabs/predict_tab.py" and not f["path"].startswith("tests/")]
        before = copy.deepcopy(design)
        self.assertEqual(checks.add_missing_files(design, checks.check_design(TASK, BRIEF, design, None, UI)), [])
        self.assertEqual(design, before)

    def test_describe_is_compact_and_marks_optional_fields(self):
        text = self.schemas.describe("design_spec")
        self.assertIn("hyperparameter?: string", text)
        self.assertLess(estimate_tokens(text), 400)

    def test_render_plan_is_deterministic_and_honest(self):
        text = checks.render_plan(TASK, PROJECT)
        self.assertIn(TASK["title"], text)
        for criterion in TASK["acceptance_criteria"]:
            self.assertIn(criterion["id"], text)
        self.assertTrue(text.rstrip().endswith("Approve this plan to start the build."))
        self.assertEqual(text, checks.render_plan(TASK, PROJECT))




class EnvironmentNoteTests(unittest.TestCase):
    def test_note_lists_only_installed_science_packages(self):
        from module_platform.environment import available_packages, environment_note

        found = available_packages()
        self.assertIn("numpy", found)
        self.assertIn("flask", found)  # the module's page needs it pinned
        self.assertNotIn("anthropic", {name.lower() for name in found})
        self.assertIn(f"numpy {found['numpy']}", environment_note())


if __name__ == "__main__":
    unittest.main()
