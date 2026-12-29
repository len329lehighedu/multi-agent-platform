---
name: plot-design
description: Each tab of the Bokeh app: controls, the main plot, diagnostics, tables and their reading order (after the SINDy module).
owner: designer
---
# Plot design

**Tab layout** (sizes come from the design kit): a 320 px control column on the left (selects and sliders, then the action button, then a status line), the tab's main plot on the right (two or more `main` plots only when the lesson is to compare them: they stand side by side at one size) (stretch width, about 500 px high; the tab spans the whole page width on every screen, with no empty side and no fixed plot widths; a time-series plot is wide enough to follow the whole trajectory and its x-axis covers the full time span), then up to three diagnostic plots in one row (about 280 px, no toolbar), then a run-history table when runs can be compared. At most 5 plots per tab. Each tab opens with a two-sentence intro: what to do, what to look for. Plots of a cheap action (a simulation) show the default result as soon as the tab opens.

**Every plot answers one question** (`question_answered`), has axis labels with units, and says its scale (`log` when values span orders of magnitude, such as a loss). Name the series it draws. Estimates of quantities with different sizes (four rates from 0.02 to 1.1) share no axis: plot each against its true value as a ratio (estimate / true, a line at 1) or give each its own small panel; error bars that reach zero vanish on a log axis, and so does a line whose every second value is 0 (the even harmonics of a square wave): give it only the nonzero points.

**One meaning, one colour, in every tab:** `train` blue, `validation` orange, `truth` dark (exact or reference), `prediction` red; the design kit defines them. When a plot shows several variables (x1, x2, species), colour by variable instead and give the meaning by line style: data or truth solid, model or prediction dashed; two series must never share colour and style. The selected series is drawn thick, the others thin. Legends sit top right and hide a series on click.

**Defaults that show something.** Give every control a default, and choose them so that one click on the tab's action fills the main plot with the phenomenon: an initial condition away from equilibria (never all zeros for a dynamical system), a horizon long enough to see the effect, data that trains in seconds. Equations and discovered formulas are shown as math (LaTeX), not plain text.

**Tabs.** 3 to 6 tabs, one learning step each, with titles of one to three words. Several requested features share a tab when they use the same data or controls (an arrow overlay and a projection line on one cloud); a tab per feature makes ten tabs nobody follows.

**Interaction.** Expensive work (training, fitting) runs on a button, never on a slider move; cheap views (a time cursor, a selection) update live. Later tabs refresh when opened, so lists of trained runs stay current. Hover shows the variable and value with units. A run-history table lets the learner restore any earlier run.

**Predict tab.** A prediction is shown on a plot, not only as a number: the prediction as one chosen input sweeps its range, the current setting marked, with the training data range shaded. Inputs that are derived (a ratio, a total, a sum of flows) are computed from the others and displayed, never separate sliders that can contradict them; slider defaults sit inside the data, not at an end. A parity plot (predicted against actual) has the y = x line and both axes labelled.

**Controls.** One control per exposed hyperparameter, `hyperparameter` set to its exact name from the research brief; sliders for bounded numbers, selects for categories, text only for exact entry. A setting several tabs share (data, noise, seed) is one control in one tab, read by the others.
