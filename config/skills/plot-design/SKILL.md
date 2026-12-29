---
name: plot-design
description: Each tab of the Bokeh app: what the learner sees of the data and the model, the control panel, and room for ideas of your own.
owner: designer
---
# Plot design

The approved modules of the STEM VISUALIZATION site are your guide, not a mould. Four things always hold; the rest is yours to invent.

**1. Data are points, a computed curve is a line.** Every observation (measured, or made as example data) is a large dot, never joined. A fitted, simulated or exact curve is a thick line in a colour no data has, drawn over the data on the same main plot. The dots carry the colour of what they are for, over the whole range: training blue, validation orange, test purple, each with its count. With several variables the dots keep those colours and each variable's model line gets its own; without a split each variable (species A, B, C) has one colour instead. A switch shows one alone. When colour must mean class or cluster, shape tells the split. In `series`, name each with its form: "training data (points)", "model (line)".

**2. Every tab opens with something real.** Data are drawn before any button, and the button adds the model; without data, the default result is drawn. Show what the data are like: how many, their range and noise, how the split falls (it moves with its slider), and where it helps their distribution or outliers. The `intro` says in two sentences the tab's goal and what to look for, and what each kind of point is for.

**3. One control panel, a full screen.** Settings and buttons stand in one panel at the left, grouped (`group`) in the order they are used, with names that fit the topic (Data, Model, Run with the status line); a switch or a time cursor may stand under its plot; the main plot stands beside it at the same height, further plots and tables run over the whole width below. It fills a 14 to 16 inch laptop and a desktop screen: no empty side, nothing squeezed. A plot over time is long: it takes the whole width, never half a row, and shows its whole span, inputs and outputs alike.

**4. One meaning, one colour, in every tab.** Exact or reference curves dark and dashed. Axes have labels with units; `log` when values span orders of magnitude, such as a loss.

**Then design for this topic.** Ask which picture makes this idea click, and draw that: the apparatus or the molecule in motion, an outbreak that spreads across a town day by day (what unfolds in time can be played: a Play button and a time slider move the picture and a marker on its curve together), a decision surface that bends as a slider moves, two linked views of one state, the learner's guess before the answer, a mistake made visible. Usual starting points: a line through dots with its residuals (regression); predicted against actual with y = x (many inputs); regions behind the dots, wrong ones ringed (classification); large centroids (clustering); full curves with a marker at the current time (simulation: no invented split); every trial a dot and the best so far as steps (optimisation). A main plot is usual, two or more side by side when the lesson is to compare; three to five plots a tab read well.

**Every plot answers one question** (`question_answered`). Quantities of different sizes share no axis: plot each as a ratio to its true value or give each a small panel. A line whose every second value is 0 vanishes on a log axis: give it only the nonzero points.

**Defaults that show something.** Give every control a default, and choose them so that one click on the tab's action fills the main plot with the phenomenon: an initial condition away from equilibria (never all zeros for a dynamical system), a horizon long enough to see the effect, data that trains in seconds. Equations and discovered formulas are shown as math (LaTeX), not plain text.

**Tabs.** Usually 3 to 6, one learning step each, with titles of one to three words. Requested features share a tab when they use the same data or controls: a tab per feature makes ten tabs nobody follows.

**Interaction.** The page is there within seconds: what a tab shows at opening comes from the data and a small default result, never from a sweep of many trainings. Expensive work (training, fitting, a sweep) runs on a button, never on a slider move; cheap views (a time cursor, a selection) update live. Later tabs refresh when opened, so lists of trained runs stay current. Hover shows the variable and value with units. A run-history table lets the learner restore any earlier run. When a setting moves after a run, the status line says that the result is from the old settings. Training and held-out scores stand side by side, and one plot makes a bad model look bad; without learning, the number asked for (best value, equivalence point, period) is shown with its unit.

**Predict tab.** A prediction is shown on a plot, not only as a number: the prediction as one chosen input sweeps its range, the current setting marked, with the training data range shaded. Inputs that are derived (a ratio, a total, a sum of flows) are computed from the others and displayed, never separate sliders that can contradict them; slider defaults sit inside the data, not at an end. A parity plot (predicted against actual) has the y = x line and both axes labelled.

**Controls.** One control per exposed hyperparameter, `hyperparameter` set to its exact name from the research brief; its `label` with the unit; sliders for bounded numbers, selects for categories, text only for exact entry. A setting several tabs share (data, noise, split) is one control in one tab, read by the others.
