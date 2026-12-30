---
name: test-design
description: Test layers, the edge-case catalogue for data and ML modules, and headless UI testing.
owner: tester
---
# Test design

Map every case to criterion IDs: each case lists at least one (an edge case lists the criterion it protects), and a case that checks one number a formula gives has that formula in `expression`, as under Magnitudes. Every criterion has a case, a manual or visual one too (a case in `not_runnable` with the steps a person follows). Choose the cheapest layer that can prove the criterion.

**Layers.** `engine` (pure functions, stdlib unittest), `scientific` (oracle comparison), `ui_contract` (build each tab headlessly: `layout, actions = train_tab_layout(engine, storage)`; set widget values found with `layout.select_one({"type": Slider, "title": ...})`, press a button with `actions["train"]()`, then assert on storage, sources and status; a test that asserts a result must perform the action first), `smoke` (the full app builds), `browser` (real rendering and WebSocket; needs a running server, list it in `not_runnable` when unavailable).

**Data edge cases.** NaN; infinity; duplicate or decreasing time; fewer rows than the minimum; one column only; constant column; non-numeric cell; column mismatch between files; oversized upload; extreme noise; very small sample.

**Model edge cases** (those this method has). Threshold so high the model is empty (valid, must not crash); simulation divergence (must raise, not return zeros); extreme hyperparameters; the same seed reproduces the result; pooled trajectories are differentiated separately.

**Defaults work.** One `ui_contract` case per tab: with the default settings, pressing the tab's action fills its main plot with data that is not constant (a flat line at an equilibrium is a failure, unless staying constant is the lesson) and leaves no error in the status. A tab with data shows it before any button: after `refresh` the sources of its data points are not empty (the model's may be). Only with a split: no sample is both training and held out, and moving the split changes them. The platform also opens the built app in a browser, presses each tab's buttons and fails the review on any server error.

**Magnitudes.** Every plot of the `ui_spec` that is not an image gets one entry in `magnitudes`: `{plot, case_id, at, expression, expected, tolerance}`, where the case pins the plotted value at a known point with units (a closed form, a limit, or an order of magnitude: susceptibility per spin of a 16x16 lattice peaks near 5 to 20, not 400,000). When a formula gives the value, write it in `expression` with this case's own numbers, `20**2*sin(2*radians(45))/24.8` (only numbers, + - * / **, pi, sqrt, exp, log, sin, cos, tan, radians): the platform works it out and fills `expected`, so do not calculate it yourself. The case reads the value from the plot's data source after the action (`layout.select(...)`), so it covers what is drawn: a test of the engine alone passed while the tab drew another reference line than the criterion. The check guards against a value ten times off, so its tolerance is wide (a factor of two, or 20%); ask for tight agreement only where the two are equal by definition, never because one is close to the other (ridge with a small penalty is not least squares). One case may serve several plots. When no value is known, write `{plot, skip_reason}`: the developer is told that this size is not checked. Shape, sign and peak position are not enough: a live Ising module plotted a curve 65,000 times too large and passed all 20 tests.

**User journeys.** A tab that works on another tab's result gets one `ui_contract` case that walks the whole way with one shared `storage`: choose the source, press the first tab's action, refresh and press the second tab's, and assert on what it shows. One case per kind of source (built-in, uploaded file) and, when a setting changes the data (a split), per option. Never start halfway by calling the engine or filling `storage` by hand: 70 tests passed that way while a tab failed for every uploaded file. To give a `FileInput` a file in a test, set `widget._property_values["value"]` to the base64 text (`value` is read-only).

**Curves drawn to be compared** (truth against model, a fitted line against data) get one `ui_contract` case that reads both from the plot's source: same x values, same starting point, and close where they should agree. Two live tabs passed every test while a "fitted growth line" lay flat under rising data and a forecast from t = 0 was scored against measurements from t = 21.

**Going from one result to another.** A tab with a run picker gets one `ui_contract` case that fits runs of different kinds (another number of states, an uploaded file), chooses each in turn and presses the action twice with other settings: every time the plot shows the chosen run, and a run or input that fails leaves no old curve. A live tab drew each run correctly once, then kept the last run's curve for every Lorenz run.

**Teammates add tabs at the same time.** A test checks its own part and never the whole module's make-up: `assertIn("Predict", titles)`, not that Predict is the last tab, that there are six tabs, or that the module has exactly these files. Write no criterion that says so either.

**UI edge cases.** Test or predict with no trained model; double click on train; delete the selected run; switch tabs before any run; two sessions do not share state; upload then clear.

A change to the display only needs no `oracle_checks`: leave the list empty rather than invent one. Where a drawn curve is compared with a formula's peak or end point, allow for the step between its points.

Include at least one edge case per layer used. Write failing-condition assertions, not only happy paths. Determinism: fix every seed.

**Rules from real runs.** Write cases the module can pass: derive numeric thresholds from the oracle's tolerance with margin, and report a criterion you think unreachable as a risk instead of encoding it as a hard assertion. Use only `unittest` (no `pytest`). A passing unit suite does not prove the app opens: the platform loads the entry as a Bokeh app and renders every page after the tests, so UI contract tests must build every tab with real Bokeh models and register its callbacks.