"""What a module's controls, buttons and uploads do, tried by the load check: faults that builds delivered although every test passed (2026-12-29).

Real subprocesses, no model calls. Each fault has a module that has it and one like it that must stay quiet."""

import unittest

from module_platform import layout
from module_platform.check_results import opens
from test_checks_fixes import Module
from test_what_is_drawn import HEAD

CONTROLS = HEAD + """
def slider(title, **kw): return Slider(title=title, start=1, end=9, step=1, value=3, **kw)
def line():
    s = ColumnDataSource(dict(x=x, y=x)); p = figure(title="Result", **NAMED); p.line("x", "y", source=s); return s, p
"""


class Tried(Module):
    def opened(self, body: str, data: str = "") -> dict:
        module = self.module(App=CONTROLS + body)
        if data:
            (module / "data").mkdir()
            (module / "data/runs.csv").write_text(data, encoding="utf-8")
        said = opens(module)
        self.assertTrue(said["passed"], said["output"])
        return said

    def quiet(self, *args) -> None:
        said = self.opened(*args)
        self.assertEqual((said["faults"], said["look"]), ("", []))

    def test_a_button_of_an_app_without_tabs(self):
        body = 'note = Div(text="ready")\ncurdoc().add_root(column(button("Fit", lambda: note.update(text=str({"slope": 1}["%s"]))), note))\n'
        self.assertIn("Button 'Fit': KeyError: 'slop' (App.py, line", self.opened(body % "slop")["faults"])
        self.quiet(body % "slope")

    def test_a_choice_that_fails_only_when_its_button_is_pressed(self):
        """A run with three states could never be simulated: the page had start values for two."""
        body = """
s, p = line(); system = Select(title="System", value="pendulum", options=["pendulum", "spring", "Lorenz"])
def simulate(): s.data = dict(x=x, y=x * sum([1.0, 2.0, 3.0][:%s][i] for i in range(dict(pendulum=2, spring=1, Lorenz=3)[system.value])))
app(Simulate=column(system, button("Simulate", simulate), p))
"""
        said = self.opened(body % "2")
        self.assertIn("Select 'System' set to 'Lorenz', then 'Simulate' pressed: IndexError", said["faults"])
        self.assertEqual(len(said["each"]), 1)
        self.quiet(body % "3")

    def test_a_control_that_changes_nothing_is_a_question(self):
        body = """
s, p = line(); note = Div(text=""); depth, seed, late = slider("Depth"), slider("Seed"), Slider(title="Time", start=0, end=9, step=1, value=0)
frequency, guess = slider("Frequency"), slider("Your guess")
seed.on_change("value", lambda attr, old, new: note.update(text="Press Fit to use it."))
def result(depth, seed, wave): return x * depth + wave%s
def fit():
    s.data = dict(x=x, y=result(depth.value, seed.value, frequency.value * late.value)); note.text = "Done in %%.4f s" %% np.random.rand()
app(Fit=column(depth, seed, late, frequency, guess, button("Fit", fit), note, p))
"""
        said = self.opened(body % "")
        self.assertEqual(said["faults"], "")
        self.assertEqual(len(said["look"]), 1)  # not the frequency, which acts at another time, nor the guess
        self.assertIn("changed nothing on the page, also after the buttons of their tab were pressed and the other tabs opened: 'Seed' in the tab 'Fit'.", said["look"][0])
        self.quiet(body % " + seed")

    def test_a_control_that_acts_in_another_tab_or_on_random_numbers_is_quiet(self):
        self.quiet("""
s, p = line(); t, q = line(); depth, noise = slider("Depth"), slider("Noise")
def add(): t.data = dict(x=x, y=np.random.rand(50))
app(Set=column(depth, p), See=column(noise, button("Draw", add), q))
tabs = curdoc().roots[0]; tabs.on_change("active", lambda attr, old, new: s.update(data=dict(x=x, y=x * depth.value)))
""")

    def test_another_run_that_changes_no_plot_is_a_question(self):
        body = """
s, p = line(); runs = {}; shown = Select(title="Run", options=[]); depth = slider("Depth"); note = Div(text="")
def show(attr, old, new):
    note.text = f"Showing {new}"; %s
shown.on_change("value", show)
def train():
    name = f"run {len(runs) + 1}"; runs[name] = x * (depth.value + len(runs)); s.data = dict(x=x, y=runs[name])
    shown.options = list(runs); shown.value = name
app(Train=column(depth, shown, button("Train", train), note, p))
"""
        said = self.opened(body % "pass")
        self.assertEqual(said["faults"], "")
        self.assertIn("Another entry of these lists of results changed no plot, plot title or table: 'Run' in the tab 'Train'.", said["look"][0])
        self.quiet(body % "s.data = dict(x=x, y=runs[new])")

    def test_the_modules_own_file_as_an_upload(self):
        body = """
import base64, io
storage = {}; s, p = line(); t, q = line(); note = Div(text=""); upload = FileInput(title="Your data", accept=".csv")
def load(attr, old, new):
    storage["uploaded"] = np.genfromtxt(io.StringIO(base64.b64decode(new).decode()), delimiter=",", names=True); note.text = f"{upload.filename} is loaded."
upload.on_change("value", load)
def fit():
    if storage: s.data = dict(x=storage["uploaded"]["time"], y=storage["%s"]["yield_"])
app(Data=column(upload, note, p), Fit=column(button("Fit", fit), q))
tabs = curdoc().roots[0]; tabs.on_change("active", lambda attr, old, new: fit() if new == 1 else None)
"""
        data = "time,yield_\n0,1\n1,3\n2,4\n"
        self.assertIn("The module's own data/runs.csv uploaded with 'Your data' in the tab 'Data', then the tab 'Fit' opened: KeyError: 'frame'", self.opened(body % "frame", data)["faults"])
        self.assertEqual(self.opened(body % "frame")["faults"], "")  # no file of its own: nothing is made up
        self.quiet(body % "uploaded", data)

    def test_what_there_was_no_time_to_try_is_named(self):
        said = self.opened("""
import time
a = slider("Trees"); a.on_change("value", lambda attr, old, new: time.sleep(3)); b = slider("Depth"); b.on_change("value", lambda attr, old, new: None)
app(Fit=column(a, b, button("Fit", lambda: time.sleep(20)), line()[1]))
""")
        self.assertIn("(no time to try: Slider 'Depth')", said["shown"])

    def test_the_check_is_short_enough_for_a_windows_command(self):
        self.assertLess(len(layout.APP_LOAD_CHECK) + layout.APP_LOAD_CHECK.count('"'), 30_000)  # of 32,767, with the paths


if __name__ == "__main__":
    unittest.main()
