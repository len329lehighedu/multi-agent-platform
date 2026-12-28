"""What a plot draws is not the look of the page: a visual fix may not replace it (live, Carol's Q-Q line, 2026-12-27)."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from module_platform import drawn
from module_platform.build import REVIEW_FORMAT, ModuleBuilder

BEFORE = '''
from bokeh.models import ColumnDataSource, Slider
ROWS = [-0.6, -0.1, 0.4]
def fit_tab_layout(engine, storage):
    table_src = ColumnDataSource(data={"x": list(ROWS), "y": [0.4, 0.0, -0.8]})
    degree = Slider(start=1, end=15, value=9, title="Polynomial degree")
    qq_src = ColumnDataSource(data={"x": [], "y": []})
    line = ColumnDataSource(data={"x": [], "y": []})
    def refresh():
        d = engine.diagnostics(table_src.data["x"])
        slope, start = d["qq_slope"], d["qq_intercept"]
        lo, hi = min(d["z"]), max(d["z"])
        qq_src.data = {"x": d["z"], "y": d["sorted"]}
        line.data = dict(x=[lo, hi], y=[start + slope * lo, start + slope * hi])
    return None, {"refit": refresh}
'''
OTHER_LINE = BEFORE.replace('slope, start = d["qq_slope"], d["qq_intercept"]', 'slope, start = std(d["residual"]), mean(d["residual"])')


class ReadTests(unittest.TestCase):
    def test_another_formula_is_found_even_behind_a_local_name(self):
        changes = drawn.recomputed(BEFORE, OTHER_LINE)
        self.assertEqual([c["plotted"] for c in changes], ["line.y"])
        self.assertIn("qq_slope", changes[0]["before"])
        self.assertIn("std(", changes[0]["after"])

    def test_the_look_and_new_plots_are_not_a_change_of_what_is_drawn(self):
        look = BEFORE.replace('title="Polynomial degree"', 'title="Polynomial degree", width=300').replace("def refresh():", "def refresh():\n        extra.data = {'x': [1]}")
        self.assertEqual(drawn.recomputed(BEFORE, look), [])
        self.assertEqual(drawn.recomputed(BEFORE, "def broken(:"), [])

    def test_a_column_that_is_no_longer_filled_is_a_change(self):
        self.assertEqual([c["plotted"] for c in drawn.recomputed(BEFORE, BEFORE.replace(', "y": d["sorted"]', ""))], ["qq_src.y"])

    def test_controls_and_example_data_that_start_differently_are_named(self):
        after = BEFORE.replace("value=9", "value=3").replace("[-0.6, -0.1, 0.4]", "[-0.7, -0.5, -0.3, -0.1]").replace("[0.4, 0.0, -0.8]", "[0.6, 0.4, 0.2, 0.0]")
        self.assertEqual(drawn.moved_starts(BEFORE, after), ["table_src: other example data (3 rows before, 4 rows now)", "Polynomial degree: starts at 3, was 9"])
        self.assertEqual(drawn.moved_starts(BEFORE, BEFORE.replace("Polynomial degree", "Degree")), [])


class RuleTests(unittest.TestCase):
    def judge(self, answer, after=OTHER_LINE):
        """`_judge_drawn` with a scripted Tester; returns its answer, the events and the requests."""
        module, events, asked = Path(tempfile.mkdtemp()), [], []
        (module / "tabs").mkdir()
        (module / "tabs/fit_tab.py").write_text(BEFORE)

        def generate(request):
            asked.append(request)
            if isinstance(answer, Exception):
                raise answer
            data = {"message": "Ruled.", "question": None, "handoff_summary": "ruled", "artifact": answer}
            return SimpleNamespace(text=json.dumps(data), structured_output=data, usage={}, tool_calls=())

        builder = ModuleBuilder.__new__(ModuleBuilder)
        builder.w = SimpleNamespace(providers={"fake": SimpleNamespace(generate=generate)}, _provider_id=lambda run: "fake",
                                    _emit=lambda run_id, kind, data: events.append((kind, data)))
        builder.store = SimpleNamespace(get=lambda run_id: SimpleNamespace(project_id="p"))
        known = {"task_spec": {"acceptance_criteria": [{"id": "AC2", "statement": "a reference line through the first and third quartiles"}]}}
        reason = builder._judge_drawn("r", module, known, {"files": [{"path": "tabs/fit_tab.py", "content": after}]}, "- the line looks flat")
        return reason, dict(events), asked

    def test_the_tester_on_the_strong_model_sees_the_criterion_and_both_formulas(self):
        reason, events, asked = self.judge({"allowed": False, "reason": "AC2 states the quartile line."})
        self.assertEqual(reason, "AC2 states the quartile line.")
        self.assertEqual(asked[0].metadata["tier"], "strong")
        for words in ("first and third quartiles", "qq_slope", "std(", "the line looks flat"):
            self.assertIn(words, asked[0].messages[0]["content"])
        self.assertEqual(events["plots.judged"], {"plotted": ["line.y"], "allowed": False, "reason": reason})

    def test_an_allowed_change_stands_and_no_ruling_is_a_refusal(self):
        self.assertEqual(self.judge({"allowed": True, "reason": "same line"})[0], "")
        self.assertIn("could not be reviewed", self.judge(RuntimeError("overloaded"))[0])
        self.assertIn("no ruling", self.judge({})[0])

    def test_a_fix_of_the_look_alone_costs_no_call(self):
        self.assertEqual(self.judge({}, BEFORE.replace("value=9", "value=9, width=300"))[1:], ({}, []))

    def test_the_reviewer_of_the_look_is_told_the_mathematics_is_settled(self):
        self.assertIn("never ask for another formula", REVIEW_FORMAT)
        self.assertIn("1e-16", REVIEW_FORMAT)


class GoneControls(unittest.TestCase):
    """Live (projectile motion, 2026-12-28): a feature about planets lost the button "Set second angle to 90° minus first"."""

    def module(self, code):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        (Path(folder.name) / "tabs").mkdir()
        (Path(folder.name) / "tests").mkdir()
        (Path(folder.name) / "tabs" / "compare_tab.py").write_text(code, encoding="utf-8")
        (Path(folder.name) / "tests" / "test_a.py").write_text('Button(label="Only in a test")\nHELD = "Set second angle to 90° minus first"\n', encoding="utf-8")
        return Path(folder.name)

    HAD = ('LABEL = "Set second angle to 90° minus first"\na = Slider(start=0, end=9, title="First angle (°)")\n'
           'b = Button(label=LABEL)\nc = Select(title="")\nd = TextInput(title=make())\nfig = figure(title="Paths")\n')

    def test_a_dropped_control_is_named_and_a_longer_name_is_not_one(self):
        before = drawn.controls(self.module(self.HAD))
        self.assertEqual(before, {"First angle (°)": ("Slider", "tabs/compare_tab.py"), "Set second angle to 90° minus first": ("Button", "tabs/compare_tab.py")})
        self.assertEqual(drawn.gone(before, self.module(self.HAD.replace("First angle (°)", "First angle, throw A (°)"))), [])
        self.assertEqual(drawn.gone(before, self.module('a = make_slider("First angle (°)")\nb = Button(label="Same angle")\n')),
                         ['Button "Set second angle to 90° minus first" (tabs/compare_tab.py)'])
        self.assertEqual(drawn.gone(before, self.module(self.HAD.replace("First angle", "Angle A"))), ['Slider "First angle (°)" (tabs/compare_tab.py)'])
        self.assertEqual(drawn.gone({}, self.module("")), [])
        self.assertEqual(drawn.controls(self.module("def broken(:")), {})


if __name__ == "__main__":
    unittest.main()
