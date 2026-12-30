"""What a module's controls, buttons and uploads raise, tried by the load check: faults that builds delivered although every test passed (2026-12-29).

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
        beside = 'app(A=column(line()[1]), B=column(line()[1])); curdoc().add_root(button("Refresh all", lambda: {"rows": 1}["%s"]))\n'
        self.assertIn("Button 'Refresh all': KeyError: 'data'", self.opened(beside % "data")["faults"])
        self.quiet(beside % "rows")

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

    def test_a_choice_whose_button_is_in_another_tab_or_beside_the_tabs(self):
        """The data are chosen in one tab, or above all tabs, and the model is fitted in another."""
        body = """
s, p = line(); t, q = line(); system = RadioButtonGroup(name="System", labels=["a", "b", "c"], active=0); depth = slider("Depth"); note = Div(text="")
def simulate():
    try: s.data = dict(x=x, y=x * [1, 2, 3][:%s][system.active] + depth.value); note.text = "Done."
    except Exception as error: note.text = f"Failed: {error}"
"""
        for places in ("app(Data=column(system, q), Run=column(depth, button('Simulate', simulate), note, p))",
                       "curdoc().add_root(system); app(Run=column(button('Simulate', simulate), note, p), More=column(depth, q))"):
            said = self.opened(body % "2" + places)
            self.assertIn("RadioButtonGroup 'System' set to 2, then 'Simulate' in the tab 'Run' pressed: IndexError", said["faults"])
            self.assertEqual(len(said["each"]), 1, said["each"])
            self.quiet(body % "3" + places)

    def test_the_modules_own_file_as_an_upload(self):
        body = """
import base64, io
storage = {}; s, p = line(); t, q = line(); note = Div(text=""); upload = FileInput(title="Your data", accept=".csv")
def load(attr, old, new):
    storage["uploaded"] = np.genfromtxt(io.StringIO(base64.b64decode(new).decode()), delimiter=",", names=True); note.text = "Loaded."
upload.on_change("value", load)
def fit():
    if storage: s.data = dict(x=storage["uploaded"]["time"], y=storage["%s"]["yield_"])
app(Data=column(upload, note, p), Fit=column(button("Fit", fit), q))
tabs = curdoc().roots[0]; tabs.on_change("active", lambda attr, old, new: fit() if new == 1 else None)
"""
        data = "time,yield_\n0,1\n1,3\n2,4\n"
        self.assertIn("The module's own data/runs.csv uploaded with 'Your data' in the tab 'Data' (a browser sends `value` first, then `filename`), then the tab 'Fit' opened: KeyError: 'frame'", self.opened(body % "frame", data)["faults"])
        self.assertEqual(self.opened(body % "frame")["faults"], "")  # no file of its own: nothing is made up
        self.quiet(body % "uploaded", data)

    def test_an_upload_arrives_as_the_browser_sends_it(self):
        """Seen in Chrome with Bokeh 3.8: `value` comes first, and the name of the first file is not there yet."""
        body = """
import base64, csv, io
s, p = line(); note = Div(text=""); upload = FileInput(accept="text/csv")
def load(attr, old, new):
    rows = list(csv.DictReader(io.StringIO(base64.b64decode(upload.value).decode())))
    try: s.data = dict(x=[float(row["%s"]) for row in rows], y=[1.0 for row in rows]); note.text = f"{upload.filename} is loaded."
    except KeyError as error: note.text = f"The file has no column {error}."
upload.on_change("%s", load); app(Data=column(upload, note, p))
"""
        data = "time,yield_\n0,1\n1,3\n"
        self.assertIn("filename doesn't have a value set", self.opened(body % ("time", "value"), data)["faults"])
        self.quiet(body % ("time", "filename"), data)
        self.quiet(body % ("mass", "filename"), data)  # an answer: the file may be meant for something else

    def test_what_was_not_tried_is_named(self):
        said = self.opened("""
import time
a = slider("Trees"); a.on_change("value", lambda attr, old, new: time.sleep(3)); b = slider("Depth"); b.on_change("value", lambda attr, old, new: None)
app(Fit=column(a, b, button("Fit", lambda: time.sleep(20)), line()[1]))
""")
        self.assertIn("(not tried: Slider 'Depth')", said["shown"])

    def test_the_check_is_short_enough_for_a_windows_command(self):
        self.assertLess(len(layout.APP_LOAD_CHECK) + layout.APP_LOAD_CHECK.count('"'), 30_000)  # of 32,767, with the paths


if __name__ == "__main__":
    unittest.main()
