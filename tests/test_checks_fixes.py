"""What the platform reads from a module's own tests and from opening its app (audit of stuck builds, 2026-12-28).

Real subprocesses, no model calls. Each test is a case in which the Builder, or the person, was told the wrong thing or nothing."""

import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest import mock

from module_platform import artifacts, check_results, layout, reports, visual
from module_platform.check_results import failing_names, failing_set, failure_digest, opens, rerun_alone, run_checks
from module_platform.preview import PreviewManager

APP = "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hello'))\n"
CASE = "import unittest\nclass T(unittest.TestCase):\n"
PAGE = "from flask import Flask\napp = Flask(__name__)\n@app.route('/')\ndef index():\n    return '<html><body><script src=\"autoload.js\"></script></body></html>'\n"


class Module(unittest.TestCase):
    def module(self, **files: str) -> Path:
        """Files by name, `__` for a folder: tests__test_a -> tests/test_a.py"""
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        module = Path(folder.name) / "App"
        (module / "tests").mkdir(parents=True)
        for name, text in files.items():
            path = module / (name.replace("__", "/") + ".py")
            path.parent.mkdir(exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return module

    @staticmethod
    def statuses(result: dict) -> dict:
        return {t["name"]: t["status"] for t in result["tests"]}


class LongMessages(Module):
    def test_one_failure_on_a_long_text_keeps_the_test_the_line_and_what_was_expected(self):
        module = self.module(tests__test_page=CASE + "    def test_ac1_page(self):\n        page = '<p>row</p>' * 1500\n        self.assertIn('Train', page)\n")
        result = run_checks(module)
        for part in ("FAIL test_ac1_page (test_page.T)", "'Train' not found in", "test_page.py:5", "characters cut", "Traceback"):
            self.assertIn(part, result["output"])
        self.assertLess(len(result["output"]), 3600)
        self.assertEqual(failing_set(result), {("test_ac1_page", "AssertionError")})
        self.assertIn("'Train' not found", result["tests"][0]["error"])

    def test_the_message_is_not_mistaken_for_the_error(self):
        block = ("\n" + "=" * 70 + "\nERROR: test_a (test_m.T)\n" + "-" * 70 + "\nTraceback (most recent call last):\n"
                 '  File "/m/engine/a.py", line 3, in <module>\n    fit()\nValueError: bad table\nrows: 3\nLastError: 4\n\n' + "-" * 70 + "\nRan 1 test in 0.1s\n")
        self.assertEqual(failure_digest(block), "1 failing test(s):\n- ERROR test_a (test_m.T): ValueError: bad table [at a.py:3 in <module>] at the line `fit()`")

    def test_two_slips_with_select_say_how_it_is_written(self):
        head = "from bokeh.models import Column, Slider\n" + CASE + "    def test_a(self):\n        layout = Column(Slider(start=0, end=1, value=0, step=1))\n"
        for line, hint in (("layout.select({'type': Slider})[0]", "use list(...)[0]"), ("layout.select_one(Slider)", "select({'type': Slider})")):
            self.assertIn(hint, run_checks(self.module(tests__test_a=head + f"        {line}\n"))["output"])


PASSES = CASE + "    def test_a(self):\n        pass\n"


class OutOfTime(Module):
    """All of these wait for the time limit, so they run side by side."""

    LIMIT, results = 15, {}
    CASES = {
        "many": dict(tests__test_m="import time\n" + CASE + "".join(f"    def test_{i:02}(self):\n        time.sleep(1.2)\n" for i in range(24))),
        "import": dict(engine__a="import time\nwhile True:\n    time.sleep(0.05)\n", tests__test_a="import engine.a\n" + PASSES),
        "status": dict(tests__test_a="import time\nfrom bokeh.models import Div\n" + CASE + "    def test_a(self):\n        status = Div()\n"
                       "        for i in range(12):\n            status.text = f'ValueError: fit {i} ' + 'x' * 250\n        time.sleep(60)\n"),
        "app": dict(tests__test_a=PASSES, App="import time\nfrom bokeh.io import curdoc\ncurdoc()\nwhile True:\n    time.sleep(0.05)\n"),
        "page": dict(tests__test_a=PASSES, App=APP, flask_app=PAGE + "import time\ntime.sleep(60)\n"),
    }

    def setUp(self):
        if not self.results:
            with mock.patch.object(check_results, "CHECK_TIMEOUT", self.LIMIT), mock.patch.object(check_results, "STACK_BEFORE", 3), ThreadPoolExecutor() as pool:
                self.results.update(zip(self.CASES, pool.map(lambda files: run_checks(self.module(**files)), self.CASES.values())))

    def test_many_moderate_tests_do_not_blame_the_last_one(self):
        result = self.results["many"]
        output = result["output"]
        self.assertTrue(output.startswith("tests timed out after 15s while running test_"), output)
        self.assertIn("No single test is slow", output)
        self.assertRegex(output, r"The slowest tests:\n- test_\d\d \(test_m\.T\): \d\.\d s")
        self.assertRegex(output, r"about 3 s before it stopped .*:\n  tests/test_m\.py:\d+ in test_")
        self.assertEqual(result["tests"][-1]["status"], "timeout")
        self.assertEqual(failing_set(result), failing_set({"output": "tests timed out after 15s while running test_99 (test_m.T.test_99); 2 test(s) had finished."}))

    def test_a_loop_on_import_names_its_line_and_no_test(self):
        output = self.results["import"]["output"]
        self.assertIn("No test was running", output)
        self.assertIn("engine/a.py:3 in <module>", output)
        self.assertNotIn("importlib", output)

    def test_errors_shown_in_a_status_do_not_push_the_report_out(self):
        output = self.results["status"]["output"]
        for part in ("tests timed out after 15s while running test_a", "Where the time was going", "test_a.py:9 in test_a"):
            self.assertIn(part, output)

    def test_an_app_that_hangs_is_not_blamed_on_the_tests(self):
        result = self.results["app"]
        self.assertFalse(result["passed"])
        self.assertEqual(self.statuses(result), {"test_a": "ok"})
        self.assertTrue(result["output"].startswith("The app cannot be opened: App.py did not finish loading within 15 s"), result["output"])
        self.assertIn("App.py:5 in <module>", result["output"])
        self.assertIn("The 1 test(s) themselves ran without a failure", result["output"])
        self.assertEqual(failing_names(result), (set(), set()))
        self.assertEqual(reports.classify_failure(result["output"]), "timeout")

    def test_a_page_that_hangs_is_named(self):
        self.assertIn("The app cannot be opened: flask_app.py did not finish loading", self.results["page"]["output"])

    def test_a_page_that_starts_itself_when_imported_still_passes(self):
        """`python3 flask_app.py` works without the usual guard; only the platform's check waited for the server to end."""
        opened = opens(self.module(App=APP, flask_app=PAGE + "app.run(port=0)\n"))
        self.assertTrue(opened["passed"], opened["output"])


class ReadResults(Module):
    def test_a_progress_counter_does_not_hide_a_passing_test(self):
        module = self.module(tests__test_p="import sys\n" + CASE + "    def test_p(self):\n        print('training 100%', end='', file=sys.stderr)\n    def test_q(self):\n        pass\n")
        result = run_checks(module)
        self.assertEqual((result["passed"], self.statuses(result)), (True, {"test_p": "ok", "test_q": "ok"}))

    def test_the_tests_of_a_skipped_or_broken_class_are_named(self):
        for error, status, passed in (("unittest.SkipTest('no data')", "skipped", True), ("ValueError('no data')", "ERROR", False)):
            module = self.module(tests__test_s=CASE + f"    @classmethod\n    def setUpClass(cls):\n        raise {error}\n    def test_ac1(self):\n        self.fail()\n"
                                 "class U(unittest.TestCase):\n    def test_u(self):\n        pass\n")
            result = run_checks(module)
            self.assertEqual((result["passed"], self.statuses(result)), (passed, {"test_ac1": status, "test_u": "ok"}))
            self.assertIn("no data", next(t["error"] for t in result["tests"] if t["name"] == "test_ac1"))

    def test_every_kind_of_result(self):
        module = self.module(tests__test_k=CASE + "    def test_sub(self):\n        for i in range(3):\n            with self.subTest(i=i):\n                self.assertLess(i, 1)\n"
                             "    def test_err(self):\n        {}['fit']\n    def test_skip(self):\n        self.skipTest('later')\n"
                             "    @unittest.expectedFailure\n    def test_known(self):\n        self.fail()\n    def test_doc(self):\n        '''AC1: it is close.'''\n")
        result = run_checks(module)
        self.assertEqual(self.statuses(result), {"test_sub": "FAIL", "test_err": "ERROR", "test_skip": "skipped", "test_known": "expected failure", "test_doc": "ok"})
        by_name = {t["name"]: t for t in result["tests"]}
        self.assertEqual((by_name["test_doc"]["doc"], by_name["test_doc"]["where"]), ("AC1: it is close.", "test_k.T"))
        self.assertEqual(by_name["test_err"]["error"], "KeyError: 'fit'")
        self.assertIsInstance(by_name["test_doc"]["seconds"], float)

    def test_a_crash_says_so_and_where(self):
        # On a Mac a real crash puts "Python quit unexpectedly" on the screen at every run of the tests, so there Python only says the same and ends.
        ends = '(sys.stderr.write("Fatal Python error: Segmentation fault\\n\\n"), sys.stderr.flush(), faulthandler.dump_traceback(), os._exit(3))'
        module = self.module(engine=f"import faulthandler, os, sys\ndef solve():\n    faulthandler._sigsegv() if sys.platform != 'darwin' else {ends}\n",
                             tests__test_c="import engine\n" + CASE + "    def test_a(self):\n        pass\n    def test_s(self):\n        engine.solve()\n")
        result = run_checks(module)
        self.assertFalse(result["passed"])
        self.assertRegex(result["output"], r"^Python crashed \(a .*\) while running test_s \(test_c\.T\.test_s\); 1 test\(s\) had finished")
        self.assertIn("engine.py:3 in solve", result["output"])
        self.assertEqual(self.statuses(result), {"test_a": "ok", "test_s": "ERROR"})

    def test_a_crash_with_a_plain_exit_code_is_a_crash(self):
        """Windows ends a Python that reports a fatal error with exit code 3 (GitHub, 2026-12-28)."""
        said = check_results._stopped_report(3, [], "test_s (test_c.T.test_s) ... Fatal Python error: Segmentation fault\n\nCurrent thread")
        self.assertIn("Python crashed (a fatal error: Segmentation fault) before the first test", said)
        self.assertIn("Python ended early (exit code 3)", check_results._stopped_report(3, [], "bye"))

    def test_a_process_that_ends_itself_is_no_pass(self):
        result = run_checks(self.module(tests__test_e="import os\n" + CASE + "    def test_e(self):\n        os._exit(0)\n"))
        self.assertFalse(result["passed"])
        self.assertIn("Python ended early (exit code 0) while running test_e", result["output"])

    def test_named_tests_run_with_the_same_names(self):
        module = self.module(tests__test_a=CASE + "    def test_a(self):\n        pass\n    def test_b(self):\n        self.fail('x')\n")
        self.assertEqual(self.statuses(run_checks(module, ["test_a.T.test_a"])), {"test_a": "ok"})
        self.assertFalse(run_checks(module, ["test_a.T.test_gone"])["passed"])


class ComesAndGoes(Module):
    def test_a_test_that_another_one_breaks_passes_alone(self):
        module = self.module(tests__test_o="seen = []\n" + CASE + "    def test_a(self):\n        seen.append(1)\n    def test_b(self):\n        self.assertEqual(seen, [])\n"
                             "    def test_c(self):\n        self.assertEqual(1, 2)\n")
        result = run_checks(module)
        self.assertEqual(rerun_alone(module, result["tests"]), ["test_b"])
        self.assertEqual(rerun_alone(module, [t for t in result["tests"] if t["status"] == "ok"]), [])


class PlotColumns(Module):
    def test_the_line_and_the_test_are_named(self):
        module = self.module(tabs__fit_tab="def update(source):\n    source.data['x'] = [1, 2, 3]\n",
                             tests__test_u="from bokeh.models import ColumnDataSource\nfrom tabs.fit_tab import update\n" + CASE
                             + "    def test_fit(self):\n        update(ColumnDataSource(data=dict(x=[1], y=[1])))\n")
        output = run_checks(module)["output"]
        self.assertIn("('x', 3), ('y', 1), set at tabs/fit_tab.py:2 in update: `source.data['x'] = [1, 2, 3]`, while test_fit (test_u.T) ran", output)

    def test_the_same_fault_in_the_entry_is_seen(self):
        module = self.module(tests__test_a=CASE + "    def test_a(self):\n        pass\n", App="from bokeh.io import curdoc\nfrom bokeh.models import ColumnDataSource\n"
                             "from bokeh.plotting import figure\ns = ColumnDataSource(data=dict(x=[1, 2, 3], y=[1, 2]))\np = figure()\np.line('x', 'y', source=s)\ncurdoc().add_root(p)\n")
        result = run_checks(module)
        self.assertFalse(result["passed"])
        self.assertIn("App.py:4", result["output"])
        self.assertTrue(opens(module)["passed"], "it opens, so there is something to hand over")


CONTROLS = """from bokeh.io import curdoc
from bokeh.layouts import column
from bokeh.models import Button, CheckboxGroup, FileInput, RadioButtonGroup, RangeSlider, Select, Slider, Spinner, Switch
seen = []
def say(name):
    def callback(attr, old, new):
        seen.append((name, attr, new))
        print("SEEN", name, attr, new)
        {body}
    return callback
def press():
    pass
amp = Slider(title="Amplitude", start=0, end=1, step=0.1, value=1)
many = Slider(title="Count", start=1, end=9, step=1, value=1)
many.on_change("value_throttled", say("many"))
span = RangeSlider(title="Span", start=0, end=4, step=1, value=(1, 2))
kind = Select(title="Kind", value="a", options=["a", ("b", "B")])
mode = RadioButtonGroup(labels=["x", "y"], active=0)
off = Slider(title="Off", start=0, end=1, step=1, value=0, disabled=True)
gone = column(Slider(title="Hidden", start=0, end=1, step=1, value=0), visible=False)
gone.children[0].on_change("value", say("hidden"))
for w, attr in ((amp, "value"), (span, "value"), (kind, "value"), (mode, "active"), (off, "value")):
    w.on_change(attr, say(w.name or type(w).__name__ + str(getattr(w, "title", ""))))
b = Button(label="Run"); b.on_click(press)
curdoc().add_root(column(amp, many, span, kind, mode, off, gone, b, FileInput()))
"""


class Controls(Module):
    def app(self, body: str) -> Path:
        return self.module(tests__test_a=CASE + "    def test_a(self):\n        pass\n", App=CONTROLS.replace("{body}", body))

    def test_controls_that_work_pass_and_go_back(self):
        module = self.app("import pathlib; pathlib.Path('seen.txt').write_text(repr(seen))")
        self.assertTrue(run_checks(module)["passed"])
        seen = (module / "seen.txt").read_text()
        for part in ("('SliderAmplitude', 'value', 0.9), ('SliderAmplitude', 'value', 1)", "('many', 'value_throttled', 2)", "'b'), ('SelectKind', 'value', 'a')",
                     "('RangeSliderSpan', 'value', (1, 1))", "'active', 1)"):
            self.assertIn(part, seen)
        for left_alone in ("Off", "hidden"):
            self.assertNotIn(left_alone, seen)

    def test_a_control_that_raises_fails_the_checks_but_the_app_opens(self):
        module = self.app("if name in ('SliderAmplitude', 'SelectKind'): raise ValueError('no model yet')")
        result = run_checks(module)
        self.assertFalse(result["passed"])
        self.assertIn("- Slider 'Amplitude' set to 0.9: ValueError: no model yet (App.py, line 9, in callback:", result["output"])
        self.assertIn("- Select 'Kind' set to 'b'", result["output"])
        self.assertNotIn("RadioButtonGroup", result["output"])
        opened = opens(module)
        self.assertTrue(opened["passed"])
        self.assertIn("Amplitude", opened["faults"])

    def test_a_slow_callback_or_a_thread_it_starts_never_fails_it(self):
        bodies = ("import time; time.sleep(100)", "import threading, time; threading.Thread(target=time.sleep, args=(100,)).start()")
        started = time.monotonic()
        with ThreadPoolExecutor() as pool:
            self.assertEqual([r["passed"] for r in pool.map(lambda body: opens(self.app(body)), bodies)], [True, True])
        self.assertLess(time.monotonic() - started, 90)


class TabToTab(Module):
    APP = """from bokeh.io import curdoc
from bokeh.models import Button, Div, TabPanel, Tabs
storage = {}
train, show = Button(label="Train"), Div(text="")
train.on_click(lambda: storage.update(run=TRAINED))
def opened(attr, old, new):
    if new == 1:
        show.text = str(storage.get("run", {"frame": 1})["frame"])
tabs = Tabs(tabs=[TabPanel(child=train, title="Train forest"), TabPanel(child=show, title="Predict")])
tabs.on_change("active", opened)
curdoc().add_root(tabs)
"""

    def result(self, trained):
        return run_checks(self.module(tests__test_a=CASE + "    def test_a(self):\n        pass\n", App=self.APP.replace("TRAINED", trained)))

    def test_a_tab_that_breaks_after_another_tabs_button_is_found(self):
        """Live, 2026-12-29: Predict worked when opened alone and crashed for everybody who had trained first; 44 tests and two reviews passed it."""
        said = self.result("{'fit': 1}")
        self.assertFalse(said["passed"])
        self.assertRegex(said["output"], r"- Tab 'Predict', opened after 'Train' in the tab 'Train forest': KeyError: 'frame' \(App\.py, line \d+, in opened: show\.text")
        self.assertTrue(self.result("{'frame': 2}")["passed"])

    def test_a_button_that_raises_is_found_and_a_slow_one_is_not_waited_for(self):
        self.assertIn("- Button 'Train' in the tab 'Train forest': ZeroDivisionError", self.result("1 / 0")["output"])
        started = time.monotonic()
        self.assertTrue(self.result("__import__('time').sleep(100)")["passed"])
        self.assertLess(time.monotonic() - started, 60)


class SlowToOpen(Module):
    SLOW = "import time\ntime.sleep(3)\n" + APP

    def test_an_app_that_needs_more_than_two_seconds_can_be_opened(self):
        module = self.module(App=self.SLOW)
        previews = PreviewManager(startup_timeout=45)
        self.addCleanup(previews.stop_all)
        info = previews.start("p", module, module.parent / "logs")
        self.assertEqual(info["state"], "running", info)

    def test_a_page_or_a_slider_that_computes_for_long_is_named(self):
        """Live, 2026-12-29: a tab trained 42 forests before the page was there (39 s) and again at every move of a slider, with all tests passing."""
        engine = "import time\ndef sweep(seconds):\n    end = time.process_time() + seconds\n    while time.process_time() < end:\n        sum(range(1000))\n"
        app = ("from bokeh.io import curdoc\nfrom bokeh.models import Slider\nfrom engine import sweep\nsweep({})\ns = Slider(title='Trees', start=1, end=9, value=2)\n"
               "s.on_change('value', lambda attr, old, new: {})\ncurdoc().add_root(s)\n")
        test = CASE + "    def test_a(self):\n        pass\n"
        with mock.patch.object(layout, "WORK_SECONDS", 2.0), mock.patch.object(layout.os, "getloadavg", lambda: (0.0, 0.0, 0.0), create=True):
            slow = run_checks(self.module(engine=engine, App=app.format("4", "None"), tests__test_a=test))["output"]
            stuck = run_checks(self.module(engine=engine, App=app.format("0", "sweep(1.5)"), tests__test_a=test))
            fine = run_checks(self.module(engine=engine, App=app.format("0.1", "sweep(0.05)"), tests__test_a=test))
            waits = run_checks(self.module(engine="import time\nsweep = time.sleep\n", App=app.format("3", "None"), tests__test_a=test))
        self.assertIn("takes too long to open: a page must be there within 2 s", slow)
        self.assertIn("Most of it goes to engine.py, line", slow)
        self.assertFalse(stuck["passed"])
        self.assertIn("Slider 'Trees' set to 3: the page stands still for more than", stuck["output"])
        self.assertTrue(fine["passed"], fine["output"])
        self.assertTrue(waits["passed"], waits["output"])  # a busy computer: the clock ran, the module did not compute

    def test_a_busy_computer_gets_more_time(self):
        with mock.patch.object(layout.os, "cpu_count", return_value=10):
            for load, seconds in ((2.0, 8.0), (20.0, 16.0), (90.0, 24.0)):
                with mock.patch.object(layout.os, "getloadavg", lambda: (load, load, load), create=True):
                    self.assertEqual(layout.work_seconds(), seconds)
            with mock.patch.object(layout.os, "getloadavg", side_effect=OSError, create=True):
                self.assertEqual(layout.work_seconds(), 8.0)

    def test_one_that_the_preview_would_give_up_on_fails_the_checks(self):
        module = self.module(App=self.SLOW, tests__test_a=CASE + "    def test_a(self):\n        pass\n")
        with mock.patch.object(layout, "OPEN_SECONDS", 2.0):
            result = run_checks(module)
        self.assertFalse(result["passed"])
        self.assertIn("takes too long to open: a page must be there within 2 s", result["output"])
        previews = PreviewManager(startup_timeout=2)
        self.addCleanup(previews.stop_all)
        info = previews.start("p", module, module.parent / "logs")
        self.assertEqual(info["state"], "failed")
        self.assertIn("compute the default result once, or only when a button is pressed", info["message"])


class FilesThatDoNotParse(unittest.TestCase):
    def test_they_are_sent_back_with_the_line(self):
        def errors(path, content):
            return artifacts.check_file_set({"files": [{"path": path, "content": content}], "notes": "n"})
        found = errors("engine/a.py", "def f():\nreturn 1\n")
        self.assertEqual(len(found), 1)
        self.assertIn("engine/a.py, line 2: Python cannot read this file (expected an indented block", found[0])
        self.assertEqual(len(errors("a.py", "x = 1\0")), 1)
        for path, content in (("a.py", "\ufeffx = 1\n"), ("a.py", "def f():\n    return 1\n"), ("templates/index.html", "def f(")):
            self.assertEqual(errors(path, content), [])


@unittest.skipUnless(visual.available(), "no browser on this computer")
class ButtonsInTheBrowser(Module):
    def test_more_than_four_are_pressed_and_skipped_ones_take_no_place(self):
        labels = ["Reset", "Download data", *(f"Run {i}" for i in range(1, 7))]
        module = self.module(App="from bokeh.io import curdoc\nfrom bokeh.layouts import column\nfrom bokeh.models import Button, Div\nd = Div()\n"
                             f"def press():\n    d.text += 'x'\nbuttons = [Button(label=l) for l in {labels!r}]\nfor b in buttons:\n    b.on_click(press)\ncurdoc().add_root(column(d, *buttons))\n")
        previews = PreviewManager()
        self.addCleanup(previews.stop_all)
        shots = visual.capture(previews.start("p", module, module.parent / "logs")["url"], module.parent / "shots", [""])
        self.assertEqual(shots.get("pressed"), {"": [f"Run {i}" for i in range(1, 7)]}, shots)

    WIDE = """from bokeh.io import curdoc
from bokeh.layouts import column, row
from bokeh.models import Div, TabPanel, Tabs
from bokeh.plotting import figure
from module_theme import THEME
p = figure(sizing_mode="stretch_width", height=200)
p.line([1, 2], [1, 2])
curdoc().theme = THEME
curdoc().add_root(Tabs(tabs=[TabPanel(title="Waves", child=row(column(Div(text="controls"), width=340), p, sizing_mode="stretch_width")),
                             TabPanel(title="Questions", child=row(column(Div(text="controls"), width=340), %s, sizing_mode="stretch_width"))]))
"""

    def layout(self, wide_box):
        from module_platform.design_kit import MODULE_THEME
        module = self.module(App=self.WIDE % wide_box, module_theme=MODULE_THEME)
        previews = PreviewManager()
        self.addCleanup(previews.stop_all)
        shots = visual.capture(previews.start("p", module, module.parent / "logs")["url"], module.parent / "shots", ["Waves"])
        return shots["layout"]

    def test_a_wide_text_in_one_tab_leaves_the_others_on_the_page(self):
        """Live Fourier module (2026-12-28): a 960 px text in the last tab pushed the plots of all the others off the page."""
        found = self.layout('Div(text="answer", width=960)')["Waves"]
        self.assertEqual([found[at]["past_right_edge"] for at in ("wide", "narrow")] + [found["past_right_edge"]], [0, 0, 0], found)

    def test_the_box_that_is_too_wide_is_named(self):
        found = self.layout('*[column(Div(text=str(i)), width=500) for i in range(4)]')["Waves"]
        self.assertEqual(found["narrow"]["too_wide"], ["Column of 500px in tab Questions"], found)
        self.assertEqual(found["narrow"]["past_right_edge"], 0, found)


if __name__ == "__main__":
    unittest.main()
