"""What a learner sees of a module's plots and tables, checked by code: faults that builds delivered although every test passed (2026-12-29).

Real subprocesses and a real browser, no model calls. Each fault has a module that has it and one like it that must stay quiet."""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from module_platform import delivery, design_kit, layout, team, visual
from module_platform.build import ModuleBuilder
from module_platform.check_results import failing_set, opens, run_checks
from module_platform.preview import PreviewManager
from test_checks_fixes import CASE, Module

HEAD = """from bokeh.io import curdoc
from bokeh.layouts import column, row
from bokeh.models import *
from bokeh.plotting import figure
from bokeh.transform import factor_cmap
import numpy as np
x = np.linspace(0, 10, 50)
NAMED = dict(x_axis_label="time (s)", y_axis_label="height (m)")
def button(label, do):
    b = Button(label=label, width=80); b.on_click(do); return b
def table(source, *names):
    return DataTable(source=source, columns=[TableColumn(field=n, title=n) for n in names])
def app(**tabs):
    curdoc().add_root(Tabs(tabs=[TabPanel(title=title, child=child) for title, child in tabs.items()]))
"""
PASSES = CASE + "    def test_a(self):\n        pass\n"


class Drawn(Module):
    def opened(self, body: str) -> dict:
        return opens(self.module(App=HEAD + body))

    def one(self, result: dict, *parts: str) -> None:
        """One line of the faults has all the parts, and the app still opens."""
        self.assertTrue(result["passed"], result["output"])
        self.assertTrue(any(all(part in line for part in parts) for line in result["faults"].splitlines()), result["faults"])

    def test_a_plot_that_stays_empty(self):
        said = self.opened("""
s = ColumnDataSource(dict(x=[], y=[])); empty = figure(title="Never", **NAMED); empty.line("x", "y", source=s)
bare = figure(title="Bare", **NAMED)
zeros = figure(title="Zeros", y_axis_type="log", **NAMED); zeros.scatter([1, 2], [0, 0])
names = figure(title="Names", **NAMED); names.scatter("x", "y", color="kind", source=ColumnDataSource(dict(x=[1], y=[1], kind=["cat"])))
app(Fit=column(button("Fit", lambda: None), empty, bare, zeros, names))
""")
        for title in ("Never", "Bare", "Zeros", "Names"):
            self.one(said, "show only their axes after every button", f"'{title}' in the tab 'Fit'")
        self.assertIn("Only axes, no data: 'Never' in the tab 'Fit'", said["each"])

    def test_plots_that_fill_or_draw_without_data_are_quiet(self):
        said = self.opened("""
s = ColumnDataSource(dict(x=[], y=[])); late = figure(title="Late", **NAMED); late.line("x", "y", source=s)
def fit(): s.data = dict(x=[1, 2], y=[1, 2])
other = ColumnDataSource(dict(x=[], y=[])); set_first = figure(title="With another setting", **NAMED); set_first.line("x", "y", source=other)
kind = Select(title="Kind", value="a", options=["a", "b"])
def show(): other.data = dict(x=[1, 2], y=[1, 2]) if kind.value == "b" else dict(x=[], y=[])
kind.on_change("value", lambda attr, old, new: show())
arrows = figure(title="Forces", **NAMED); arrows.add_layout(Label(x=1, y=1, text="F"))
names = figure(title="Names", **NAMED); names.scatter("x", "y", color="kind", source=ColumnDataSource(dict(x=[1], y=[1], kind=["red"])))
app(Data=column(button("Fit", fit), kind, set_first), Later=column(late, arrows, names))
""")
        self.assertEqual((said["faults"], said["look"]), ("", []))

    def test_what_waits_for_the_learner_is_a_question(self):
        said = self.opened("""
s = ColumnDataSource(dict(x=[], y=[])); p = figure(title="Guess", **NAMED); p.line("x", "y", source=s)
note = Div(text="")
app(Predict=column(button("Run", lambda: note.update(text="Lock your guess first, then run.")), note, p))
""")
        self.assertEqual(said["faults"], "")
        self.assertIn("'Guess' in the tab 'Predict', which waits for the learner, who reads: \"Lock your guess first, then run.\"", said["look"][0])

    def test_a_table_without_rows(self):
        body = """
rows = ColumnDataSource(dict(run=[]))
note = Div(text="")
def fit():
    rows.data = dict(run=%s)
    note.text = "The held-out check needs the random split. Choose it above."
app(Runs=column(button("Fit", fit), note, table(rows, "run")))
"""
        self.one(self.opened(body % "[]"), "only their headers after every button", "'run' in the tab 'Runs'")
        self.assertEqual(self.opened(body % "[1]")["faults"], "")

    def test_flat_lines_are_a_question_for_the_designer(self):
        body = """
p = figure(title="Growth", **NAMED); p.line(x, 0 * x + 1); p.line(x, %s); app(Grow=column(button("Run", lambda: None), p))
"""
        flat = self.opened(body % "0 * x + 2")
        self.assertEqual(flat["faults"], "")
        self.assertIn("Every line is flat with the default settings: 'Growth' in the tab 'Grow'", flat["look"][0])
        self.assertEqual(self.opened(body % "x")["look"], [])  # beside a line that moves, a flat one is a reference

    def test_axes_without_titles(self):
        said = self.opened("""
p = figure(title="Loss", x_axis_label="epoch"); p.line(x, x)
app(Train=p, Test=column(figure(title="Spectrum")))
""")
        self.one(said, "These axes have no title: 'Loss' in the tab 'Train': y.", "y_axis_label=")
        quiet = self.opened("""
names = figure(title="Counts", x_range=["a", "b"], y_axis_label="count"); names.vbar(x=["a", "b"], top=[1, 2])
board = figure(title="Board"); board.rect(x=[1, 2], y=[1, 2], width=1, height=1)
off = figure(title="Drawing"); off.line(x, x); off.axis.visible = False
late = figure(title="Late"); s = ColumnDataSource(dict(x=[], y=[])); late.line("x", "y", source=s)
def fit(): late.xaxis.axis_label, late.yaxis.axis_label, s.data = "x1", "x2", dict(x=[1], y=[1])
app(Data=column(button("Fit", fit), names, board, off, late))
""")
        self.assertEqual(quiet["faults"], "")

    def test_a_fixed_range_that_hides_points(self):
        body = """
p = figure(title="%s", y_range=(0, 1), **NAMED); p.%s([1, 2, 3], [.5, .6, %s]); app(Fit=p)
"""
        self.one(self.opened(body % ("Yield", "scatter", "1.9")), "hides data points: 'Yield' in the tab 'Fit': 1 of 3 points, y from 0.5 to 1.9 on an axis from 0 to 1")
        self.assertEqual(self.opened(body % ("Yield", "scatter", "1"))["faults"], "")
        self.assertEqual(self.opened(body % ("Yield, zoomed in", "scatter", "1.9"))["faults"], "")
        line = self.opened(body % ("Tangent", "line", "1.9"))  # a curve that runs away is cut on purpose
        self.assertEqual(line["faults"], "")
        self.assertIn("cuts a line: 'Tangent'", line["look"][0])

    def test_two_series_in_nearly_one_colour(self):
        said = self.opened("""
p = figure(title="Fit", **NAMED); p.line(x, x, color="#1f77b4", legend_label="truth"); p.line(x, x + 1, color="#2077b0", legend_label="model")
app(Fit=p)
""")
        self.one(said, "Two series of one plot look the same: 'truth' and 'model' in 'Fit' in the tab 'Fit'", "a colour of its own")
        quiet = self.opened("""
p = figure(title="Fit", **NAMED)
p.line(x, x, color="#1f77b4", legend_label="model"); p.line(x, x + 1, color="#1f77b4", line_dash="dashed", legend_label="truth")
p.line(x, x + 2, color="#888888", legend_label="plus 2 sd"); p.line(x, x - 2, color="#888888", legend_label="minus 2 sd")
p.line(x, x + 3, color="#c2185b", line_width=3, legend_label="chosen"); p.line(x, x + 4, color="#c2185b", legend_label="the others")
p.scatter(x, x, color="#1f77b4", size=9, legend_label="training"); p.scatter(x, x, fill_color=None, line_color="#1f77b4", size=9, legend_label="wrong ones")
p.scatter(x, x, color="#ff7f0e", size=9, legend_label="validation")
app(Fit=p)
""")
        self.assertEqual(quiet["faults"], "")

    def test_a_mistake_that_only_a_status_text_tells(self):
        body = """
status, storage = Div(text=""), {}
def fit():
    try:
        %s
    except Exception as error:
        status.text = %s
app(Fit=column(button("Fit", fit), status))
"""
        said = self.opened(body % ("storage['Support_ID']", "f'<b>Training failed: {error}</b>'"))
        self.one(said, "Button 'Fit' in the tab 'Fit': the app catches a KeyError: 'Support_ID' (App.py, line", "and only writes \"Training failed: 'Support_ID'\"")
        self.assertEqual(self.opened(body % ("raise ValueError('n must be positive')", "str(error)"))["faults"], "")
        self.assertEqual(self.opened(body % ("storage['run']", "'Train a forest first.'"))["faults"], "")

    def test_a_control_that_breaks_once_there_is_a_model(self):
        body = """
storage, note = {}, Div(text="")
depth = Slider(title="Depth", start=1, end=9, step=1, value=3)
depth.on_change("value", lambda attr, old, new: note.update(text=str(storage["model"]["%s"])) if storage else None)
clear = button("Reset", storage.clear)
app(Train=column(button("Train", lambda: storage.update(model=dict(depth=1))), clear), Look=column(depth, note))
"""
        self.one(self.opened(body % "depht"), "Slider 'Depth' set to 4, after the buttons were pressed: KeyError: 'depht'")
        self.assertEqual(self.opened(body % "depth")["faults"], "")

    def test_the_defaults_are_back_after_the_controls_were_tried(self):
        """k-means, 2026-12-29: x moved y on, so the buttons were pressed with settings nobody had chosen, and two good plots stayed empty."""
        said = self.opened("""
s = ColumnDataSource(dict(x=[], y=[])); p = figure(title="Steps", **NAMED); p.line("x", "y", source=s)
a, b = Select(title="x", value="1", options=["1", "2"]), Select(title="y", value="2", options=["1", "2"])
a.on_change("value", lambda attr, old, new: b.update(value="1") if new == b.value else None)
def run(): s.data = dict(x=[1, 2], y=[1, 2]) if (a.value, b.value) == ("1", "2") else dict(x=[], y=[])
app(Step=column(a, b, button("Run", run), p))
""")
        self.assertEqual(said["faults"], "")


class HandedOver(Module):
    """A fault of what is drawn is repaired, and never keeps a module from the person or the team."""

    APP = HEAD + 'p = figure(title="Loss"); p.line(x, x); q = figure(title="Error"); q.line(x, x); app(Train=column(p, q))\n'

    def test_each_place_is_an_open_point_and_older_ones_are_told_apart(self):
        result = run_checks(self.module(tests__test_a=PASSES, App=self.APP))
        self.assertFalse(result["passed"])
        self.assertEqual(sorted(result["app"]), ["No axis title: 'Error' in the tab 'Train': x and y", "No axis title: 'Loss' in the tab 'Train': x and y"])
        self.assertEqual(failing_set(result), frozenset(result["app"]))
        points = delivery.open_points(set(), result, {}, None, {result["app"][0]})
        self.assertEqual([(p["says"], p["before"]) for p in points], [(result["app"][0], True), (result["app"][1], False)])
        builder = SimpleNamespace(_failed_before=lambda run: set(), _faults_before=lambda run: set(result["app"]))
        self.assertTrue(ModuleBuilder._only_old_failures(builder, "run", {**result, "app": result["app"][:1]}))
        self.assertFalse(ModuleBuilder._only_old_failures(builder, "run", {**result, "app": ["No axis title: 'New'"]}))
        self.assertTrue(ModuleBuilder._no_worse(result, ModuleBuilder._not_new(result)))  # a fix for the look is not undone for them

    def test_it_can_be_shared(self):
        said = lambda output: team.TeamService._failing(Path("nowhere"), {"passed": False, "output": output, "tests": [{"name": "test_a", "where": "T", "status": "ok"}]})
        with mock.patch.object(team, "opens", return_value={"passed": True}):
            self.assertEqual(said(f"{layout.DRAWN_FAIL}\n- These axes"), set())
            self.assertEqual(said(f"{layout.CONTROLS_FAIL}\n- Slider\n{layout.DRAWN_FAIL}\n- These axes"), {team.NOT_WORKING})


@unittest.skipUnless(visual.available(), "no browser on this computer")
class InTheBrowser(unittest.TestCase):
    APP = HEAD + """from module_theme import THEME
curdoc().theme = THEME
def plot(title, where=None, y=x, **kw):
    p = figure(title=title, height=300, sizing_mode="stretch_width", **NAMED); p.scatter(x, y, size=8, **kw)
    if where: p.legend.location = where
    return p
note = Div(text="")
def buttons(label): return row(*[button(text, lambda: note.update(text=note.text + ".")) for text in (label, "Reset")], width=160)
def names(title): return DataTable(source=ColumnDataSource(dict(a=[1])), columns=[TableColumn(field="a", title=title, width=60)], width=90, height=80, autosize_mode="none")
wait = figure(title="Later", height=500, sizing_mode="stretch_width", **NAMED); wait.line([], [])
small = figure(title="Small", height=200, sizing_mode="stretch_width", **NAMED); small.line([], [])
poor = column(plot("Covered", "top_right", legend_label="a"), buttons("Fit the model to the data"), names("absolute error in percent"), wait, note, sizing_mode="stretch_width")
good = column(plot("Free corner", "top_left", legend_label="a"), buttons("Fit"), names("error"), small, sizing_mode="stretch_width")
app(Good=good, Poor=poor)
"""

    def test_covered_points_cut_texts_and_an_empty_main_plot(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            module = Path(folder) / "App"
            module.mkdir()
            (module / "App.py").write_text(self.APP, encoding="utf-8")
            (module / "module_theme.py").write_text(design_kit.MODULE_THEME, encoding="utf-8")
            previews = PreviewManager()
            self.addCleanup(previews.stop_all)
            measured = visual.capture(previews.start("p", module, Path(folder) / "logs")["url"], Path(folder) / "shots", ["Good", "Poor"])["layout"]
        problems = visual.layout_problems(measured)
        self.assertEqual({p["where"] for p in problems}, {"tab Poor"}, problems)
        text = " ".join(p["problem"] for p in problems)
        for part in ("The legend covers what it explains (Covered: ", "do not fit: Fit the model to the data; absolute error in percent", "main plot empty ('Later')"):
            self.assertIn(part, text)
        self.assertFalse(visual.layout_problems(measured, leave=("empty", "dots", "text", "legend")))
        self.assertIn("tab Good: still without data after the buttons: Small.", " ".join(visual.layout_questions(measured)))


if __name__ == "__main__":
    unittest.main()
