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

    def test_a_result_that_comes_later_is_a_question(self):
        said = self.opened("""
s = ColumnDataSource(dict(x=[], y=[])); p = figure(title="Slow", **NAMED); p.line("x", "y", source=s); doc = curdoc()
app(Fit=column(button("Fit", lambda: doc.add_next_tick_callback(lambda: s.update(data=dict(x=[1], y=[1])))), p))
""")
        self.assertEqual(said["faults"], "")
        self.assertIn("still being computed", said["look"][0])

    def test_what_the_checks_do_not_use_is_a_question(self):
        said = self.opened("""
def empty(title):
    s = ColumnDataSource(dict(x=[], y=[])); p = figure(title=title, **NAMED); p.line("x", "y", source=s); return p
runs = ColumnDataSource(dict(run=[1, 2])); runs.selected.on_change("indices", lambda attr, old, new: None)
app(Play=column(Toggle(label="Play"), empty("Ball")), Pick=column(MultiChoice(title="Runs", options=["a"]), empty("Compared")), Row=column(table(runs, "run"), empty("One run")))
""")
        self.assertEqual(said["faults"], "")
        for title in ("Ball", "Compared", "One run"):
            self.assertIn(f"'{title}' in the tab", said["look"][0])

    def test_the_order_of_the_buttons_and_a_plot_made_anew_are_no_fault(self):
        said = self.opened("""
runs, storage = ColumnDataSource(dict(run=[])), {}
keep = button("Keep this run", lambda: runs.data.update(run=[1]) if storage else None)
late = button("Save", lambda: saved.data.update(run=[1])); late.disabled = True; saved = ColumnDataSource(dict(run=[]))
def fit():
    storage["run"], late.disabled = 1, False
    p = figure(title="Result", **NAMED); p.line(x, x); place.children = [p]
place = column(figure(title="Result", **NAMED))
def fresh():
    p = figure(title="Fresh", **NAMED); p.line(x, x); return p
app(Fit=column(keep, late, button("Fit", fit), place, table(runs, "run"), table(saved, "run")), Two=column(figure(title="Loading", **NAMED)))
tabs = curdoc().roots[0]; tabs.on_change("active", lambda attr, old, new: tabs.tabs[1].update(child=fresh()) if new == 1 else None)
""")
        self.assertEqual((said["faults"], said["look"]), ("", []))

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
        shared = self.opened("""
a = figure(title="Fit", y_axis_label="y"); a.line(x, x); b = figure(title="Rest", x_range=a.x_range, **NAMED); b.line(x, x)
tree = figure(title="Tree"); tree.line(x, x); tree.xaxis.ticker = []; tree.yaxis.major_label_text_alpha = 0
app(Fit=column(a, b, tree))
""")
        self.assertEqual(shared["faults"], "")

    def test_a_plot_made_at_every_press_is_named_once_and_untitled_ones_apart(self):
        said = self.opened("""
place = column()
def draw():
    p = figure(title="Result"); p.line(x, x); place.children = [p]
draw()
app(Fit=column(button("Fit", draw), button("Again", draw), place), Two=column(*[figure(renderers=[GlyphRenderer(data_source=ColumnDataSource(dict(x=[1], y=[1])), glyph=Scatter())]) for _ in "ab"]))
""")
        self.assertEqual([line.split(":")[1].split(" in ")[0] for line in said["each"]], [" 'Result'", " 'untitled plot 1'", " 'untitled plot 2'"])

    def test_a_fixed_range_that_hides_points(self):
        body = """
p = figure(title="%s", y_range=(0, 1), **NAMED); p.%s([1, 2, 3], [.5, .6, %s]); app(Fit=p)
"""
        self.one(self.opened(body % ("Yield", "scatter", "1.9")), "hides data: 'Yield' in the tab 'Fit': 1 of 3 points, y from 0.5 to 1.9 on an axis from 0 to 1")
        self.assertEqual(self.opened(body % ("Yield", "scatter", "1"))["faults"], "")
        self.assertEqual(self.opened(body % ("Yield, zoomed in", "scatter", "1.9"))["faults"], "")
        line = self.opened(body % ("Tangent", "line", "1.9"))  # a curve that runs away is cut on purpose
        self.assertEqual(line["faults"], "")
        self.assertIn("leaves something out: 'Tangent'", line["look"][0])

    def test_a_range_that_is_set_later_or_moved_by_the_learner(self):
        said = self.opened("""
p = figure(title="Errors", **NAMED); p.scatter([1, 2], [-3, 4]); p.y_range.start = 0
bars = figure(title="Scores", y_range=(0, 1), **NAMED); bars.vbar(x=[1, 2], top=[.5, 1.7], width=.5)
app(Fit=column(Div(text="Use the wheel to zoom."), p, bars))
""")
        self.one(said, "'Errors' in the tab 'Fit': 1 of 2 points, y from -3 to 4 on an axis from 0;", "'Scores' in the tab 'Fit': 1 of 2 bars, y from 0.5 to 1.7")
        window = self.opened("""
p = figure(title="Signal", x_range=(0, 2), **NAMED); p.scatter(x, x)
until = Slider(title="Until", start=1, end=10, step=1, value=2); until.on_change("value", lambda attr, old, new: p.x_range.update(end=new))
app(Fit=column(until, p))
""")
        self.assertEqual(window["faults"], "")
        self.assertIn("'Signal'", window["look"][0])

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
p.scatter(x, x, color="#ff7f0e", size=9, legend_label="validation"); p.scatter(x, x, fill_color="#ff7f0e", line_color="black", size=9, legend_label="missed")
app(Fit=p)
""")
        self.assertEqual(quiet["faults"], "")

    def test_a_series_that_vanished_beside_others(self):
        body = """
log = figure(title="Error", y_axis_type="log", **NAMED); log.line(x, x + 1, color="red", legend_label="kept"); log.line(x, %s, legend_label="lost")
gaps = figure(title="Gaps", y_axis_type="log", **NAMED); gaps.line(x, x + 1); s = ColumnDataSource(dict(x=[], y=[])); gaps.line("x", "y", source=s, legend_label="every second")
kinds = figure(title="Kinds", **NAMED); kinds.line(x, x)
kinds.scatter("x", "y", color="kind", source=ColumnDataSource(dict(x=[1, 2], y=[1, 2], kind=%s)), legend_label="words")
kinds.scatter("x", "y", color=factor_cmap("kind", ["red", "blue"], ["0", "1"]), source=ColumnDataSource(dict(x=[1, 2], y=[1, 2], kind=%s)), legend_label="classes")
bars = figure(title="Bars", y_axis_type="log", **NAMED); t = ColumnDataSource(dict(x=[1, 2], low=[%s, 1], high=[3, 4])); bars.scatter([1, 2], [2, 3])
bars.add_layout(Whisker(base="x", lower="low", upper="high", source=t))
app(Fit=column(button("Fit", lambda: s.update(data=dict(x=[1, 2, 3, 4, 5], y=%s))), log, gaps, kinds, bars))
"""
        said = self.opened(body % ("0 * x", '["cat", "dog"]', "[0, 1]", "0", "[1, 0, 1, 0, 1]"))
        for name, plot, why in (("lost", "Error", "no place on a log axis"), ("every second", "Gaps", "joins neighbours only"), ("words", "Kinds", "no colours, such as 'cat'"),
                                ("classes", "Kinds", "all of it is grey"), ("1 of 2 error bars", "Bars", "end them above 0")):
            self.one(said, "not drawn as meant", name, f"'{plot}' in the tab 'Fit'", why)
        self.assertNotIn("'kept'", said["faults"])
        nameless = self.opened("p = figure(title='Loss', y_axis_type='log', **NAMED); p.line(x, x + 1); p.line(x, 0 * x); app(Fit=p)")
        self.one(nameless, "not drawn as meant", "'y' in 'Loss'")
        good = self.opened(body % ("np.where(x < 5, 0, x)", '["red", "blue"]', '["0", "1"]', ".5", "[1, 2, 1, 0, 1]"))
        self.assertEqual((good["faults"], good["look"]), ("", []))

    def test_a_line_whose_places_are_lists_is_not_drawn(self):
        """Live, 2026-12-29: pieces of a boundary went to `line`, Bokeh drew nothing and said nothing, and every test passed."""
        body = "p = figure(title='Margin', **NAMED); p.scatter(x, x); p.%s(source=ColumnDataSource(dict(a=%s, b=%s)), legend_label='boundary', **dict(%s)); app(Fit=p)"
        pieces = "[[1, 2], [2, 3]]"
        self.one(self.opened(body % ("line", pieces, pieces, "x='a', y='b'")), "not drawn as meant", "'boundary' in 'Margin'", "multi_line")
        self.assertEqual(self.opened(body % ("multi_line", pieces, pieces, "xs='a', ys='b'"))["faults"], "")

    def test_a_category_written_in_two_ways_is_grey(self):
        body = "p = figure(title='Classes', **NAMED); s = ColumnDataSource(dict(x=x, y=x, label=['-1', %s] * 25)); p.scatter('x', 'y', source=s, color=factor_cmap('label', ['red', 'blue', 'green'][:len(%s)], %s)); app(Fit=p)"
        self.one(self.opened(body % ("'1'", "['-1', '+1']", "['-1', '+1']")), "not drawn as meant", "those with '1' in the column 'label' are grey", "'+1' is in no row")
        for cell, factors in (("'+1'", "['-1', '+1']"), ("'-1'", "['-1', '+1']"), ("'other'", "['-1']")):  # both there; one absent; the rest left grey on purpose
            self.assertEqual(self.opened(body % (cell, factors, factors))["faults"], "")

    def test_a_colour_scale_that_does_not_reach_the_numbers(self):
        """Live, 2026-12-29: cells of a confusion matrix with 16 and 1778 people had one colour."""
        body = "from bokeh.transform import linear_cmap\np = figure(title='Matrix', x_range=['a', 'b'], y_range=['c', 'd'], **NAMED); p.rect('x', 'y', 1, 1, source=ColumnDataSource(dict(x=['a', 'a', 'b', 'b'], y=['c', 'd', 'c', 'd'], n=[0, 16, 188, 1778])), fill_color=linear_cmap('n', 'Blues256', 0, %s)); app(Fit=p)"
        self.one(self.opened(body % 1), "not drawn as meant", "'Matrix'", "get one colour")
        self.assertEqual(self.opened(body % 1778)["faults"], "")

    def test_two_formulas_that_run_together(self):
        body = "app(Fit=column(Div(text=r'%s'), Div(text='text')))"
        self.one(self.opened(body % "<p>$$s = 2$$ $$p = 3$$</p>"), "one formula stands right after another")
        for fine in ("<p>$$s = 2$$</p><p>$$p = 3$$</p>", "$$s = 2$$ and then $$p = 3$$", "$$s = 2$$", r"\\(a\\) and \\(b\\)"):
            self.assertEqual(self.opened(body % fine)["faults"], "", fine)

    def test_dots_a_line_leaves_no_room_and_a_fit_that_stops_early(self):
        body = "p = figure(title='Rates', **NAMED); d = np.linspace(0, 1, 12); p.scatter(d, d, legend_label='measured'); u = np.linspace(%s, 40); p.line(u, u, color='red', legend_label='fit'); app(Fit=p)"
        self.assertIn("a line goes on far beyond them", " ".join(self.opened(body % "0, 10")["look"]))
        self.assertIn("A fitted line ends before the dots do", " ".join(self.opened(body % "0, 0.6")["look"]))
        self.assertEqual(self.opened(body % "-0.1, 1.2")["look"], [])

    def test_groups_that_look_alike_are_a_question(self):
        body = "p = figure(title='Classes', **NAMED); s = ColumnDataSource(dict(x=x, y=x, label=['a', 'b'] * 25)); p.scatter('x', 'y', source=s, legend_label='points'%s); app(Fit=p)"
        self.assertIn("'points' has 2 kinds in its column 'label'", " ".join(self.opened(body % "")["look"]))
        self.assertEqual(self.opened(body % ", color=factor_cmap('label', ['red', 'blue'], ['a', 'b'])")["look"], [])

    def test_a_series_without_a_result_yet_or_shown_later_is_quiet(self):
        said = self.opened("""
p = figure(title="Fit", y_axis_type="log", **NAMED); p.line(x, x + 1); p.line(x, np.full(50, np.nan), color="red", legend_label="nothing yet")
s = ColumnDataSource(dict(x=[1, 2], y=[0, 0])); p.line("x", "y", source=s, legend_label="later")
app(Fit=column(button("Fit", lambda: s.update(data=dict(x=[1, 2], y=[1, 2]))), p))
""")
        self.assertEqual(said["faults"], "")
        waits = self.opened("""
p = figure(title="Loss", y_axis_type="log", **NAMED); p.line(x, x + 1); p.line(x, 0 * x, legend_label="your run"); app(Fit=column(TextInput(title="Your guess"), p))
""")
        self.assertEqual(waits["faults"], "")
        self.assertIn("Not drawn after the buttons of their tab: 'your run'", waits["look"][0])

    def test_what_a_learner_cannot_compare_is_a_question(self):
        """After the last button: a line that is still far from its points before "Fit" is the start of the lesson."""
        body = """
def plot(title): return figure(title=title, **NAMED)
growth = plot("Growth"); growth.scatter(x, x, color="#1f77b4", legend_label="data"); s = ColumnDataSource(dict(x=x, y=0 * x)); growth.line("x", "y", source=s, line_color="%s", legend_label="fit")
later = plot("Later"); later.scatter(x + %s, x, color="#1f77b4"); later.line(x[::-1], x[::-1], color="#c2185b", legend_label="simulated")
waves = plot("Waves"); waves.line(x, x, color="red", legend_label="wave 1"); waves.line(x, x, color="blue", line_dash="%s", legend_label="wave 2")
sizes = plot("Sizes"); sizes.line(x, x, color="red", legend_label="small"); sizes.line(x, %s * x, color="blue", legend_label="large")
spike = plot("Spike"); spike.scatter(x, np.where(x == 0, %s, x)); spike.line([0, 10], [3, 3]); spike.line(x, .1 + x * 1e-17)
app(Fit=column(button("Fit", lambda: s.update(data=dict(x=x, y=%s))), growth, later, waves, sizes, spike))
"""
        said = self.opened(body % ("#1f77b4", 21, "solid", 1000, 1000, "0 * x"))
        self.assertEqual(said["faults"], "")
        for part in ("is far from the dots beside it: 'fit' in 'Growth'", "none of the x values of the dots beside it: 'simulated' in 'Later'", "hides it: 'wave 1' and 'wave 2' in 'Waves'",
                     "'small' beside 'large' in 'Sizes'", "a few from 0.204 to 1e+03 in 'Spike'", "nearly one colour: 'fit' and 'data' in 'Growth'"):
            self.assertTrue(any(part in line for line in said["look"]), (part, said["look"]))
        self.assertEqual(self.opened(body % ("#c2185b", 1, "dashed", 5, 11, "x + .1"))["look"], [])

    def test_marks_along_an_axis_and_an_orbit_are_no_data_to_follow(self):
        said = self.opened("""
p = figure(title="Dependence", **NAMED); p.line(x, x + 5); p.scatter(x, 0 * x + .1, marker="dash")
orbit = figure(title="Orbit", **NAMED); a = np.linspace(0, 6.3, 50); orbit.line(np.cos(a), np.sin(a)); orbit.scatter(x + 5, x)
app(Look=column(p, orbit))
""")
        self.assertEqual(said["look"], [])

    def test_lines_that_follow_no_dots_and_colours_that_belong_together_are_no_question(self):
        said = self.opened("""
def plot(title, **more): return figure(title=title, **NAMED, **more)
limits = plot("Control chart"); limits.scatter(x, 10 + np.sin(x)); limits.line(x, 0 * x + 14, color="red", legend_label="upper limit of the model"); limits.line(0 * x + 11, x, color="black")
classes = plot("Classes", y_range=(-1, 11)); classes.scatter(x, x, color="#1f77b4"); classes.line(x, 400 * (x - 5), color="black", legend_label="decision boundary")
species = plot("Species"); species.scatter(x, x, color="green", legend_label="Hare data"); species.line(x, x, color="green", legend_label="Hare model"); species.line(x + 11, x, color="red", legend_label="forecast")
energy = plot("Energy"); energy.line(x, np.sin(x)); energy.line(x, 1 + 1e-4 * np.sin(x), color="red"); energy.line(x, np.cos(x), line_width=8, color="#dddddd"); energy.line(x, np.cos(x), color="green")
energy.line(x, x, line_dash="dashed", legend_label="pinned run"); energy.line(x, x, color="blue", legend_label="new run")
peak = plot("Spectrum"); peak.line(x, np.where(x == 0, 900, x))
app(Look=column(Div(text="The plot is zoomed."), limits, classes, species, energy, peak))
""")
        self.assertEqual([line for line in said["look"] if "fixed axis range" not in line], [])

    def test_a_table_that_is_hard_to_read(self):
        body = """
rows = ColumnDataSource({"#": [1, 2], "score": [%s, .5], "depth": ["3", %s]})
t = table(rows, "#", "score", "depth"); t.index_position = %s; app(Runs=t)
"""
        said = self.opened(body % ("0.00009848089381", "None", "0"))
        self.one(said, "hard to read", "two columns '#'", "index_position=None", "9.848089381e-05 in the column 'score' (`formatter=ScientificFormatter", "'(null)' in the column 'depth'")
        self.assertEqual(self.opened(body % ("245000.55", "'none'", "None"))["faults"], "")
        self.one(self.opened("app(Runs=table(ColumnDataSource(dict(score=np.array([.1, .2], dtype='float32'))), 'score'))"), "0.10000000149011612 in the column 'score'", "0.000")
        formatted = self.opened("""
t = table(ColumnDataSource(dict(score=[1 / 3, None])), "score"); t.columns[0].formatter = NumberFormatter(format="0.000")
ids = table(ColumnDataSource({"#": [1, 2], "id": [1234567891, 1234567892]}), "#", "id"); ids.index_header = "row"; app(Runs=column(t, ids))
""")
        self.assertEqual(formatted["faults"], "")

    def test_a_formula_shown_as_typed(self):
        body = r"""
note = Div(text=r"%s"); p = figure(title="Rate", x_axis_label=r"%s", y_axis_label="y"); p.line(x, x); app(Theory=column(note, p, table(ColumnDataSource(dict(law=[r"%s"])), "law")))
"""
        said = self.opened(body % (r"The slope is $\frac{dx}{dt}$.", r"\alpha (1/s)", r"\(\theta\)"))
        self.one(said, "as typed", r"\frac{dx}{dt}$. in a text of the tab 'Theory'", r"\alpha in an axis title of 'Rate'", r"\(\theta\) in the table 'law' in the tab 'Theory'")
        good = self.opened(body % (r"<p>\(\frac{dx}{dt}\) and $$\theta$$, <code>\alpha</code>, C:\Users\mei, data\raw\file.csv, $5</p>", r"\(\alpha\) (1/s)", r"\bcat\b"))
        self.assertEqual(good["faults"], "")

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
        self.one(said, "Button 'Fit' in the tab 'Fit': KeyError: 'Support_ID' (App.py, line", "and it only writes \"Training failed: 'Support_ID'\"")
        self.assertEqual(self.opened(body % ("raise ValueError('n must be positive')", "str(error)"))["faults"], "")
        self.assertEqual(self.opened(body % ("storage['run']", "'Train a forest first.'"))["faults"], "")
        self.assertEqual(self.opened(body % ("raise KeyError('no such substance')", "str(error)"))["faults"], "")
        foreseen = body.replace("except Exception", "except KeyError")
        self.assertEqual(self.opened(foreseen % ("storage['run']", "'There is no model yet.'"))["faults"], "")
        self.one(self.opened(foreseen % ("storage['run']", "f'Error: {error}'")), "KeyError: 'run'")

    def test_a_mistake_written_after_the_except_block(self):
        said = self.opened("""
status = Div(text="")
def fit():
    try: said = str(None.shape)
    except Exception as error: said = f"Failed: {error}"
    status.text = said
app(Fit=column(button("Fit", fit), status))
""")
        self.one(said, "Button 'Fit' in the tab 'Fit': the app only writes \"Failed: 'NoneType' object has no attribute 'shape'\"")

    def test_a_control_that_breaks_once_there_is_a_model(self):
        body = """
storage, note = {}, Div(text="")
depth = Slider(title="Depth", start=1, end=9, step=1, value=3)
depth.on_change("value", lambda attr, old, new: note.update(text=str(storage["model"]["%s"])) if storage else None)
clear = button("Reset", lambda: storage.clear())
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

    def test_an_older_fault_stays_one_when_lines_and_values_move(self):
        """Else the change is blamed for it: a paid hunt, and a good fix for the look undone."""
        before = {"passed": False, "output": "", "tests": [], "app": ["Slider 'n' set to 4: KeyError: 'a' (tabs/fit_tab.py, line 12, in draw: a)",
                                                                      "Data points outside the plot: 'Yield': 1 of 3 points, y from 0.5 to 1.9 on an axis from 0 to 1"]}
        after = {**before, "app": ["Slider 'n' set to 4: KeyError: 'a' (tabs/fit_tab.py, line 40, in draw: a)",
                                   "Data points outside the plot: 'Yield': 2 of 3 points, y from -0.52 to 1.87 on an axis from 0 to 1"]}
        self.assertEqual(failing_set(before), failing_set(after))
        self.assertTrue(ModuleBuilder._no_worse(after, ModuleBuilder._not_new(before)))
        self.assertTrue(all(p["before"] for p in delivery.open_points(set(), after, {}, None, set(failing_set(before)))))
        self.assertFalse(ModuleBuilder._no_worse({**after, "app": [*after["app"], "No axis title: 'New 2'"]}, ModuleBuilder._not_new(before)))

    def test_uneven_columns_are_not_hidden_by_an_older_fault(self):
        older = run_checks(self.module(tests__test_a=PASSES, App=self.APP))
        uneven = run_checks(self.module(tests__test_a=PASSES, App=self.APP + "s = ColumnDataSource(dict(x=[1], y=[1])); s.data['x'] = [1, 2]\n"))
        self.assertFalse(ModuleBuilder._no_worse(uneven, ModuleBuilder._not_new(older)), uneven["output"])
        with mock.patch.object(team, "opens", return_value={"passed": True}):
            self.assertEqual(team.TeamService._failing(Path("nowhere"), uneven), {team.NOT_RUNNING})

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
long = [f"catalyst number {n} of the table" for n in range(12)]
def names_on(title, turned, long=long):
    p = figure(title=title, x_range=long, height=300, sizing_mode="stretch_width", x_axis_label="catalyst", y_axis_label="yield"); p.vbar(x=long, top=1, width=.8)
    p.xaxis.major_label_orientation = turned
    return p
good.children += [names_on("Turned", .9), names_on("Between", "horizontal", ["a", "b", "c", "a catalyst with a very long name", "d", "e", "f", "g"])]; poor.children.append(names_on("Smear", "horizontal"))
half = row(plot("Data"), figure(title="Result", height=300, sizing_mode="stretch_width", **NAMED), sizing_mode="stretch_width")
half.children.append(figure(title="Comes with the result", visible=False, **NAMED))
app(Good=good, Poor=poor, Half=half)
"""

    def test_covered_points_cut_texts_and_an_empty_main_plot(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            module = Path(folder) / "App"
            module.mkdir()
            (module / "App.py").write_text(self.APP, encoding="utf-8")
            (module / "module_theme.py").write_text(design_kit.MODULE_THEME, encoding="utf-8")
            previews = PreviewManager()
            self.addCleanup(previews.stop_all)
            measured = visual.capture(previews.start("p", module, Path(folder) / "logs")["url"], Path(folder) / "shots", ["Good", "Poor", "Half"])["layout"]
        problems = visual.layout_problems(measured)
        self.assertEqual({p["where"] for p in problems}, {"tab Poor"}, problems)
        text = " ".join(p["problem"] for p in problems)
        for part in ("The legend covers what it explains (Covered: ", "do not fit: Fit the model to the data; absolute error in percent", "main plot empty ('Later')",
                     "printed over each other (Smear: 12 names along x"):
            self.assertIn(part, text)
        self.assertFalse(visual.layout_problems(measured, leave=("empty", "dots", "text", "legend", "names")))
        self.assertIn("tab Good: still without data after the buttons: Small.", " ".join(visual.layout_questions(measured)))
        self.assertEqual((measured["Good"]["figures"], measured["Half"]["figures"]), (4, 3))


class PlannedPlots(unittest.TestCase):
    def test_a_tab_with_fewer_plots_than_planned_is_a_question(self):
        """The core result of a feature was missing from its tab until somebody looked (inclusion probabilities)."""
        plot = lambda kind, asks: {"id": "p", "kind": kind, "question_answered": asks}
        ui = {"tabs": [{"title": "Fit", "plots": [plot("line", "Does it fit?"), plot("bar", "Which terms are included?"), plot("summary table", "How good is it?")]}]}
        said = visual.layout_questions({"Fit": {"figures": 1}}, ui)
        self.assertEqual(len(said), 1)
        self.assertIn("tab Fit: 2 plots are planned and it has 1. Planned: Does it fit?; Which terms are included?", said[0])
        for measured in ({"Fit": {"figures": 2}}, {"Fit": {}}, {"Another": {"figures": 0}}):
            self.assertEqual(visual.layout_questions(measured, ui), [])


if __name__ == "__main__":
    unittest.main()
