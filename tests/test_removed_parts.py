"""A request that takes a part out of a module takes its tests out too, and a new plan's test cases do not go by the names of older tests.

Live (projectile motion, "remove the air resistance", 2026-12-28): the plan's T-UI-01 had the name of the air resistance tab's
T-UI-01, so the old tests counted as this request's own, code refused their removal four times, and the Tester gave most of thirty no ruling."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from module_platform import artifacts, build, test_edits
from module_platform.domain import RunRecord
from module_platform.providers.base import ModelResponse
from module_platform.workspaces import Snapshot

OLD = "import unittest\nclass T(unittest.TestCase):\n    def test_t_ui_01_drag_slider(self):\n        self.assertLess(1, 2)\n"
NEW = OLD.replace("t_ui_01_drag_slider", "t_ui_02_new")
KNOWN = {"task_spec": {"acceptance_criteria": [{"id": "AC1", "statement": "The slider is gone.", "verification": "automated_test"}]},
         "test_plan": {"cases": [{"id": "T-UI-01", "criterion_ids": ["AC1"], "layer": "ui"}, {"id": "T-UI-02", "criterion_ids": ["AC1"], "layer": "ui"}]}}


class CaseNumbers(unittest.TestCase):
    def test_a_case_named_like_an_older_test_gets_the_next_free_number(self):
        plan = {"cases": [{"id": "T-UI-01", "description": "x"}, {"id": "T-UI-02", "description": "after\nT-UI-01, not T-UI-011"}, {"id": "T-ENG-01"}],
                "magnitudes": [{"plot": "p", "case_id": "T-UI-01"}], "not_runnable": ["T-UI-01 needs a browser"]}
        changed = artifacts.renumber_cases(plan, {"test_t_ui_01_drag", "test_t_ui_03", "test_t_eng_010_other"})
        self.assertEqual({"T-UI-01": "T-UI-04"}, changed)
        self.assertEqual(["T-UI-04", "T-UI-02", "T-ENG-01"], [c["id"] for c in plan["cases"]])
        self.assertEqual("after\nT-UI-04, not T-UI-011", plan["cases"][1]["description"])
        self.assertEqual(("T-UI-04", ["T-UI-04 needs a browser"]), (plan["magnitudes"][0]["case_id"], plan["not_runnable"]))

    def test_nothing_changes_without_a_clash(self):
        plan = {"cases": [{"id": "T-UI-01"}]}
        self.assertEqual({}, artifacts.renumber_cases(plan, {"test_model"}))
        self.assertEqual([{"id": "T-UI-01"}], plan["cases"])

    def test_an_id_without_a_number_gets_one(self):
        plan = {"cases": [{"id": "T-SMOKE"}]}
        self.assertEqual({"T-SMOKE": "T-SMOKE-2"}, artifacts.renumber_cases(plan, {"test_t_smoke"}))


class RemovedTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.module = Path(folder.name), Path(folder.name) / "Mod"
        (self.module / "tests").mkdir(parents=True)
        (self.module / "tests" / "test_drag.py").write_text(OLD, encoding="utf-8")
        self.run_ = RunRecord(id="r", goal="Remove the slider", created_by="t", created_at="2026-12-28", updated_at="2026-12-28", kind="feature",
                              workspace_path=str(self.root / "run"))
        self.run_.append_event("plan.approved", {})
        self.asked, self.answers = [], []

        def generate(request):
            self.asked.append(request.messages[0]["content"])
            data = {"message": "Ruled.", "artifact": self.answers.pop(0)}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        self.builder = build.ModuleBuilder.__new__(build.ModuleBuilder)
        self.builder._fair = {}
        self.builder.store = SimpleNamespace(get=lambda _id: self.run_, save=lambda _run: None)
        self.builder.w = SimpleNamespace(providers={"p": SimpleNamespace(generate=generate)}, _provider_id=lambda run: "p", decisions=lambda run: [])
        self.builder._emit = lambda run_id, kind, data: self.run_.append_event(kind, data)
        self.snapshot = self.builder._change_snapshot(self.run_)
        self.snapshot.begin()

    def result(self, *names):
        return {"passed": False, "output": "\n".join(f"FAIL: {n} (test_drag.T.{n})\nAssertionError: 2" for n in names),
                "tests": [{"name": n, "where": "test_drag.T", "status": "FAIL"} for n in names]}

    def moved(self, name, path):
        return self.builder._moved_limits("r", self.module, KNOWN, self.result(name), {"files": [], "delete": [path]}, False)

    def test_an_older_test_may_go_to_the_tester_and_this_requests_own_may_not(self):
        self.assertEqual({}, self.moved("test_t_ui_01_drag_slider", "tests/test_drag.py"))
        self.snapshot.record(self.module, ["tests/test_new.py"])  # written by this request
        (self.module / "tests" / "test_new.py").write_text(NEW, encoding="utf-8")
        self.assertEqual({"test_t_ui_02_new": build.FILE_GONE}, self.moved("test_t_ui_02_new", "tests/test_new.py"))

    def test_an_older_test_is_known_after_its_file_was_rewritten(self):
        self.snapshot.record(self.module, ["tests/test_drag.py"])
        (self.module / "tests" / "test_drag.py").write_text(NEW, encoding="utf-8")
        self.assertEqual({"test_t_ui_01_drag_slider"}, self.builder._older_tests(self.run_, self.module))

    def test_a_file_sent_back_empty_is_deleted(self):
        from module_platform.artifacts import ArtifactSchemas
        from test_workflow import PROJECT_ROOT
        self.builder.w.schemas = ArtifactSchemas.load(PROJECT_ROOT / "config" / "schemas")
        answer = {"notes": "Taken out.", "files": [{"path": "engine/drag.py", "content": "\n"}, {"path": "tabs/a_tab.py", "content": "x = 1\n"}]}
        self.assertEqual([], self.builder._validate_file_set(answer, None, {"engine/drag.py", "tabs/a_tab.py"}))
        self.assertEqual((["engine/drag.py"], ["tabs/a_tab.py"]), (answer["delete"], [f["path"] for f in answer["files"]]))

    def judged(self, count, *answers):
        names = [f"test_drag_{i}" for i in range(count)]
        (self.module / "tests" / "test_drag.py").write_text("import unittest\nclass T(unittest.TestCase):\n" + "".join(
            f"    def {n}(self):\n        self.assertLess(1, 2)\n" for n in names), encoding="utf-8")
        self.answers = list(answers)
        return names, self.builder._judge_tests("r", self.module, KNOWN, self.result(*names), {"files": [], "delete": ["tests/test_drag.py"], "notes": "gone"})

    def test_one_ruling_holds_for_every_test_it_names(self):
        names = [f"test_drag_{i}" for i in range(12)]
        _, ruling = self.judged(12, {"verdicts": [{"tests": names, "fair": True, "reason": "The user asked to take the slider out."}]})
        self.assertEqual(([], 1), (ruling["unfair"], len(self.asked)))

    def test_tests_without_a_ruling_are_asked_about_once_more(self):
        names, ruling = self.judged(3, {"verdicts": [{"tests": ["test_drag_0"], "fair": True, "reason": "a"}]},
                                    {"verdicts": [{"tests": ["test_drag_1"], "fair": True, "reason": "b"}]})
        self.assertEqual(["test_drag_2"], ruling["unfair"])
        self.assertEqual(2, len(self.asked))
        self.assertNotIn("Test test_drag_0 BEFORE", self.asked[1])
        self.assertIn("Test test_drag_1 BEFORE", self.asked[1])


if __name__ == "__main__":
    unittest.main()
