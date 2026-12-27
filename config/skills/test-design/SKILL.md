---
name: test-design
description: Test layers, the edge-case catalogue for data and ML modules, and headless UI testing.
owner: tester
---
# Test design

Map every case to criterion IDs: each case lists at least one (an edge case lists the criterion it protects), and every criterion has a case, a manual or visual one too (a case in `not_runnable` with the steps a person follows). Choose the cheapest layer that can prove the criterion.

**Layers.** `engine` (pure functions, stdlib unittest), `scientific` (oracle comparison), `ui_contract` (build each tab headlessly: `layout, actions = train_tab_layout(engine, storage)`; set widget values found with `layout.select_one({"type": Slider, "title": ...})`, press a button with `actions["train"]()`, then assert on storage, sources and status; a test that asserts a result must perform the action first), `smoke` (the full app builds), `browser` (real rendering and WebSocket; needs a running server, list it in `not_runnable` when unavailable).

**Data edge cases.** NaN; infinity; duplicate or decreasing time; fewer rows than the minimum; one column only; constant column; non-numeric cell; column mismatch between files; oversized upload; extreme noise; very small sample.

**Model edge cases.** Threshold so high the model is empty (valid, must not crash); simulation divergence (must raise, not return zeros); extreme hyperparameters; the same seed reproduces the result; pooled trajectories are differentiated separately.

**Defaults work.** One `ui_contract` case per tab: with the default settings, pressing the tab's action fills its main plot with data that is not constant (a flat line at an equilibrium is a failure) and leaves no error in the status. The platform also opens the built app in a browser, presses each tab's buttons and fails the review on any server error.

**Magnitudes.** Every plot of the `ui_spec` that is not an image gets one entry in `magnitudes`: `{plot, case_id, at, expected, tolerance}`, where the case pins the plotted value at a known point with units (a closed form, a limit, or an order of magnitude: susceptibility per spin of a 16x16 lattice peaks near 5 to 20, not 400,000). The case reads the value from the plot's data source after the action (`layout.select(...)`), so it covers what is drawn: a test of the engine alone passed while the tab drew another reference line than the criterion. The check guards against a value ten times off, so its tolerance is wide (a factor of two, or 20%); ask for tight agreement only where the two are equal by definition, never because one is close to the other (ridge with a small penalty is not least squares). One case may serve several plots. When no value is known, write `{plot, skip_reason}`: the developer is told that this size is not checked. Shape, sign and peak position are not enough: a live Ising module plotted a curve 65,000 times too large and passed all 20 tests.

**UI edge cases.** Test or predict with no trained model; double click on train; delete the selected run; switch tabs before any run; two sessions do not share state; upload then clear.

Include at least one edge case per layer used. Write failing-condition assertions, not only happy paths. Determinism: fix every seed.

**Rules from real runs.** Write cases the module can pass: derive numeric thresholds from the oracle's tolerance with margin, and report a criterion you think unreachable as a risk instead of encoding it as a hard assertion. Use only `unittest` (no `pytest`). A passing unit suite does not prove the app opens: the platform loads the entry as a Bokeh app and renders every page after the tests, so UI contract tests must build every tab with real Bokeh models and register its callbacks.