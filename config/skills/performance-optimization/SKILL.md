---
name: performance-optimization
description: Compute and rendering efficiency for interactive Bokeh modules, based on measurement.
owner: builder
---
# Performance optimization

Decide the strategy in the design; measure later. Never claim a speed you have not measured.

- **Compute once.** Derivatives, feature matrices and splits are computed once per run and cached in the run's storage entry, not on every callback.
- **Bound the work.** Enforce the data size and hyperparameter limits from the research brief with a visible message, so no input can make a callback run for minutes.
- **Vectorize.** NumPy over Python loops; no per-row DataFrame operations.
- **Choose inline vs background.** If the fit fits `max_train_seconds` comfortably, run inline (`background_training: false`). Otherwise train in a worker and publish results via `add_next_tick_callback`; never mutate Bokeh models from a worker thread. Handle double clicks, stale results, failures and timeout.
- **Render cheaply.** Update `ColumnDataSource.data` in one assignment. Toggle renderer `visible` instead of redrawing. Downsample traces above about 5,000 points for display only.
- **Keep sessions small.** Cap stored history; drop heavy arrays that can be recomputed.

Record the chosen strategy and its limits in `performance`.

**Fitting an ODE or simulator to data.** `scipy.optimize.least_squares` on log parameters, `solve_ivp` with rtol 1e-8 and atol 1e-10, `diff_step` about 1e-4 (a finite-difference step below the solver error gives noise, not a gradient), and two or three starts. Bootstrap or repeated refits start from the first fit, one start, `max_nfev` about 50; their tests use few resamples.
