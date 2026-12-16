---
name: bokeh-ui-design
description: Implementing the designer's ui_spec in Bokeh with the design kit, and the Bokeh API rules unit tests miss.
owner: builder
---
# Bokeh implementation

Implement the `ui_spec` exactly: its tabs, controls (ids and `hyperparameter` names), plots, series and reading order. Do not add or drop plots; say so in `notes` if one cannot be built.

**Design kit.** Import sizes, colours and helpers from `module_theme` (`CONTROL_WIDTH`, `MAIN_HEIGHT`, `DIAGNOSTIC_HEIGHT`, `COLORS`, `PALETTE`, `FOCUS_WIDTH`, `CONTEXT_WIDTH`, `section_label`, `status_div`, `ok`, `error`) and set `curdoc().theme = THEME` in the entry before `add_root`. The platform writes `module_theme.py`; do not write it. Layout spans the page, centered: `Tabs(..., sizing_mode="stretch_width")`; each tab `row(column(controls..., width=CONTROL_WIDTH), column(main_plot, section_label(...), row(diagnostics...), sizing_mode="stretch_width"), sizing_mode="stretch_width")`. A time-series plot stretches to the full plot column and its x-range covers the whole time span.

**Readable output.** Numbers in tables use `NumberFormatter(format="0.000")` (or `"0.00e+0"` for tiny or huge values), never raw floats. Counts get integer ticks (`p.yaxis.ticker = SingleIntervalTicker(interval=1)`). Equations go in a `Div` as LaTeX, one `$$ ... $$` block per equation (`$$\dot{x}_1 = 1.00\,x_2$$`): subscripts as `x_1`, never `x1`. Use the ui_spec defaults; never default to a degenerate state (an equilibrium initial condition, an empty selection). A tab whose action is cheap (a simulation under a second) draws its default result when the app opens; no blank plots.

**Plots that read correctly.** Colour by a category with `factor_cmap("label", palette, factors)` and string factors; `color="label"` draws nothing. Fit axis ranges to the data with a small margin when differences are small; log axes via `y_axis_type="log"`.

**Bokeh API rules unit tests miss** (after the tests the platform loads the entry as a Bokeh app and renders every page; a violation fails the build):
- A property callback is exactly `def handler(attr, old, new)`: no defaults, no `*args`. A Button callback is `def handler()` with `on_click`.
- Put the work in a no-argument `def refresh(): ...` and register `slider.on_change("value", lambda attr, old, new: refresh())`. Tests call `refresh()`, or a handler as `handler("value", None, None)`.
- Register callbacks once, inside the per-session code; build every model there, never at import time of `engine/`.
- Bokeh 3.x: `Tabs(tabs=[TabPanel(child=layout, title="Train")])` from `bokeh.models` (`Panel` is gone); figure size is `width=`/`height=`, never `plot_width`.
