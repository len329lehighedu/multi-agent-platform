"""Agents get past their own failures: the developer is never asked to retry what a fresh attempt can fix."""

import json
import unittest
from pathlib import Path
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


class CutOff(Tweaked):
    """The first build answer stops at the output limit inside its last file; the follow-up writes only that file."""

    def __init__(self):
        super().__init__()
        self.file_set_requests = []
        self.whole = json.loads(FIXTURE.read_text())["builder"][1]
        self.last = self.whole["artifact"]["files"][-1]["path"]

    def generate(self, request):
        if request.agent_id == "builder" and request.metadata.get("key") == "file_set:build":
            self.file_set_requests.append(request)
            self.requests.append(request)
            if len(self.file_set_requests) == 1:
                text = json.dumps(self.whole)
                raise ProviderError("Claude hit the output limit before finishing", partial=text[:text.index(f'"{self.last}"') + 20])
            rest = {**self.whole, "artifact": {"files": [self.whole["artifact"]["files"][-1]], "notes": "the rest"}}
            return ModelResponse(text=json.dumps(rest), structured_output=rest, usage={})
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

    def test_coloured_test_output_is_still_read(self):
        from module_platform import reports
        from module_platform.build import ModuleBuilder
        output = ("\x1b[31mF\x1b[0m\n" + "=" * 70 + "\n\x1b[31mFAIL\x1b[0m\x1b[1;31m: test_ac1_default_r0_within_15pct "
                  "(test_criteria.TestCriteria.test_ac1_default_r0_within_15pct)\x1b[0m\nAssertionError: 0.151 not less than or equal to 0.15\n")
        self.assertEqual(reports.failing_tests(output), (["test_ac1_default_r0_within_15pct"], []))
        spec = {"acceptance_criteria": [{"id": "AC1", "statement": "R0 within 15%", "verification": "scientific_oracle"}]}
        self.assertEqual(ModuleBuilder.criterion_failures(output, spec), ["AC1"])

    def test_checks_run_without_colour(self):
        import os
        import tempfile
        from pathlib import Path
        from module_platform.build import ModuleBuilder
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"FORCE_COLOR": "1"}):
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text("import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n")
            result = ModuleBuilder._run_checks(Path(folder))
        self.assertFalse(result["passed"])
        self.assertNotIn("\x1b[", result["output"])
        self.assertIn("FAIL: test_x", result["output"])

    def test_complete_files_are_salvaged_from_a_cut_off_answer(self):
        from module_platform.build import salvage_files
        whole = json.dumps({"message": "m", "artifact": {"files": [{"path": "a.py", "content": "import re\nR = re.compile('\\\\d')\n"},
                                                                    {"path": "b.py", "content": "x = 1\n"}], "notes": "n"}})
        cut = whole[:whole.index('"b.py"') + 12]
        self.assertEqual([f["path"] for f in salvage_files(cut)], ["a.py"])
        self.assertEqual([f["path"] for f in salvage_files(whole)], ["a.py", "b.py"])
        self.assertEqual(salvage_files("no json here"), [])

    def test_model_json_with_raw_newlines_and_regex_escapes_is_read(self):
        from module_platform.providers.base import loads_lenient
        # `\d` is no JSON escape (a model writing a regex into a file), and a raw newline sits inside the string
        self.assertEqual(loads_lenient(r'{"content": "p = re.compile(\"\d+\")' + "\n" + r'ok"}'), {"content": 'p = re.compile("\\d+")\nok'})
        # a valid escaped backslash stays one backslash
        self.assertEqual(loads_lenient(r'Sure: {"a": "x\\d", "b": "\d"} done'), {"a": "x\\d", "b": "\\d"})

    def test_names_a_repair_would_only_rename_are_fixed_by_code(self):
        from module_platform import artifacts as checks
        brief = {"hyperparameters": [{"name": "bounds_I0 / F_in", "effect": "e"}, {"name": "n_restarts", "effect": "e"}]}
        self.assertEqual(checks.tidy_names("research_brief", brief), ["hyperparameter 'bounds_I0 / F_in' -> 'bounds_i0_f_in'"])
        ui = {"sections": [{"name": "storyline"}, {"name": "setup-guide"}, {"name": "questions"}]}
        checks.tidy_names("ui_spec", ui)
        self.assertEqual([s["name"] for s in ui["sections"]], ["storyline", "setup_guide", "questions"])
        design = {"files": [{"path": "data/", "role": "data"}, {"path": "engine/model.py", "role": "engine"}]}
        checks.tidy_names("design_spec", design)
        self.assertEqual([f["path"] for f in design["files"]], ["engine/model.py"])

    def test_what_a_schema_settles_by_itself_costs_no_second_answer(self):
        """Live, 2026-12-28: the plans of four students of four were written again for a tag outside the list, one also for the repair budget."""
        from module_platform import artifacts as checks
        schemas = checks.ArtifactSchemas.load(Path(__file__).parents[1] / "config" / "schemas")
        spec = {"tags": ["random_forest", "Regression", "time series", "regression"], "constraints": {}, "title": "Forest"}
        self.assertIn("task_spec.tags: kept regression, time_series", " ".join(schemas.settle("task_spec", spec)))
        self.assertEqual((spec["tags"], spec["budget"]), (["regression", "time_series"], {"max_repair_cycles": 2}))
        errors = " ".join(schemas.validate("task_spec", spec))
        self.assertNotIn("tags", errors)
        self.assertNotIn("budget", errors)
        self.assertIn("task_spec.learning_objectives: missing", errors)  # what only the agent can say is still asked for
        spec = {"tags": ["random_forest"]}
        schemas.settle("task_spec", spec)
        self.assertEqual(spec["tags"], ["other"])
        for odd in (None, [], "x", {"tags": "regression"}, {"tags": [["a"], None]}):
            schemas.settle("task_spec", odd)

    def test_moving_a_failing_criterion_tests_seed_or_threshold_is_caught(self):
        from module_platform import artifacts as checks
        stated = checks.statement_numbers("With 100 observed days and the default seed, the fitted R0 is within 15% of the true R0.")
        self.assertTrue({100.0, 15.0, 0.15} <= stated)
        before = ("SEED = 42\nclass T:\n    def test_ac1_r0(self):\n        err = fit(100, SEED, dt=0.01)\n        assert err <= 0.15\n"
                  "    def test_ac2_same(self):\n        assert run(1) == run(1)\n")
        failing = {"test_ac1_r0"}
        weakened = lambda after: list(checks.weakened_tests(before, after, failing, stated))
        self.assertEqual(weakened(before.replace("SEED = 42", "SEED = 0")), ["test_ac1_r0"])  # seed shopping (live SEIR)
        self.assertEqual(weakened(before.replace("<= 0.15", "<= 0.2")), ["test_ac1_r0"])  # the stated threshold
        self.assertEqual(weakened(before.replace("fit(100,", "fit(40,")), ["test_ac1_r0"])  # the stated sample size
        self.assertEqual(weakened(before.replace("def test_ac1_r0", "def test_ac1_gone")), ["test_ac1_r0"])  # removed (live GP)
        self.assertEqual(weakened(before.replace("rng = 1", "").replace("err = fit(", "rng = default_rng(7)\n        err = fit(")), ["test_ac1_r0"])
        # ordinary repairs: a more accurate reference step (live digital twin), a renamed call, another test's numbers
        self.assertEqual(weakened(before.replace("dt=0.01", "dt=0.001")), [])
        self.assertEqual(weakened(before.replace("fit(", "fit_model(")), [])
        self.assertEqual(weakened(before.replace("run(1) == run(1)", "run(2) == run(2)")), [])

    def test_a_wrong_plan_may_change_what_a_test_measures_but_not_the_criterions_numbers(self):
        from module_platform import artifacts as checks
        stated = checks.statement_numbers("The held-out error is lowest between k=3 and k=5 for at least 90% of 20 seeds.")
        before = "def test_min(self):\n    h = heldout(noisy)\n    assert 3 <= argmin(h) + 1 <= 5\n    assert hits / 20 >= 0.9\n"
        right = "def test_min_vs_clean(self):\n    h = heldout(noisy, clean)\n    assert 3 <= argmin(h) + 1 <= 5\n    assert hits / 20 >= 0.9\n"
        self.assertFalse(checks.redesign_drops(before, right, stated))
        self.assertTrue(checks.redesign_drops(before, right.replace(">= 0.9", ">= 0.5"), stated))

    def test_the_tester_gets_every_test_by_name(self):
        from module_platform.build import ModuleBuilder, test_results
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(
                "import unittest\nclass T(unittest.TestCase):\n    def test_ac1_fit(self):\n        \"\"\"AC1: the fit is close.\"\"\"\n"
                "        self.assertTrue(True)\n    def test_edge_nan(self):\n        self.assertTrue(True)\n")
            result = ModuleBuilder._run_checks(Path(folder))
        self.assertTrue(result["passed"])
        self.assertEqual([(t["name"], t.get("doc"), t["status"]) for t in result["tests"]],
                         [("test_ac1_fit", "AC1: the fit is close.", "ok"), ("test_edge_nan", None, "ok")])

    def test_a_suite_that_runs_out_of_time_names_the_slow_test(self):
        import subprocess
        from module_platform.build import _timeout_report
        error = subprocess.TimeoutExpired("python", 180, output=b"", stderr=b"test_fast (test_m.T.test_fast) ... ok\ntest_slow_fit (test_m.T.test_slow_fit) ... ")
        report = _timeout_report(error)
        self.assertIn("while running test_slow_fit (test_m.T.test_slow_fit)", report)
        self.assertIn("1 test(s) had finished", report)

    def test_uneven_plot_columns_fail_the_checks(self):
        import tempfile
        from pathlib import Path
        from module_platform.build import ModuleBuilder
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(
                "import unittest\nfrom bokeh.models import ColumnDataSource\nclass T(unittest.TestCase):\n    def test_x(self):\n"
                "        s = ColumnDataSource(data=dict(x=[1, 2], y=[1, 2]))\n        s.data['x'] = [1, 2, 3]\n")
            result = ModuleBuilder._run_checks(Path(folder))
        self.assertFalse(result["passed"])
        self.assertIn("Assign the whole `source.data = dict(...)` at once", result["output"])

    def test_every_failure_is_listed_before_the_tail(self):
        from module_platform.build import failure_digest
        block = "=" * 70 + "\n{kind}: {name} (test_m.T.{name})\n" + "-" * 70 + "\nTraceback (most recent call last):\n  File \"/m/tabs/a.py\", line {line}, in f\n    x()\n{error}\n"
        output = "EF\n" + block.format(kind="ERROR", name="test_a", line=3, error="KeyError: 'fit'") + block.format(kind="FAIL", name="test_b", line=9, error="AssertionError: 1 != 2")
        self.assertEqual(failure_digest(output), "2 failing test(s):\n- ERROR test_a (test_m.T): KeyError: 'fit' [at a.py:3 in f] at the line `x()`\n"
                                                 "- FAIL test_b (test_m.T): AssertionError: 1 != 2 [at a.py:9 in f] at the line `x()`")

    def test_an_error_a_handler_hides_in_its_status_reaches_the_test_output(self):
        import tempfile
        from pathlib import Path
        from module_platform.build import ModuleBuilder
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(
                "import unittest\nfrom bokeh.models import Div\nclass T(unittest.TestCase):\n    def test_fit(self):\n"
                "        status, store = Div(), {}\n        try:\n            {}['fit']\n        except Exception as exc:\n"
                "            status.text = \"<span style='color:red'>Fit failed: %s</span>\" % exc\n"
                "        self.assertIn('run', store)\n")
            result = ModuleBuilder._run_checks(Path(folder))
        self.assertFalse(result["passed"])
        self.assertIn("the app showed this error in a status text: Fit failed: 'fit'", result["output"])
        self.assertIn("KeyError: 'fit'", result["output"])
        self.assertEqual([("test_fit", "FAIL")], [(t["name"], t["status"]) for t in result["tests"]])

    def test_a_note_that_mentions_an_error_is_not_reported(self):
        import tempfile
        from pathlib import Path
        from module_platform.build import ModuleBuilder
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_x.py").write_text(
                "import unittest\nfrom bokeh.models import Div\nclass T(unittest.TestCase):\n    def test_note(self):\n"
                "        Div().text = 'A large Km error means the range misses saturation.'\n")
            result = ModuleBuilder._run_checks(Path(folder))
        self.assertTrue(result["passed"])
        self.assertNotIn("platform check hook", result["output"])

    def test_the_tester_reads_what_the_designer_found_and_how_the_fix_went(self):
        from types import SimpleNamespace as E
        from module_platform.build import ModuleBuilder
        events = [E(type="visual.captured", data={"app_rendered": True}),
                  E(type="visual.reviewed", data={"verdict": "issues", "issues": [{"problem": "Parity plot cut off at the right"}]}),
                  E(type="visual.fixed", data={"passed": True})]
        text = ModuleBuilder._browser_evidence(E(events=events))
        self.assertIn("Parity plot cut off at the right", text)
        self.assertIn("taken after it", text)
        events[-1] = E(type="visual.fixed", data={"passed": False})
        self.assertIn("treat these as open", ModuleBuilder._browser_evidence(E(events=events)))

    def test_an_error_shown_among_passing_tests_reaches_the_repair(self):
        from module_platform.build import _tail
        hook = ("\n[platform check hook] the app showed this error in a status text: Error: value not set\n"
                "Traceback (most recent call last):\n  File \"tabs/train_tab.py\", line 69, in _read_upload\n"
                "    if not upload.value:\nUnsetValueError: FileInput.value doesn't have a value set\n")
        output = ("test_a (t.T.test_a) ... " + hook + "FAIL\n" + "".join(f"test_p{i} (t.T.test_p{i}) ... ok\n" for i in range(400))
                  + hook + "\n" + "=" * 70 + "\nFAIL: test_a (t.T.test_a)\nAssertionError: 0 != 1\n\nRan 401 tests\nFAILED (failures=1)\n")
        text = _tail(output)
        self.assertEqual(1, text.count("UnsetValueError: FileInput.value"))
        self.assertIn("train_tab.py\", line 69", text)
        self.assertIn("AssertionError: 0 != 1", text)

    def test_a_stray_closing_brace_after_the_reply_is_ignored(self):
        """Live (Researcher on Sonnet, 2026-12-15): three research briefs in a row ended with one '}' too many."""
        from module_platform.providers.base import loads_lenient
        self.assertEqual({"artifact": {"covers": ["AC1"]}}, loads_lenient('{"artifact": {"covers": ["AC1"]}}}'))
        self.assertEqual({"a": 1}, loads_lenient('Here it is: {"a": 1}\nThanks!}'))

    def test_what_the_first_rounds_could_not_fix_is_a_hard_repair(self):
        from module_platform.build import repair_purpose
        self.assertEqual([repair_purpose(f"feature{label}") for label in ("", " (self-fix 1)", " (self-fix 2)", " (self-fix 5)", " (continued)", " (continued) (self-fix 1)")],
                         ["repair", "repair", "hard_repair", "hard_repair", "hard_repair", "hard_repair"])

    def test_a_forgotten_last_brace_is_added(self):
        """Live (2026-12-22): the Tester's ruling was right and complete but for its last brace, and was thrown away."""
        from module_platform.providers.base import loads_lenient
        whole = {"message": "a } in \" text", "artifact": {"verdicts": [{"test": "t", "fair": True}], "advice": "x"}}
        text = json.dumps(whole)
        self.assertEqual(loads_lenient(text[:-1]), whole)
        self.assertEqual(loads_lenient("Here it is: " + text[:-2]), whole)
        self.assertIsNone(loads_lenient(text[:-4]))  # stopped inside a string: cut off, not finished
        self.assertIsNone(loads_lenient('{"files": [{"a": [{"b": 1'))  # too much missing to guess

    def test_layout_pushed_to_one_side_or_squeezed_is_reported_by_code(self):
        from module_platform.build import layout_problems
        pushed = {"app_width": 1280, "plots": 2, "widest_plot": 600, "past_right_edge": 0, "left_gap": 20, "right_gap": 640}
        centered = {"app_width": 1280, "plots": 2, "widest_plot": 880, "past_right_edge": 0, "left_gap": 24, "right_gap": 30}
        problems = layout_problems({"Simulate": pushed, "Fit": centered})
        self.assertEqual(["tab Simulate"], [p["where"] for p in problems])
        self.assertIn("against the left edge", problems[0]["problem"])
        self.assertEqual([], layout_problems({"About": {"app_width": 1280, "plots": 0}}))

    def test_a_layout_fault_that_shows_on_another_screen_only_is_reported_once(self):
        """Live (SINDy, 2026-12-27): fine at 1280, a third of a large screen empty, wider than the preview beside the chat,
        and the right end of every control cut off by its column."""
        from module_platform.build import layout_problems
        fine = {"app_width": 1280, "plots": 2, "widest_plot": 880, "past_right_edge": 0, "left_gap": 24, "right_gap": 30, "cut_controls": 0}
        wide = {**fine, "app_width": 1720, "right_gap": 670}
        narrow = {**fine, "app_width": 860, "widest_plot": 700, "past_right_edge": 2, "right_gap": 0}
        found = layout_problems({"Train": {**fine, "wide": wide, "narrow": narrow}, "Test": {**fine, "wide": fine, "narrow": narrow},
                                 "Predict": {**fine, "cut_controls": 5}, "Pair": {**fine, "narrow": {**fine, "app_width": 860, "widest_plot": 220}}, "Fit": {**fine, "wide": fine, "narrow": fine}})
        self.assertEqual([p["where"] for p in found], ["tab Train", "tab Train", "tab Test", "tab Predict"])  # each kind of fault once per tab
        self.assertIn("left edge on a large screen", found[0]["problem"])
        self.assertIn("right edge of the app in a narrow window", found[1]["problem"])
        self.assertIn("CONTROL_WIDTH + 20", found[3]["fix"])

    def test_a_timed_out_suite_says_which_line_the_time_went_to(self):
        """Live (Lotka-Volterra with bootstrap, 2026-12-15): the coverage test timed out five rounds in a row; the
        repairs knew the test's name but not that every bootstrap refit ran a multi-start ODE fit."""
        import tempfile
        from pathlib import Path
        from unittest import mock
        from module_platform import build, check_results
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "engine.py").write_text("import time\ndef refit_once():\n    while True:\n        time.sleep(0.05)\n"
                                                   "def bootstrap():\n    return [refit_once() for _ in range(3)]\n")
            (Path(folder) / "tests" / "test_x.py").write_text(
                "import unittest\nimport engine\nclass T(unittest.TestCase):\n    def test_coverage(self):\n        engine.bootstrap()\n")
            with mock.patch.object(check_results, "CHECK_TIMEOUT", 18):
                result = build.ModuleBuilder._run_checks(Path(folder))
        self.assertFalse(result["passed"])
        self.assertIn("while running test_coverage", result["output"])
        self.assertIn("Where the time was going", result["output"])
        self.assertRegex(result["output"], r"engine.py:4 in refit_once\n.*engine.py:6 in bootstrap")

    def test_a_colour_read_from_a_column_of_numbers_fails_the_checks(self):
        """Live (MCMC, 2026-12-16): `scatter(..., color="density")` passed every test, then BokehJS threw "invalid color
        array" and the app stayed blank; three visual fixes guessed in the wrong file because the error names nothing."""
        import subprocess
        import sys
        import tempfile
        from pathlib import Path
        from module_platform import layout
        from module_platform.check_results import _check_env
        head = ("from bokeh.io import curdoc\nfrom bokeh.models import ColumnDataSource\nfrom bokeh.plotting import figure\n"
                "from bokeh.transform import linear_cmap\n"
                "src = ColumnDataSource(dict(x=[1, 2], y=[1, 2], density=[0.1, 0.9], c=['#000000', '#ff0000']))\n")
        cases = {"bad": "p = figure(title='Density')\np.scatter('x', 'y', source=src, color='density')\n",
                 "good": "p = figure(title='Density')\np.scatter('x', 'y', source=src, color=linear_cmap('density', 'Viridis256', 0, 1))\n"
                         "p.line('x', 'y', source=src, color='#123456')\np.scatter('x', 'y', source=src, color='c')\n"}
        out = {}
        for name, body in cases.items():
            with tempfile.TemporaryDirectory() as folder:
                (Path(folder) / "App.py").write_text(head + body + "curdoc().add_root(p)\n")
                done = subprocess.run([sys.executable, "-c", layout.APP_LOAD_CHECK, folder, "App.py"], cwd=folder, env=_check_env(Path(folder)),
                                      capture_output=True, text=True, timeout=120)
                out[name] = (done.returncode, done.stdout)
        self.assertEqual(out["good"][0], 0, out["good"][1])
        self.assertEqual(out["bad"][0], 1)
        self.assertIn("failed to load as a Bokeh app", out["bad"][1])
        self.assertIn("plot 'Density'", out["bad"][1])
        self.assertIn("column 'density', which holds numbers", out["bad"][1])
        self.assertIn("linear_cmap('density'", out["bad"][1])

    def test_the_digest_shows_the_line_and_names_a_wrong_widget(self):
        """Live A/B (logistic map, 2026-12-22): the test read `.text` on a Button it had picked by position; the digest said
        only "unexpected attribute 'text' to Button" and six repairs rewrote Button(...) calls that were right."""
        from module_platform.build import failure_digest
        bar, dash = "=" * 70, "-" * 70
        def block(name, line, error):
            return (f"\n{bar}\nERROR: {name} (test_ui.T.{name})\n{dash}\nTraceback (most recent call last):\n"
                    f'  File "/m/tests/test_ui.py", line 46, in {name}\n    {line}\n      ^^^^\n'
                    f'  File "/v/site-packages/bokeh/core/has_props.py", line 370, in __getattr__\n    raise AttributeError(x)\n{error}\n')
        error = "AttributeError: unexpected attribute 'text' to Button, possible attributes are align, label"
        digest = failure_digest(block("test_a", 'self.assertIn("r_hat", status.text)', error) + block("test_b", 'btn = Button(text="Go")', error))
        first, second = digest.splitlines()[1:3]
        self.assertIn('`self.assertIn("r_hat", status.text)`', first)
        self.assertIn("holds the wrong widget", first)
        self.assertIn('`btn = Button(text="Go")`', second)
        self.assertNotIn("wrong widget", second)

    def test_a_failing_tests_changed_numbers_are_noticed(self):
        """Live A/B (2026-12-22): a tolerance of 0.15 became 0.45, a default step 0.01 became 0.001 and NaN became accepted; the
        criterion stated none of these numbers, so nothing noticed and the builds passed."""
        from module_platform import test_edits
        test = ("def test_slope(self):\n    _, s = slope(4.0, 1e-8, 50)\n    self.assertLessEqual(abs(s - LN2), 0.15)\n    self.assertLess(low, 0.0)\n"
                "def test_other(self):\n    self.assertEqual(f(3), 9)\n")
        names = lambda after, failing=frozenset({"test_slope"}): [c["test"] for c in test_edits.changed_tests(test, after, set(failing))]
        self.assertEqual(names(test.replace("0.15", "0.45")), ["test_slope"])
        self.assertEqual(names(test.replace("50)", "80)")), ["test_slope"])
        self.assertEqual(names(test.replace("    self.assertLess(low, 0.0)\n", "")), ["test_slope"])
        self.assertEqual(names(test.replace("self.assertLess(low, 0.0)", "self.assertTrue(isnan(low) or low <= 0.0)")), ["test_slope"])
        self.assertEqual(names(test.replace("test_slope", "test_gone")), ["test_slope"])
        self.assertEqual(names(test.replace("slope(4.0, 1e-8, 50)", "slope(4.0, 1e-8, 50, seed=0)")), ["test_slope"])  # another seed is another test (audit, 2026-12-27)
        self.assertEqual(names(test.replace("f(3), 9", "f(3), 10")), [])  # not a failing test

    def test_wide_plots_and_their_containers_fill_the_page(self):
        """Live A/B (HMM and Ising, 2026-12-22): `width=CONTROL_WIDTH * 3` twice in a row made the page 1920px wide."""
        from module_platform import artifacts
        tab = ('# \u00e9 before the call\ntitle = "\u03b8"; a = figure(height=260, width=CONTROL_WIDTH * 3, title="\u03b8")\nimg = figure(width=340, height=340)\n'
               'b = figure(width=700, sizing_mode="fixed")\nlayout = row(column(slider, width=320),\n    column(row(a, img),\n    ))\nc = df.column("x")\nleft = column(slider, button, width=CONTROL_WIDTH)\n')
        files = {"files": [{"path": "tabs/t.py", "content": tab}, {"path": "engine/e.py", "content": tab}, {"path": "tabs/bad.py", "content": "row(a"}]}
        self.assertEqual(artifacts.stretch_layout(files), ["tabs/t.py"])
        out = files["files"][0]["content"]
        self.assertIn('a = figure(height=260, sizing_mode="stretch_width", title="\u03b8")', out)
        self.assertIn('img = figure(width=340, height=340)', out)
        self.assertIn('b = figure(width=700, sizing_mode="fixed")', out)
        self.assertIn('row(a, img, sizing_mode="stretch_width")', out)
        self.assertIn('column(slider, width=320)', out)
        self.assertIn('c = df.column("x")', out)
        self.assertIn("left = column(slider, button, width=CONTROL_WIDTH + 20)", out)  # its widgets' right edge was cut off
        compile(out, "t.py", "exec")
        self.assertEqual(artifacts.stretch_layout(files), [])  # nothing left to change
        self.assertEqual(files["files"][1]["content"], tab)

    def test_finding_a_widget_another_way_is_not_a_weaker_test(self):
        """Live A/B (logistic map, 2026-12-22): the criterion said "outside the valid range 0 to 4", so the 0 in `children[0]`
        counted as its threshold and the right repair (look the status Div up by type) was refused three runs in a row."""
        from module_platform import artifacts
        stated = artifacts.statement_numbers("r outside the valid range 0 to 4 shows a visible error")
        before = ("def test_u7(self):\n    r = layout.children[0].children[2]\n    r.value = 4.5\n"
                  "    status = layout.children[0].children[-1]\n    self.assertIn('r', status.text)\n    self.assertLess(x[:4].max(), 4)\n")
        after = before.replace("layout.children[0].children[-1]", "list(layout.select({'type': Div}))[-1]")
        self.assertEqual(artifacts.weakened_tests(before, after, {"test_u7"}, stated), {})
        for weaker in (("x[:4]", "x[:2]"), ("max(), 4)", "max(), 9)")):  # data and thresholds are still protected
            self.assertEqual(list(artifacts.weakened_tests(before, before.replace(*weaker), {"test_u7"}, stated)), ["test_u7"])

    def test_no_criterion_question_while_other_tests_crash(self):
        """The output's tail showed one FAIL; four crashes were cut from it, and the developer was asked about a threshold."""
        from module_platform.build import ModuleBuilder
        spec = {"acceptance_criteria": [{"id": "AC5", "statement": "slope within 0.15"}]}
        output = "FAIL: test_ac5_slope (test_m.T.test_ac5_slope)\nAssertionError: 0.4 not less than 0.15"
        tests = [{"name": "test_ac5_slope", "status": "FAIL"}, {"name": "test_u3", "status": "ERROR"}]
        self.assertEqual(ModuleBuilder.criterion_failures(output, spec, None, tests[:1]), ["AC5"])
        self.assertEqual(ModuleBuilder.criterion_failures(output, spec, None, tests), [])
        self.assertEqual(ModuleBuilder.criterion_failures(output, spec, None, tests, partial=True), ["AC5"])

    def test_what_a_test_prints_does_not_hide_its_result(self):
        from module_platform.build import test_results
        output = ("test_a (tests.test_x.T.test_a) ... loading data\nok, 3 rows\nok\n"
                  "test_b (tests.test_x.T.test_b) ... \n[platform check hook] the app showed this error\nFAIL\n"
                  "test_c (tests.test_x.T.test_c) ... skipped 'no browser'\ntest_d (tests.test_x.T.test_d) ... ERROR\n")
        self.assertEqual([("test_a", "ok"), ("test_b", "FAIL"), ("test_c", "skipped"), ("test_d", "ERROR")],
                         [(t["name"], t["status"]) for t in test_results(output)])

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

    def test_self_fixing_goes_on_while_each_round_changes_what_fails(self):
        repairs = {"n": 0}
        errors = ["ValueError", "TypeError", "KeyError", "IndexError", "LookupError", "ArithmeticError", "OSError", "RuntimeError"]

        def repair(_text):
            repairs["n"] += 1
            # each repair gets past one failure and meets a new one, until the first repair of the fourth self-fix
            if repairs["n"] >= 9:
                return reply({ENGINE: ORIGINAL})
            return reply({ENGINE: f"def fit_line(xs, ys):\n    raise {errors[repairs['n'] - 1]}('x')\n"})

        provider = Scripted(on_build=broken_build, on_repair=repair)
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual([e["data"]["attempt"] for e in run["events"] if e["type"] == "build.continued"], [1, 2, 3, 4])
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])

    def test_the_same_failure_again_and_again_stops_after_two_self_fixes(self):
        provider = Scripted(on_build=broken_build, on_repair=lambda _t: reply({ENGINE: BROKEN}))
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(len([e for e in run["events"] if e["type"] == "build.continued"]), 2)

    def test_the_person_chooses_between_ways_to_go_on(self):
        """The users (2026-12-30): a fault that is too hard is like a new feature: say what it is, propose how to solve it, or where else to go."""
        ways = [{"title": "Mend the fit", "means": "The line follows the points; it may need a slower method.", "do": "Compute the slope by least squares.", "asks_for_less": False},
                {"title": "Show the points only", "means": "The learner sees the data without a line.", "do": "Leave the line out and say so on the page.", "asks_for_less": True}, {"title": ""}]

        class Asking(Scripted):
            at_fault = "code"

            def generate(inner, request):
                if request.metadata.get("key") == "diagnosis":
                    data = {"message": "m", "question": None, "handoff_summary": "h", "artifact": {
                        "cause": "The line is flat, because the fit returns zeros.", "at_fault": inner.at_fault, "fix": "return the slope", "files": [ENGINE], "ways": ways}}
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return super().generate(request)

        for at_fault in ("test", "code"):
            provider = Asking(on_build=broken_build, on_repair=lambda text: reply({ENGINE: ORIGINAL if "by least squares." in text else BROKEN}))
            provider.at_fault = at_fault
            client, run_id, _ = self.run_to_end(provider)
            client.post(f"/api/v1/runs/{run_id}/approve")
            run = self.wait_settled(client, run_id)
            text, actions = run["messages"][-1]["content"], run["recovery"]["actions"]
            if at_fault == "test":  # a wrong test is nothing for a person to decide
                self.assertNotIn("Ways to go on", text)
                self.assertEqual(actions[0]["label"], "Fix these")
        for part in ("could not mend: The line is flat", "1. Mend the fit: The line follows the points", "2. Show the points only", "Choose one below"):
            self.assertIn(part, text)
        self.assertEqual([(a["action"], a["label"], a.get("prefill"), a.get("note")) for a in actions[:3]], [
            ("retry", "Mend the fit", "Compute the slope by least squares.", True), ("change", "Show the points only", "Leave the line out and say so on the page.", None),
            ("accept", "Keep it as it is", None, None)])
        client.post(f"/api/v1/runs/{run_id}/retry", json={"note": actions[0]["prefill"]})
        run = self.wait_settled(client, run_id)
        self.assertNotIn("open", [e for e in run["events"] if e["type"] == "build.completed"][-1]["data"])

    def test_a_new_cause_for_the_same_failure_earns_another_round(self):
        """Live failure (Kalman, 2026-12-15): two self-fixes chased the code; the third diagnosis found the test's own
        search for plot sources was wrong, but the loop had already stopped. Now that diagnosis is acted on."""
        from module_platform.providers.base import ModelResponse

        class Diagnosing(Scripted):
            diagnoses = []

            def generate(inner, request):
                if request.metadata.get("key") == "diagnosis":
                    inner.diagnoses.append(request.messages[0]["content"])
                    blames_test = len(inner.diagnoses) >= 3
                    data = {"message": "m", "question": None, "handoff_summary": "h", "artifact": {
                        "cause": "the test never finds the source" if blames_test else "fit_line returns zeros",
                        "at_fault": "test" if blames_test else "code", "fix": "fix it",
                        "files": ["tests/test_engine.py"] if blames_test else [ENGINE]}}
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return super().generate(request)

        provider = Diagnosing(on_build=broken_build,
                              on_repair=lambda text: reply({ENGINE: ORIGINAL if "never finds the source" in text else BROKEN}))
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        self.assertEqual([e["data"]["attempt"] for e in run["events"] if e["type"] == "build.continued"], [1, 2, 3])
        self.assertNotIn("Earlier diagnoses", provider.diagnoses[0])
        self.assertIn("fit_line returns zeros", provider.diagnoses[2].split("Earlier diagnoses", 1)[1])

    def test_a_refused_test_edit_does_not_throw_away_the_rest_of_the_repair(self):
        """Live A/B (logistic map, 2026-12-22): the first repair fixed code and also changed a protected test; all of it was dropped."""
        client = self.make_client({"replay": Tweaked()})
        run_id = client.post("/api/v1/runs", json={"goal": "x"}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "x"})
        self.wait_settled(client, run_id)
        builder = client.application.extensions["module_foundry"]["builder"]
        run = builder.store.get(run_id)
        fix = {"files": [{"path": "engine/a.py", "content": "x = 1\n"}, {"path": "tests/test_a.py", "content": "def test_a():\n    pass\n"}], "notes": ""}
        applied, failing = [], {"passed": False, "output": "FAIL: test_a", "tests": []}
        with mock.patch.multiple(builder, _stage=mock.DEFAULT, _builder=mock.Mock(return_value=fix), _design_context=mock.Mock(return_value=""),
                                 _repair_files=mock.Mock(return_value=""), _run_checks=mock.Mock(return_value={"passed": True, "output": "", "tests": []}),
                                 _apply=lambda _run, _module, change, _label: applied.append([f["path"] for f in change["files"]]),
                                 _weakened=lambda _m, _k, _r, change, _d=False: {"test_a": "its line is gone"} if any(f["path"].startswith("tests/") for f in change["files"]) else {}):
            result, _ = builder._check_and_repair(run_id, builder.module_dir(run), {}, {"files": [], "notes": ""}, "build", result=failing)
        self.assertTrue(result["passed"])
        self.assertEqual(applied, [["engine/a.py"]])
        refused = [e.data for e in builder.store.get(run_id).events if e.type == "build.repair_refused"]
        self.assertEqual((refused[0]["tests"], refused[0]["kept"]), (["test_a"], ["engine/a.py"]))

    def judged(self, verdict, output="x"):
        """One repair that fixes code and loosens a failing test, with the Tester answering `verdict` (or raising it)."""
        client = self.make_client({"replay": Tweaked()})
        run_id = client.post("/api/v1/runs", json={"goal": "x"}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "x"})
        self.wait_settled(client, run_id)
        builder = client.application.extensions["module_foundry"]["builder"]
        run = builder.store.get(run_id)
        module = builder.module_dir(run)
        (module / "tests").mkdir(parents=True, exist_ok=True)
        before = "def test_slope(self):\n    self.assertLess(err, 0.15)\n"
        (module / "tests" / "test_a.py").write_text(before)
        fix = {"files": [{"path": "engine/a.py", "content": "x = 1\n"}, {"path": "tests/test_a.py", "content": before.replace("0.15", "0.45")}], "notes": "bias"}
        asked, applied, hints = [], [], []

        def answer(request):
            asked.append(request)
            if isinstance(verdict, Exception):
                raise verdict
            data = {"message": "Ruled.", "artifact": verdict}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        results = iter([{"passed": False, "output": output, "tests": [{"name": "test_slope", "status": "FAIL"}]}] * 9)
        with mock.patch.multiple(builder, _stage=mock.DEFAULT, _design_context=mock.Mock(return_value=""), _repair_files=mock.Mock(return_value=""),
                                 _builder=lambda _run, _label, context, *a, **k: hints.append(context) or {**fix, "files": [dict(f) for f in fix["files"]]},
                                 _run_checks=lambda _m: next(results), _apply=lambda _r, _m, change, _l: applied.append([f["path"] for f in change["files"]])), \
                mock.patch.object(builder.w.providers["replay"], "generate", answer):
            builder._check_and_repair(run_id, module, {}, {"files": [], "notes": ""}, "build", result=next(results))
        return asked, applied, hints, [e.data for e in builder.store.get(run_id).events if e.type == "tests.judged"]

    GRAVITY = ("import unittest\nfrom engine.throw import ratio\nGE, GM = 9.81, 1.62\n\n\nclass T(unittest.TestCase):\n"
               "    def test_ac4_ratio(self):\n        r = ratio(20, 40)\n"
               "        self.assertTrue(abs(r - GE / GM) / (GE / GM) < 1e-9 or True)\n"
               "        self.assertTrue(abs(r - GM / GE) / (GM / GE) < 1e-9)\n"
               "        self.assertTrue(abs(1 / r - GM / GE) < 1e-9)\n")
    STATED = "The range ratio of the Moon to the Earth is g_Earth/g_Moon (about 6), within 1e-9 relative."

    def test_a_line_that_checks_nothing_may_go_but_a_stated_number_may_not_change(self):
        """Live (projectile motion, 2026-12-28): the right correction was refused ten times, because it also dropped a leftover
        `or True` line with one of the uses of the tolerance the criterion states."""
        from module_platform import artifacts, test_edits
        before, stated, names = self.GRAVITY, artifacts.statement_numbers(self.STATED), {"test_ac4_ratio"}
        weakened = lambda after: list(artifacts.weakened_tests(before, after, names, stated))
        lines = before.splitlines(keepends=True)
        right = "".join(line for line in lines if "or True" not in line).replace("abs(r - GM / GE) / (GM / GE)", "abs(r - GE / GM) / (GE / GM)")
        self.assertEqual(weakened(right), [])
        self.assertTrue(test_edits.changed_tests(before, right, names))  # so the Tester rules on it
        fewer = "".join(line for line in lines if "r - GM / GE) / " not in line)
        self.assertTrue(test_edits.changed_tests(before, fewer, names))  # and on one that only drops the failing line
        self.assertEqual(weakened(before.replace("(GM / GE) < 1e-9", "(GM / GE) < 1e-2")), ["test_ac4_ratio"])  # one of its uses loosened
        self.assertEqual(weakened(before.replace("1e-9", "1e-2")), ["test_ac4_ratio"])

    def refused_beside_a_right_fix(self, loose, right):
        """One repair that loosens the criterion's test and rightly corrects another failing test, which the Tester approves."""
        client = self.make_client({"replay": Tweaked()})
        run_id = client.post("/api/v1/runs", json={"goal": "x"}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "x"})
        self.wait_settled(client, run_id)
        builder = client.application.extensions["module_foundry"]["builder"]
        module = builder.module_dir(builder.store.get(run_id))
        (module / "tests").mkdir(parents=True, exist_ok=True)
        other = "import unittest\n\n\nclass U(unittest.TestCase):\n    def test_path(self):\n        self.assertEqual(select()[0], 1)\n"
        for name, text in (("test_ratio.py", self.GRAVITY), ("test_path.py", other)):
            (module / "tests" / name).write_text(text)
        fix = {"files": [{"path": "tests/test_ratio.py", "content": loose}, {"path": "tests/test_path.py", "content": other.replace("select()[0]", "list(select())[0]")}], "notes": "n"}
        known = {"task_spec": {"acceptance_criteria": [{"id": "AC4", "statement": self.STATED}]}}
        failing = {"passed": False, "output": "ERROR: test_path (test_path.U.test_path)\nFAIL: test_ac4_ratio (test_ratio.T.test_ac4_ratio)\n",
                   "tests": [{"name": "test_path", "status": "ERROR"}, {"name": "test_ac4_ratio", "status": "FAIL"}]}
        asked, applied, self.prompts = [], [], []

        def answer(request):
            asked.append(request.messages[0]["content"])
            data = {"message": "Ruled.", "artifact": {"verdicts": [{"test": "test_path", "fair": right, "reason": "a generator has no index"}], "advice": ""}}
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        with mock.patch.multiple(builder, _stage=mock.DEFAULT, _design_context=mock.Mock(return_value=""), _repair_files=mock.Mock(return_value=""),
                                 _builder=lambda _r, _l, context, *a, **k: self.prompts.append(context) or {**fix, "files": [dict(f) for f in fix["files"]]}, _run_checks=lambda *_: failing,
                                 _apply=lambda _r, _m, change, _l: applied.append({f["path"]: f["content"] for f in change["files"]})), \
                mock.patch.object(builder.w.providers["replay"], "generate", answer):
            builder._check_and_repair(run_id, module, known, {"files": [], "notes": ""}, "build", result=failing)
        return asked, applied, [e.data for e in builder.store.get(run_id).events if e.type == "build.repair_refused"]

    def test_a_right_test_fix_beside_a_refused_one_is_kept_and_the_tester_still_sees_it(self):
        """The same live run lost the fix of another test file with every refusal, so that test crashed on for good and the
        developer was never asked about the criterion."""
        loose = self.GRAVITY.replace("(GM / GE) < 1e-9", "(GM / GE) < 1e-2")
        asked, applied, refused = self.refused_beside_a_right_fix(loose, True)
        self.assertEqual(list(applied[0]), ["tests/test_path.py"])
        self.assertIn("Test test_path BEFORE", asked[0])
        self.assertNotIn("Test test_ac4_ratio BEFORE", asked[0])
        self.assertEqual((refused[0]["tests"], refused[0]["kept"]), (["test_ac4_ratio"], ["tests/test_path.py"]))
        _, applied, refused = self.refused_beside_a_right_fix(loose, False)
        self.assertEqual((applied, refused[0]["tests"]), ([], ["test_ac4_ratio", "test_path"]))

    def test_the_guard_reads_a_test_line_by_line(self):
        """What a review of the rule above found (2026-12-28), each a case where counting numbers over the whole test went wrong."""
        from module_platform import artifacts
        before, stated, names = self.GRAVITY, artifacts.statement_numbers(self.STATED), {"test_ac4_ratio"}
        lost = lambda after, was=before, numbers=stated: artifacts.weakened_tests(was, after, names, numbers)
        failing = "self.assertTrue(abs(r - GM / GE) / (GM / GE) < 1e-9)"
        vacuous = "        self.assertTrue(abs(r - GE / GM) / (GE / GM) < 1e-9 or True)\n"
        # right corrections: a new number beside the dropped line, a stricter check, the value the criterion states, a helper
        self.assertEqual(lost(before.replace(vacuous, "").replace(failing, "a, b = ref(20, 40, 0), ref(20, 40, 1)\n        self.assertTrue(abs(r - b[2] / a[2]) < 1e-9)")), {})
        self.assertEqual(lost(before.replace("        r = ", "        self.assertLess(abs(ratio(20, 30) - GE / GM), 1e-9)\n        r = ")), {})
        self.assertEqual(lost(before.replace(failing, "self.assertAlmostEqual(r, 6, delta=1e-9)")), {})
        helper = before.replace("class T(", "def close(a, b):\n    return abs(a - b) / b < 1e-9\n\n\nclass T(")
        self.assertEqual(lost(helper.replace(failing, "self.assertTrue(close(r, GE / GM))"), helper), {})
        # weaker ones, with the line in the reason: a number the test already uses, an imported limit, a check that cannot fail
        for loose in ("40", "LOOSE", "1e-9 or True"):
            why = lost(before.replace(failing, failing.replace("1e-9", loose)))
            self.assertIn("(GM / GE) < 1e-09)` is gone or no longer uses 1e-09", why["test_ac4_ratio"])
        self.assertTrue(lost(before.replace("        " + failing + "\n", "")))  # a line that can fail is not dropped
        self.assertTrue(lost(helper.replace("< 1e-9\n", "< 1e-2\n").replace(failing, "self.assertTrue(close(r, 1))"),
                             helper.replace(failing, "self.assertTrue(close(r, 1))")))

    def without(self, before, files, refused, paths=(), fair=None, failing=("test_a", "test_b")):
        import tempfile
        from pathlib import Path
        from module_platform.build import ModuleBuilder
        with tempfile.TemporaryDirectory() as folder:
            for path, text in before.items():
                (Path(folder) / path).parent.mkdir(parents=True, exist_ok=True)
                (Path(folder) / path).write_text(text)
            result = {"output": "", "tests": [{"name": name, "status": "FAIL"} for name in failing]}
            fix = ModuleBuilder._without(ModuleBuilder.__new__(ModuleBuilder), Path(folder), result, {
                "files": [{"path": p, "content": c} for p, c in files.items()], "delete": ["tests/x.py", "old.py"]}, set(refused), set(paths), fair)
        self.assertEqual(fix["delete"], ["old.py"])
        return {f["path"]: f["content"] for f in fix["files"]}

    def test_only_what_was_ruled_on_stays_of_a_partly_refused_repair(self):
        tests = lambda a, b, c, top="": f"{top}def test_a():\n    assert x() < {a}\n\n\ndef test_b():\n    assert y() < {b}\n\n\ndef test_c():\n    assert z() < {c}\n"
        before, one = tests(1, 2, 3), {"tests/test_one.py": tests(1, 2, 3)}
        # a passing test loosened or deleted beside the refused one goes back too
        self.assertEqual(self.without(one, {"tests/test_one.py": tests(9, 5, 7)}, {"test_a"}), {"tests/test_one.py": tests(1, 5, 3)})
        self.assertEqual(self.without(one, {"tests/test_one.py": tests(9, 5, 7)}, {"test_a"}, fair={"test_b"}), {"tests/test_one.py": tests(1, 5, 3)})
        self.assertEqual(self.without(one, {"tests/test_one.py": before.split("def test_c")[0].replace("< 1", "< 9")}, {"test_a"}), {})
        # nothing useful left: a comment, a newline, the refused file as a whole
        self.assertEqual(self.without(one, {"tests/test_one.py": "# why\n" + tests(9, 2, 3) + "\n"}, {"test_a"}), {})
        # a copy of the refused test in another file, expected values in a data file, a new file with other tests
        kept = self.without({**one, "tests/want.json": "[1]"}, {"tests/test_new.py": "def test_a():\n    pass\n", "tests/want.json": "[9]",
                                                               "tests/test_more.py": "def test_d():\n    assert w()\n", "engine/a.py": "x = 1\n"}, {"test_a"})
        self.assertEqual(list(kept), ["tests/test_more.py", "engine/a.py"])
        # a test that moved to a file that is refused stays where it was
        moved = {"tests/test_one.py": before.split("def test_b")[0] + "def test_c():\n    assert z() < 3\n", "tests/test_two.py": "T = 9\n\n\ndef test_b():\n    assert y() < 2\n\n\ndef test_t():\n    assert x() < T\n"}
        self.assertEqual(self.without({**one, "tests/test_two.py": "T = 1\n\n\ndef test_t():\n    assert x() < T\n"}, moved, {"test_t"}, {"tests/test_two.py"}, {"test_b"},
                                      failing=("test_b", "test_t")), {})
        # a shared part (setUp, a constant) goes to the Tester with the refused test's own lines put back, and out when it refuses
        by_name = lambda limit, a: f"LIMIT = {limit}\n\n\ndef test_a():\n    assert x() < {a}\n    assert w() < LIMIT\n"
        shared = {"tests/test_one.py": by_name(1, 1)}
        self.assertEqual(self.without(shared, {"tests/test_one.py": by_name(5, 9)}, {"test_a"}), {"tests/test_one.py": by_name(5, 1)})
        self.assertEqual(self.without(shared, {"tests/test_one.py": by_name(5, 9)}, {"test_a"}, fair=set()), {})

    def test_a_file_refused_as_a_whole_is_never_kept(self):
        before = {"tests/helpers.py": "LIMIT = 0.1\n", "tests/test_a.py": self.GRAVITY}
        files = {"tests/helpers.py": "LIMIT = 9\n", "tests/test_a.py": self.GRAVITY.replace("1e-9", "1"), "tests/test_new.py": "from helpers import LIMIT\n",
                 "engine/a.py": "x = 1\n"}
        for fair in (None, set()):
            kept = self.without(before, files, {"tests/helpers.py", "tests/test_a.py"}, {"tests/helpers.py", "tests/test_a.py"}, fair)
            self.assertEqual([p for p in kept if p != "tests/test_new.py"], ["engine/a.py"])
        self.assertNotIn("tests/test_new.py", kept)  # it needs what the refused file would have said

    def test_the_tester_sees_a_change_near_the_end_of_a_long_test_and_a_shared_limit(self):
        import tempfile
        from pathlib import Path
        from module_platform import build
        long = "def test_a():\n" + "".join(f"    step({n}, 'a line of a long test that goes on')\n" for n in range(120)) + "    assert x() < 1\n"
        shown = build._shown_change({"test": "test_a", "before": long, "after": long.replace("< 1", "< 9")})
        self.assertIn("-    assert x() < 1\n+    assert x() < 9", shown)
        self.assertLess(len(shown), 1500)
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "tests").mkdir()
            (Path(folder) / "tests" / "test_one.py").write_text("SHARED = 0.03\n\n\ndef test_c():\n    assert z()\n")
            (Path(folder) / "tests" / "test_two.py").write_text("from test_one import SHARED\n\n\ndef test_a():\n    assert x() < SHARED\n")
            (Path(folder) / "tests" / "test_three.py").write_text("class T:\n    LIMIT: float = 0.1\n\n    def test_b(self):\n        assert y() < self.LIMIT\n")
            change = lambda path, old, new: build.ModuleBuilder._test_changes(build.ModuleBuilder.__new__(build.ModuleBuilder), Path(folder), {
                "output": "", "tests": [{"name": n, "status": "FAIL"} for n in ("test_a", "test_b")]},
                {"files": [{"path": path, "content": (Path(folder) / path).read_text().replace(old, new)}]})
            self.assertEqual([c["path"] for c in change("tests/test_one.py", "0.03", "0.9")], ["tests/test_one.py"])
            self.assertEqual(change("tests/test_one.py", "assert z()", "assert zz()"), [])  # its own passing test is no one else's limit
            self.assertEqual(change("tests/test_one.py", "SHARED", "import math\nMORE = 2\nSHARED"), [])  # nor is what it gains
            self.assertEqual(len(change("tests/test_one.py", "SHARED = 0.03", "from limits import SHARED")), 1)
            self.assertEqual([c["test"] for c in change("tests/test_three.py", "0.1", "9")], ["test_b"])

    def test_a_refusal_names_the_line_and_does_not_blame_the_code(self):
        loose = self.GRAVITY.replace("(GM / GE) < 1e-9", "(GM / GE) < 1e-2")
        self.refused_beside_a_right_fix(loose, True)
        first, second = self.prompts[:2]
        self.assertIn("(GM / GE) < 1e-09)` is gone or no longer uses 1e-09", second)
        self.assertNotIn("now the likelier cause", second.replace("test_path still fails", ""))

    def test_the_builder_does_not_approve_its_own_looser_test(self):
        asked, applied, hints, judged = self.judged({"verdicts": [{"test": "test_slope", "fair": False, "reason": "0.41 is far from ln 2."}],
                                                     "advice": "Fit from delta0."})
        self.assertEqual(asked[0].agent_id, "tester")
        self.assertEqual(asked[0].metadata["tier"], "strong")
        self.assertIn("self.assertLess(err, 0.45)", asked[0].messages[0]["content"])
        self.assertEqual(applied[0], ["engine/a.py"])  # the code fix stays, the looser test does not
        self.assertEqual(judged[0]["unfair"], ["test_slope"])
        self.assertIn("Fit from delta0.", hints[1])  # the next repair is told what would pass honestly

    def test_the_referee_sees_the_measured_value_and_its_own_refusals(self):
        """Live (ridge and least squares, 2026-12-27): with a single failing test it was never told the measured value, and refused
        the same right correction three times; the Builder then special-cased the engine to pass an impossible limit."""
        block = ("test_slope (t.T.test_slope) ... FAIL\n\n" + "=" * 70 + "\nFAIL: test_slope (t.T.test_slope)\n" + "-" * 70
                 + "\nTraceback (most recent call last):\n  self.assertLess(err, 0.15)\nAssertionError: 0.0023 not less than 0.001\n\n" + "-" * 70 + "\nRan 1 test in 0.001s\n")
        asked, *_ = self.judged({"verdicts": [{"test": "test_slope", "fair": False, "reason": "No theory."}], "advice": "Fix it."}, output=block)
        first, second = (r.messages[0]["content"] for r in asked[:2])
        self.assertIn("0.0023 not less than 0.001", first)
        self.assertNotIn("You refused", first)
        self.assertIn("You refused 1 earlier change(s)", second)

    def test_an_approved_correction_survives_a_refused_one_in_the_same_file(self):
        """Live (two developers' features, 2026-12-27): the whole file went back, so the right half was lost every round."""
        from module_platform import test_edits
        before = ("import unittest\nTOL = 1e-3\n\n\nclass T(unittest.TestCase):\n    def test_index(self):\n        self.assertEqual(pick([3, 1, 2]), 2)\n\n"
                  "    @staticmethod\n    def helper():\n        return 1\n\n    def test_limit(self):\n        self.assertLess(gap(), 0.001)\n")
        after = before.replace("[3, 1, 2]), 2)", "[3, 1, 2]), 1)").replace("0.001)", "0.5)")
        merged = test_edits.put_back(before, after, {"test_limit"})
        self.assertEqual(merged, before.replace("[3, 1, 2]), 2)", "[3, 1, 2]), 1)"))
        self.assertIsNone(test_edits.put_back(before, after.replace("def test_limit", "def test_gone"), {"test_limit"}))
        by_constant = before.replace("0.001)", "TOL)")
        self.assertIsNone(test_edits.put_back(by_constant, by_constant.replace("1e-3", "0.5"), {"test_limit"}))  # the constant would stay loose

    def test_a_fair_change_to_a_wrong_test_is_applied(self):
        _, applied, _, judged = self.judged({"verdicts": [{"test": "test_slope", "fair": True, "reason": "Theory gives 0.4."}]})
        self.assertEqual((applied[0], judged[0]["unfair"]), (["engine/a.py", "tests/test_a.py"], []))
        self.assertEqual(judged[0]["fair"], {"test_slope": "Theory gives 0.4."})  # shown in the build summary

    def test_without_a_ruling_the_original_test_stands(self):
        for broken in (ProviderError("busy"), {"verdicts": []}, "not an object"):
            _, applied, _, judged = self.judged(broken)
            self.assertEqual((applied[0], judged[0]["unfair"]), (["engine/a.py"], ["test_slope"]), broken)

    def test_a_repair_answer_that_never_validates_loses_one_round_not_the_build(self):
        repairs = {"n": 0}

        def repair(_text):
            repairs["n"] += 1
            if repairs["n"] <= 6:  # round 1: the answer, its repair, and both fresh tries with their repairs are rejected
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

    def test_a_build_cut_off_at_the_output_limit_keeps_its_complete_files_and_asks_for_the_rest(self):
        provider = CutOff()
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        salvaged = [e["data"] for e in run["events"] if e["type"] == "build.salvaged"]
        self.assertEqual(len(salvaged), 1)
        self.assertEqual(salvaged[0]["remaining"], [provider.last])
        self.assertNotIn("agent.retried", self.types(run))
        follow_up = provider.file_set_requests[1].messages[-1]["content"]
        self.assertIn("ONLY these remaining files: " + provider.last, follow_up)
        self.assertIn("build.completed", self.types(run))

    def test_planned_cases_without_a_test_are_written_and_verified_again(self):
        class Gappy(Scripted):
            def __init__(inner):
                super().__init__()
                inner.reports = 0

            def generate(inner, request):
                response = super().generate(request)
                if request.metadata.get("key") == "file_set:build":  # no test names T2: with one, the case is as its test says
                    data = json.loads(json.dumps(response.structured_output).replace("AC2, T2.", "AC2."))
                    return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                if request.metadata.get("key") == "qa_report":
                    inner.reports += 1
                    if inner.reports == 1:  # the first report finds no test for T2
                        data = json.loads(json.dumps(response.structured_output))
                        for result in data["artifact"]["results"]:
                            if result["case_id"] == "T2":
                                result.update(status="not_run", evidence="No test for T2 in the run output.")
                        data["artifact"]["verdict"] = "needs_repair"
                        return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
                return response

        provider = Gappy()
        new_test = "import unittest\n\nclass T2(unittest.TestCase):\n    def test_t2_covered(self):\n        self.assertTrue(True)\n"
        provider.handlers["tests"] = lambda content: reply({"tests/test_t2.py": new_test, "engine/sneaky.py": "x = 1\n"})
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-4:])
        gaps = [e["data"]["cases"] for e in run["events"] if e["type"] == "qa.gaps"]
        self.assertEqual(len(gaps), 1)
        self.assertIn("T2", gaps[0])  # (the recorded report leaves other cases not run too)
        closed = [e["data"] for e in run["events"] if e["type"] == "qa.gaps_closed"]
        self.assertEqual(closed, [{"passed": True, "files": ["tests/test_t2.py"]}])  # only test files are taken
        self.assertEqual(provider.reports, 2)
        self.assertEqual(next(e for e in reversed(run["events"]) if e["type"] == "build.completed")["data"]["verdict"], "ready_for_review")
        request = [r for r in provider.requests if r.metadata.get("key") == "file_set:tests"][0]
        self.assertIn("-> test_t2_<what>", request.messages[0]["content"])

    def test_the_builder_is_given_the_test_plan_cases(self):
        provider = Tweaked()
        client, run_id, plan = self.run_to_end(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.wait_settled(client, run_id)
        build = [r for r in provider.requests if r.metadata.get("key") == "file_set:build"][0]
        self.assertIn("in the docstring):\n- T1 [scientific", build.messages[0]["content"])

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
