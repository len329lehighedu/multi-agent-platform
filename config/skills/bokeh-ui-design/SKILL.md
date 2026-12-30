---
name: bokeh-ui-design
description: Implementing the designer's ui_spec in Bokeh with the design kit, and the Bokeh API rules unit tests miss.
owner: builder
---
# Bokeh implementation

Implement the `ui_spec`: its tabs, controls (ids and `hyperparameter` names), plots, series and reading order. Say in `notes` if one cannot be built.

**Design kit.** Every tab is built with `module_theme` (written by the platform; the attached layout shows a whole tab): `control_panel` holds all settings and buttons, `tab_layout(panel, main, below..., intro=...)` fills the screen (give no widths; `main` may be a list; plots over time each take the whole width; a drawing gets `aspect_ratio=width/height`; legends go above the plot by themselves), `draw_points` draws observations with size, colour, hover and a legend with counts, `draw_model` the computed curves. Both take a `ColumnDataSource` and return the renderer; call them once while the tab is built (an empty source is fine), then only set `.data`, one source per kind of data. By class: `color=factor_cmap("label", PALETTE, factors)`. Without a split: role "data" with `label="Trials"`, `color=COLORS["trials"]`. An exact curve: `line_color=COLORS["truth"], line_dash="dashed"`. Also there: `layer_switches`, `facts_table`, `COLORS` (any name), `PALETTE`, `MODEL_COLORS`, `status_div`, `ok`, `error`, `section_label`. `refresh` draws the data at once; the button fills the model's source. Everything else the design asks for (images, drawings), draw with Bokeh itself. Play: compute the whole run once, then a `Toggle` starts `curdoc().add_periodic_callback(step, 100)` and stops it with `remove_periodic_callback`; `step` moves the time slider, whose callback only shows that moment. An older module whose `module_theme` lacks these keeps its own way.

**Readable output.** Numbers in tables use `NumberFormatter(format="0.000")` (`"0.00e+0"` for tiny or huge values), never raw floats; a list of named values is a `facts_table({"test errors": 33, "accuracy": 0.918})`, which writes counts as counts. Counts get integer ticks (`p.yaxis.ticker = SingleIntervalTicker(interval=1)`). Equations go in a `Div` as LaTeX, one `$$ ... $$` block per equation (`$$\dot{x}_1 = 1.00\,x_2$$`): subscripts as `x_1`, never `x1`. Use the ui_spec defaults; never default to a degenerate state (an equilibrium initial condition, an empty selection). A simulation or calculation under a second draws its default result when the app opens; a model waits for its button. Choosing another run sets its start (one value per state) and redraws; an error clears old curves; the title names the run.

**Plots that read correctly.** Factors and their column are strings (`labels.astype(str)`): integer labels are drawn grey, `color="label"` draws nothing. Fit axis ranges to the data when differences are small.

**Bokeh API rules unit tests miss** (after the tests the platform loads the entry as a Bokeh app and renders every page; a violation fails the build):
- A property callback is exactly `def handler(attr, old, new)`: no defaults, no `*args`. A Button callback is `def handler()` with `on_click`.
- Put the work in a no-argument `def refresh(): ...` and register `slider.on_change("value", lambda attr, old, new: refresh())`. Tests call `refresh()`, or a handler as `handler("value", None, None)`.
- Register callbacks once, inside the per-session code; build every model there, never at import time of `engine/`.
- Bokeh 3.x: `Tabs(tabs=[TabPanel(child=layout, title="Train")])` from `bokeh.models` (`Panel` is something else); figure size is `width=`/`height=`, never `plot_width`.
