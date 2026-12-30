"""Data are large dots coloured by what they are for, the model is a line in another colour, and a tab is one panel beside its plots
(asked for by the user after comparing the agents' SINDy with the approved one, 2026-12-28)."""

import tempfile
import unittest
from pathlib import Path

from bokeh.document import Document
from bokeh.events import ButtonClick
from bokeh.layouts import gridplot
from bokeh.models import Button, CDSView, Column, ColumnDataSource, Div, IndexFilter, Plot, Row, Slider
from bokeh.plotting import figure
from bokeh.transform import factor_cmap

from unittest.mock import patch

from module_platform import artifacts, design_kit, visual
from module_platform.preview import PreviewManager
from module_platform.providers.base import ModelResponse
from test_build import Scripted, reply
from test_workflow import Helpers


def kit() -> dict:
    names: dict = {}
    exec(design_kit.MODULE_THEME, names)
    return names


def dots(n, start=0):
    return ColumnDataSource({"t": list(range(start, start + n)), "y": [1.0] * n})


class Kit(unittest.TestCase):
    def setUp(self):
        self.kit = kit()
        self.plot = figure(x_axis_label="time (s)", y_axis_label="height (m)")

    def labels(self):
        return [item.label.value for legend in self.plot.legend for item in legend.items if item.visible]

    def test_dots_are_large_when_few_and_follow_their_source(self):
        train, held = dots(30), dots(12, 30)
        a = self.kit["draw_points"](self.plot, train, "t", "y", "train")
        b = self.kit["draw_points"](self.plot, held, "t", "y", "validation")
        self.assertEqual((a.glyph.size, a.glyph.fill_color, b.glyph.fill_color), (11, "#1f77b4", "#ff7f0e"))
        self.assertEqual(self.labels(), ["Training data (30)", "Validation data (12)"])
        train.data = dict(dots(5_000).data)
        self.assertEqual((a.glyph.size, b.glyph.size), (6, 6))
        self.assertEqual(self.labels(), ["Training data (5000)", "Validation data (12)"])

    def test_several_variables_share_one_entry_and_the_model_has_its_own_colours(self):
        source = ColumnDataSource({"t": [0, 1], "x1": [1, 2], "x2": [2, 1]})
        for name in ("x1", "x2"):
            self.kit["draw_points"](self.plot, source, "t", name, "train")
        lines = [self.kit["draw_model"](self.plot, source, "t", name, f"Model {name}", i) for i, name in enumerate(("x1", "x2"))]
        self.assertEqual(self.labels(), ["Training data (2)", "Model x1", "Model x2"])
        used = {line.glyph.line_color for line in lines}
        self.assertEqual(len(used), 2)
        self.assertFalse(used & {self.kit["COLORS"][role] for role in ("train", "validation", "test")})
        self.assertGreaterEqual(min(line.glyph.line_width for line in lines), 3)

    def test_classes_are_told_by_colour_and_the_split_by_shape(self):
        for role, names in (("train", ["cat", "dog"]), ("test", ["dog"])):
            data = {"x": [0] * len(names), "y": [0] * len(names), "label": names}
            r = self.kit["draw_points"](self.plot, data, "x", "y", role, color=factor_cmap("label", self.kit["PALETTE"], ["cat", "dog"]))
        self.assertEqual(r.glyph.marker, "triangle")
        self.assertEqual(self.labels(), ["cat", "dog", "Training data (2)", "Test data (1)"])

    def test_a_setting_that_waits_for_the_button_says_so(self):
        """In three of three new modules a setting was changed, the old result stayed, and nothing said that it was old (live, 2026-12-29)."""
        waits, acts, throttled, run = Slider(title="Noise", start=0, end=9, value=1), Slider(title="Zoom", start=0, end=9, value=1), Slider(title="C", start=0, end=9, value=1), Button(label="Fit", button_type="primary")
        pressed = []
        run.on_click(lambda: pressed.append(1))
        acts.on_change("value", lambda attr, old, new: None)
        panel = self.kit["control_panel"](("1 Data", [waits, Row(acts, throttled)]), ("2 Run", [run]))
        throttled.on_change("value_throttled", lambda attr, old, new: None)  # connected after the panel was made
        note = panel.children[-1]
        self.assertFalse(note.visible)
        for control in (acts, throttled):
            control.value = 5
            self.assertFalse(note.visible)
        waits.value = 5
        self.assertTrue(note.visible and "Fit" in note.text)
        run._trigger_event(ButtonClick(run))
        self.assertEqual((note.visible, pressed), (False, [1]))
        self.assertNotIsInstance(self.kit["control_panel"](("1 Data", [Slider(start=0, end=9, value=1)])).children[-1], Div)  # no button, nothing to wait for

    def test_a_table_shows_no_numbers_of_its_own(self):
        self.assertIsNone(self.kit["THEME"]._json["attrs"]["DataTable"]["index_position"])

    def test_at_most_two_plots_stand_beside_each_other(self):
        """Live, 2026-12-29: `[p, [q, r]]` became three plots of 294 px in one row, and the Builder could not mend it from the tab."""
        panel = lambda: self.kit["control_panel"](Slider(start=0, end=1, value=0))
        top = lambda layout: next(child for child in layout.children if isinstance(child, Row))
        for main in (lambda p, q, r: [p, [q, r]], lambda p, q, r: [p, q, r]):
            plots = [figure(), figure(), figure()]
            layout = self.kit["tab_layout"](panel(), main(*plots))
            self.assertEqual(len(top(layout).children), 3)  # the panel and two parts
            self.assertEqual({plot.id for plot in layout.select({"type": type(plots[0])})}, {plot.id for plot in plots})
        pictures = [figure(aspect_ratio=1) for _ in range(3)]  # before, filter, after: compared side by side
        self.assertEqual(len(top(self.kit["tab_layout"](panel(), pictures)).children), 4)

    def test_the_legend_names_nothing_that_is_not_drawn(self):
        data, fit, empty = dots(30), ColumnDataSource({"t": [], "y": []}), ColumnDataSource({"t": [], "y": []})
        self.kit["draw_points"](self.plot, data, "t", "y", "train")
        self.kit["draw_points"](self.plot, empty, "t", "y", "validation")
        self.kit["draw_model"](self.plot, fit, "t", "y", "Pinned run")
        self.assertEqual(self.labels(), ["Training data (30)"])
        fit.data, empty.data = dict(dots(9).data), dict(dots(4).data)
        self.assertEqual(self.labels(), ["Training data (30)", "Validation data (4)", "Pinned run"])
        fit.data = {"t": [1, 2], "y": [float("nan")] * 2}
        self.assertEqual(self.labels(), ["Training data (30)", "Validation data (4)"])

    def test_switches_show_a_part_only_when_all_its_groups_are_on(self):
        r = self.kit["draw_points"](self.plot, dots(3), "t", "y")
        switches = self.kit["layer_switches"](x1=[r], Data=[r])
        switches.active = [0]
        self.assertFalse(r.visible)
        switches.active = [0, 1]
        self.assertTrue(r.visible)

    def test_a_tab_is_one_panel_beside_the_plot(self):
        slider, extra = Slider(start=0, end=1, value=0), figure()
        panel = self.kit["control_panel"](("1 Data", [slider]), ("2 Run", [Button(label="Train")]), Div(text="ready"))
        layout = self.kit["tab_layout"](panel, self.plot, [extra, figure()], intro="Blue points teach the model.")
        self.assertIs(layout.select_one({"type": Slider}), slider)
        self.assertEqual((self.plot.sizing_mode, extra.sizing_mode, panel.width), ("stretch_both", "stretch_width", self.kit["CONTROL_WIDTH"]))
        with_switches = self.kit["tab_layout"](self.kit["control_panel"](Slider(start=0, end=1, value=0)), Column(figure(), Div(text="x")))
        self.assertEqual(with_switches.select_one({"type": Plot}).sizing_mode, "stretch_both")

    def test_plots_over_time_have_the_whole_width(self):
        """The user: "make the box long, stretch it, do not bunch it up", for every module with time series (2026-12-28)."""
        series = [figure(x_axis_label="time (s)"), figure(x_axis_label="Epoch")]
        other = [figure(x_axis_label="predicted (m)"), figure(x_axis_label="weight (kg)")]
        panel = lambda: self.kit["control_panel"](Slider(start=0, end=1, value=0))
        together = lambda layout, plots: any(isinstance(box, Row) and all(plot in box.children for plot in plots) for box in layout.select({"type": Row}))
        self.assertFalse(together(self.kit["tab_layout"](panel(), series), series))
        self.assertTrue(together(self.kit["tab_layout"](panel(), other), other))
        below = [figure(x_axis_label="time (s)"), figure(x_axis_label="a"), figure(x_axis_label="b")]
        layout = self.kit["tab_layout"](panel(), figure(), below)
        self.assertFalse(together(layout, below[:2]))
        self.assertTrue(together(layout, below[1:]))
        self.assertLess(series[0].x_range.range_padding, 0.05)  # the data reach from edge to edge
        self.assertGreaterEqual(other[0].x_range.range_padding, 0.05)

    def test_the_ways_people_name_and_pass_things(self):
        draw, plot = self.kit["draw_points"], self.plot
        draw(plot, {"t": [1, 2], "y": [1, 2]}, "t", "y", "training")
        draw(plot, {"t": [1], "y": [1]}, "t", "y", "held-out")
        draw(plot, {"t": [1], "y": [1]}, "t", "y", "Trials", color="#444444")
        self.assertEqual(self.labels(), ["Training data (2)", "Validation data (1)", "Trials (1)"])
        with self.assertRaisesRegex(ValueError, "no column 'time' in the source; it has t, y"):
            draw(plot, {"t": [1], "y": [1]}, "time", "y")
        line = self.kit["draw_model"](plot, {"t": [1], "y": [1]}, "t", "y", "Exact", color="#2c3e50")
        self.assertEqual(line.glyph.line_color, "#2c3e50")
        slider = lambda: Slider(start=0, end=1, value=0)
        for groups in (("1 Data", [slider()]), ([("1 Data", [slider()]), ("2 Run", [slider()])],), ({"1 Data": [slider()]},), ("1 Data", slider(), [slider()])):
            self.assertTrue(list(self.kit["control_panel"](*groups).select({"type": Slider})))
        for main in ([figure(), None], [[figure(), figure()], figure()], gridplot([[figure(), figure()]]), Row(figure(), figure()), [Div(text="x"), figure()]):
            self.assertIsNotNone(self.kit["tab_layout"]([slider()], main, "a text", below=[Row(figure(), figure())]))

    def test_only_the_samples_that_are_drawn_are_counted(self):
        source = ColumnDataSource({"t": [1, 2, 3], "a": [1.0, float("nan"), 2.0], "b": [1, 2, 3]})
        self.kit["draw_points"](self.plot, source, "t", "a", "train")
        self.kit["draw_points"](self.plot, source, "t", "b", "test", view=CDSView(filter=IndexFilter([0])))
        self.assertEqual(self.labels(), ["Training data (2)", "Test data (1)"])

    def test_a_plot_on_the_screen_gets_no_new_tool_and_drawing_again_starts_afresh(self):
        """Bokeh 3.8: a tool added to a plot that is on the screen takes its toolbar and legend away."""
        self.kit["draw_points"](self.plot, dots(30), "t", "y", "train")
        Document().add_root(self.plot)
        tools = len(self.plot.tools)
        self.plot.renderers = []
        self.kit["draw_points"](self.plot, dots(12), "t", "y", "train")
        self.kit["draw_model"](self.plot, dots(12), "t", "y")
        self.assertEqual(len(self.plot.tools), tools)
        self.assertEqual(self.labels(), ["Training data (12)", "Model"])

    def test_results_are_written_as_counts_and_numbers(self):
        table = self.kit["facts_table"]({"errors": 9, "accuracy": 0.91823})
        self.assertEqual(table.source.data["value"], ["9", "0.9182"])
        table.source.data = {"measure": ["beds used", "share"], "result": [12, 0.25]}
        self.assertEqual(dict(table.source.data), {"name": ["beds used", "share"], "value": ["12", "0.25"]})

    def test_a_legend_the_tab_puts_above_lies_flat(self):
        self.plot.line([1, 2], [1, 2], legend_label="a")
        legend = self.plot.legend[0]
        self.plot.center.remove(legend)
        self.plot.add_layout(legend, "above")
        self.kit["tab_layout"](self.kit["control_panel"](Slider(start=0, end=1, value=0)), self.plot)
        self.assertEqual(legend.orientation, "horizontal")

    def test_a_legend_the_tab_puts_in_a_corner_goes_above_too(self):
        """19 legends of the finished modules covered points, most of them in the corner their tab had chosen (2026-12-29)."""
        self.plot.line([1, 2], [1, 2], legend_label="a")
        self.plot.legend.location = "bottom_left"
        self.kit["tab_layout"](self.kit["control_panel"](Slider(start=0, end=1, value=0)), self.plot)
        self.assertEqual([(legend in self.plot.above, legend in self.plot.center) for legend in self.plot.legend], [(True, False)])

    def test_the_palette_is_not_read_as_a_split(self):
        self.assertFalse({self.kit["COLORS"][role] for role in ("train", "validation", "test")} & set(self.kit["PALETTE"] + self.kit["MODEL_COLORS"]))
        self.assertGreaterEqual(len(set(self.kit["PALETTE"])), 10)


    def test_predicted_against_measured_gets_its_diagonal(self):
        """A live forest module drew a dashed line at zero there, although the plot skill asks for y = x (2026-12-28)."""
        from bokeh.models import Slope, Span
        k = kit()

        def slopes(x, y, line=False, **more):
            plot = figure(x_axis_label=x, y_axis_label=y, **more)
            plot.scatter(["a"] if more else [1, 2], ["b"] if more else [1, 3])
            plot.add_layout(Span(location=0, dimension="width"))
            if line:
                plot.line([0, 3], [0, 3])
            for _ in range(2):  # a tab that is laid out twice gets one
                k["tab_layout"](k["control_panel"](("View", [])), plot)
            return [s.gradient for s in plot.center if isinstance(s, Slope)]

        self.assertEqual(slopes("measured C2y (%)", "predicted C2y (%)"), [1])
        self.assertEqual(slopes("Predicted price", "Actual price"), [1])
        for other in (("predicted C2y", "residual (measured minus predicted)"), ("time (s)", "measured x"), ("temperature", "predicted C2y")):
            self.assertEqual(slopes(*other), [], other)
        self.assertEqual(slopes("measured", "predicted", line=True), [])
        self.assertEqual(slopes("Predicted class", "Actual class", x_range=["a"], y_range=["b"]), [])

    def test_a_table_grows_with_its_results(self):
        """Made before the results were there, a table of 59 catalysts showed one of them (live, 2026-12-28)."""
        table = self.kit["facts_table"]({"catalyst": "not computed"})
        for rows, height in ((4, 134), (59, 290), (1, 56)):
            table.source.data = self.kit["facts"]({f"c{n}": n for n in range(rows)})
            self.assertEqual(table.height, height)
        table.source.data = {"measure": ["a", "b"], "result": [1, 2]}
        self.assertEqual((table.height, table.source.data["name"]), (82, ["a", "b"]))
        table.height = 400
        table.source.data = self.kit["facts"]({"a": 1})
        self.assertEqual(table.height, 400)

    def test_a_long_slider_title_stays_in_the_panel(self):
        from bokeh.models import RangeSlider
        k, slider = kit(), RangeSlider(title="Temperature window, lower bound (deg C), view only", start=0, end=1, value=(0, 1))
        k["control_panel"](("Data", [slider]))
        self.assertIn("white-space: normal", str(slider.stylesheets))


class ExistingModules(unittest.TestCase):
    def setUp(self):
        self.module = Path(tempfile.mkdtemp()) / "App"
        (self.module / "tabs").mkdir(parents=True)

    def test_calculations_of_a_new_feature_belong_in_the_engine(self):
        (self.module / "tabs" / "old_tab.py").write_text("import scipy\n")
        written = {"files": [{"path": "tabs/old_tab.py", "content": "import scipy\nx = 1\n"}, {"path": "engine/fit.py", "content": "import sklearn\n"},
                             {"path": "tabs/new_tab.py", "content": "from sklearn.cluster import KMeans\nimport numpy as np\n"}]}
        found = artifacts.science_in_tabs(written, self.module)
        self.assertEqual(len(found), 1)
        self.assertIn("tabs/new_tab.py imports sklearn: put the calculation in a function under engine/", found[0])

    def test_an_older_plot_style_file_is_replaced_only_when_the_code_needs_it(self):
        old = self.module / "module_theme.py"
        old.write_text('"""Module Foundry"""\nCONTROL_WIDTH = 320\n')
        uses = {"files": [{"path": "tabs/a_tab.py", "content": "from module_theme import draw_points\n"}]}
        self.assertTrue(artifacts.uses_new_names(uses, old, design_kit.MODULE_THEME))
        plain = {"files": [{"path": "tabs/a_tab.py", "content": "from module_theme import CONTROL_WIDTH\n"}]}
        self.assertFalse(artifacts.uses_new_names(plain, old, design_kit.MODULE_THEME))


    def test_a_common_word_is_no_reason_to_replace_it(self):
        old = self.module / "module_theme.py"
        old.write_text('"""Module Foundry"""\nCONTROL_WIDTH = 320\n')
        words = {"files": [{"path": "engine/io.py", "content": "from pathlib import Path\nDATA = Path('data')  # DOTS and facts\n"}]}
        self.assertFalse(artifacts.uses_new_names(words, old, design_kit.MODULE_THEME))
        for code in ("from module_theme import (CONTROL_WIDTH,\n    draw_points)\n", "import module_theme\nmodule_theme.tab_layout(a, b)\n"):
            self.assertTrue(artifacts.uses_new_names({"files": [{"path": "tabs/a_tab.py", "content": code}]}, old, design_kit.MODULE_THEME), code)

    def test_only_tabs_with_controls_and_a_plot_are_asked_for_a_panel(self):
        loose = "s = Slider()\np = figure()\n"
        found = artifacts.tabs_without_panel({"files": [{"path": "tabs/a_tab.py", "content": loose}, {"path": "tabs/about_tab.py", "content": "Div(text='x')"},
                                                        {"path": "tabs/b_tab.py", "content": loose + "tab_layout(control_panel(s), p)"}]})
        self.assertEqual([line.split(":")[0] for line in found], ["tabs/a_tab.py"])


class WholeChanges(Helpers):
    LOOSE = "from bokeh.models import Slider\nfrom bokeh.plotting import figure\n"

    def ready(self, provider):
        client = self.make_client({"fake": provider})
        project = client.post("/api/v1/projects", json={"name": "Dots"}).get_json()
        run_id = client.post("/api/v1/runs", json={"goal": "Build the module", "project_id": project["id"]}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Build the module"})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        return client, run_id, Path(project["module_dir"]), self.wait_settled(client, run_id)

    def test_a_change_that_uses_the_present_kit_brings_it_along(self):
        """Each such change stopped with "the file changed while you worked": the Builder was shown the present file, the disk had the earlier."""
        old = design_kit.MODULE_THEME.replace("def draw_points(", "def earlier_points(")
        provider = Scripted(on_revision=lambda content: reply({"tabs/dots.py": "from module_theme import draw_points\n"}))
        client, run_id, module, run = self.ready(provider)
        self.assertEqual(run["status"], "ready_for_review")
        (module / "module_theme.py").write_text(old, encoding="utf-8", newline="\n")
        with patch.object(design_kit, "EARLIER_THEMES", {design_kit.fingerprint(old)}):
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Show the data as large dots"})
            run = self.wait_settled(client, run_id)
        self.assertNotIn("module.changed_during_run", [e["type"] for e in run["events"]])
        self.assertTrue((module / "tabs" / "dots.py").is_file(), run["events"][-3:])
        self.assertEqual((module / "module_theme.py").read_text(encoding="utf-8"), design_kit.MODULE_THEME)

    def test_the_data_a_person_brought_is_neither_asked_for_nor_written_over(self):
        """Live, 2026-12-28: two answers were refused because they did not hold the 12,708 rows that were in the folder already."""
        table = "Name,C2\n" + "Mn-Na2WO4,20.5\n" * 500

        class Plans(Scripted):
            def generate(inner, request):
                response = super().generate(request)
                artifact = (response.structured_output or {}).get("artifact") or {}
                if request.metadata.get("key") == "design_spec":
                    artifact["files"].append({"path": "data/ocm.csv", "role": "data", "responsibility": "the experiments"})
                if request.metadata.get("key") == "file_set:build":
                    artifact["files"].append({"path": "data/ocm.csv", "content": "Name,C2\nmade up,1\n"})
                return response

        client = self.make_client({"fake": Plans()})
        project = client.post("/api/v1/projects", json={"name": "Data"}).get_json()
        data = Path(project["module_dir"]) / "data"
        data.mkdir(parents=True)
        (data / "ocm.csv").write_text(table, encoding="utf-8", newline="\n")
        run_id = client.post("/api/v1/runs", json={"goal": "Build the module", "project_id": project["id"]}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Build the module"})
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
        self.assertEqual((data / "ocm.csv").read_text(encoding="utf-8"), table)
        self.assertNotIn("data/ocm.csv", str([e["data"]["errors"] for e in run["events"] if e["type"] == "artifact.rejected" and e["data"]["name"] == "file_set"]))

    def test_a_change_that_is_only_claimed_is_asked_for(self):
        answers = [reply({}, message="I added a day slider and a Play button."), reply({}, message="I can write these files next."), reply({"tabs/extra.py": "x = 1\n"})]
        provider = Scripted(on_revision=lambda content: answers.pop(0))
        client, run_id, module, _ = self.ready(provider)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Add a day slider and a Play button"})
        run = self.wait_settled(client, run_id)
        self.assertTrue((module / "tabs" / "extra.py").is_file(), run["events"][-3:])
        self.assertNotIn("revision.answered", [e["type"] for e in run["events"]])
        self.assertEqual([r.metadata["tier"] for r in provider.requests if r.metadata.get("key") == "file_set:revision"], ["fast", "fast", "strong"])

    def test_the_project_manager_sends_back_what_is_missing(self):
        """The user: "if the agents do not do it, the PM must know, and remind them" (2026-12-28)."""
        class Manager(Scripted):
            verdicts = []

            def generate(inner, request):
                if request.metadata.get("key") == "acceptance":
                    inner.requests.append(request)
                    return ModelResponse(text="", structured_output={"message": "checked", "question": None, "handoff_summary": "checked", "artifact": {"missing": inner.verdicts.pop(0) if inner.verdicts else []}}, usage={})
                return super().generate(request)

        provider = Manager(on_revision=lambda content: reply({"tabs/extra.py": "slider = 1\n"}))
        provider.handlers["finish"] = lambda content: reply({"tabs/extra.py": "slider = 1\nplay = 2\n"})
        client, run_id, module, _ = self.ready(provider)
        provider.verdicts, provider.requests = [["a Play button that starts the run, in tabs/extra.py"], []], []
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Add a slider and a Play button"})
        run = self.wait_settled(client, run_id)
        self.assertIn("play = 2", (module / "tabs" / "extra.py").read_text(encoding="utf-8"), run["events"][-4:])
        asked = [r for r in provider.requests if r.metadata.get("key") == "acceptance"]
        self.assertEqual(len(asked), 2)
        self.assertIn("+slider = 1", asked[0].messages[0]["content"])
        self.assertNotIn("Settled while planning", asked[0].messages[0]["content"])  # it is in the module since the build, not in this diff
        self.assertRegex(asked[0].messages[0]["content"], r"The Tester's tests now: \d+ ok")  # it asked for a repair of a test that passed (live, 2026-12-28)

        # Still something missing after that: one more round, then what is left is named to the person.
        provider.verdicts, provider.requests = [["a Play button"], ["the marker"], ["the marker's colour"], ["the marker's label"]], []
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Add a marker"})
        run = self.wait_settled(client, run_id)
        self.assertEqual(sum(r.metadata.get("key") == "file_set:finish" for r in provider.requests), 3)
        self.assertIn("the marker's label", " ".join(m["content"] for m in run["messages"][-2:]))

    def test_a_claim_without_files_never_reaches_the_person(self):
        """The user: an agent that says it did what it did not do is forbidden (2026-12-28)."""
        provider = Scripted(on_revision=lambda content: reply({}, message="I added a day slider and a Play button."))
        client, run_id, module, _ = self.ready(provider)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Add a day slider and a Play button"})
        run = self.wait_settled(client, run_id)
        said = " ".join(m["content"] for m in run["messages"] if m["role"] == "agent")
        self.assertNotIn("I added a day slider", said)
        self.assertIn("I did not make this change", said)
        self.assertNotIn("revision.answered", [e["type"] for e in run["events"]])

    def test_a_question_is_answered_without_the_stronger_model(self):
        answers = [reply({}, message="It is the recovery rate."), reply({}, message="It is the recovery rate.", notes="answer only")]
        provider = Scripted(on_revision=lambda content: answers.pop(0))
        client, run_id, module, _ = self.ready(provider)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "What is gamma?"})
        run = self.wait_settled(client, run_id)
        self.assertIn("revision.answered", [e["type"] for e in run["events"]])

    def test_an_answer_that_passed_is_kept_when_the_second_one_is_worse(self):
        for second in (reply({}, message="It is only used for the curve, so it stays."), reply({"tabs/extra.py": "def broken(:\n"})):
            answers = [reply({"tabs/extra.py": "import scipy\n"}), second]
            provider = Scripted(on_revision=lambda content: answers.pop(0) if answers else second)
            client, run_id, module, _ = self.ready(provider)
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Add a fitted curve"})
            run = self.wait_settled(client, run_id)
            self.assertEqual(run["status"], "ready_for_review", run["events"][-3:])
            self.assertEqual((module / "tabs" / "extra.py").read_text(encoding="utf-8"), "import scipy\n")
            self.assertFalse(answers)


@unittest.skipUnless(visual.available(), "no browser on this computer")
class InTheBrowser(unittest.TestCase):
    APP = """from bokeh.io import curdoc
from bokeh.models import Button, ColumnDataSource, TabPanel, Tabs
from module_theme import THEME, control_panel, draw_points, tab_layout
from bokeh.plotting import figure
def tab(n, size, filled):
    s, b = ColumnDataSource(dict(t=[], y=[])), Button(label="Train")
    p = figure(title="Growth", x_axis_label="t"); draw_points(p, s, "t", "y", "train", **size)
    fill = lambda: s.data.update(t=list(range(n)), y=[1] * n) or s.trigger("data", None, s.data)
    b.on_click(fill)
    if filled: fill()
    return tab_layout(control_panel(("1 Run", [b])), p)
curdoc().theme = THEME
curdoc().add_root(Tabs(tabs=[TabPanel(title="Good", child=tab(40, {}, True)), TabPanel(title="Poor", child=tab(40, {"size": 3}, False))]))
"""

    def test_an_empty_tab_and_tiny_dots_are_found_and_a_good_tab_is_not(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            module = Path(folder) / "App"
            module.mkdir()
            (module / "App.py").write_text(self.APP, encoding="utf-8")
            (module / "module_theme.py").write_text(design_kit.MODULE_THEME, encoding="utf-8")
            previews = PreviewManager()
            self.addCleanup(previews.stop_all)
            found = visual.capture(previews.start("p", module, Path(folder) / "logs")["url"], Path(folder) / "shots", ["Good", "Poor"])
        problems = visual.layout_problems(found["layout"])
        self.assertEqual({p["where"] for p in problems}, {"tab Poor"}, problems)
        text = " ".join(p["problem"] for p in problems)
        self.assertIn("opens with its main plot empty ('Growth')", text)
        self.assertIn("Growth: 40 dots of 3px", text)


if __name__ == "__main__":
    unittest.main()
