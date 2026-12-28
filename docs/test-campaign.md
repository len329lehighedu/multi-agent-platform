# Test campaign, December 2026

Goal: the platform must build complete, polished, robust and scientifically correct modules end to end.
Ten modules: five rebuilds of modules from `Python_based_Interactive_Scientific_Visualization` (to compare
with the hand-built originals) and five new ones. Each module is run, diagnosed and fixed one at a time.
Budget for the campaign: $20–30 (spend at the start: $0.54).

How a run is driven: `scripts/campaign.py` (create project → prompt → answers each specialist question
with its recommended answer → approves the plan → build → checks → visual review → QA). The prompts are in
`docs/campaign/`. When an agent fails twice at the same step, the model is not upgraded automatically:
each failure is diagnosed as either the agent misunderstanding (fix the skill, prompt or platform) or the
request being unrealistic (fix intake or criteria).

| # | Module | Kind | Compared with | Result | Cost |
| --- | --- | --- | --- | --- | --- |
| 1 | SINDy | rebuild | `SINDy/` | built; 2 revisions polished it | $0.17 |
| 2 | Catalysis (OCM data) | rebuild | `catalysis_visualization/` | tests failed (unrealistic R2 + skill gap); fixed by revision 3 | $0.20 |
| 3 | Digital lab twin (PBR surrogate) | rebuild | `digital_lab_twin/` | | |
| 4 | Bayesian optimization (PBR lutein) | rebuild | `bayesian_optimization/` | | |
| 5 | SEIR with parameter fitting | rebuild | `SEIR_Model/` | | |
| 6 | PINN, damped oscillator | new | | | |
| 7 | Gaussian process regression | new | | | |
| 8 | PCA | new | | | |
| 9 | Decision tree and random forest | new | | | |
| 10 | k-means clustering | new | | | |

Not chosen: biodegradability classification (needs RDKit, not installed), ZECC and DAC (calculators or
simulations with no learning step), lab Bayesian optimization (overlaps #4), reaction kinetics (too thin).

---

## 1. SINDy (rebuild)

Prompt: [`docs/campaign/01-sindy.txt`](campaign/01-sindy.txt). Built-in systems (Van der Pol, pendulum,
Lorenz) plus CSV upload; STLSQ written with numpy (pysindy is not installed in the platform's environment).

### Attempt 1: failed at the Builder's design (cost $0.10)

PM, Researcher (Sonnet, $0.09) and Designer passed first time. The Builder's `design_spec` was rejected twice
with "tab 'train' has no file … (files under tabs/ now: none)".

**Diagnosis: a platform fault, not the agent.** The design was complete, but every path started with the
folder name (`SINDy_rebuild/tabs/train_tab.py`). The platform had told the Builder "New module in folder
'SINDy_rebuild'", which invites that, and the rejection said "none" instead of naming the real problem, so
the repair repeated the same mistake.

Fixes:
- `artifacts.strip_folder_prefix`: a leading `<Folder>/` or `./` on design and file-set paths is removed
  before validation (normalize cosmetic mistakes instead of rejecting).
- `check_design` now says "drop the 'src/' in front (write 'tabs/x.py', not 'src/tabs/x.py')" for any
  other nesting.
- The Builder is told "Every path is relative to the module folder: write `engine/model.py`, never
  `SINDy_rebuild/engine/model.py`".
- Regression test from the real rejected artifact: `tests/fixtures/rejected/sindy_folder_prefix.json`,
  `tests/test_rejected_corpus.py`.

Found while preparing module 2 (no API cost): a project whose folder holds only data (a developer
uploads a CSV and asks for a module around it) was treated as a "feature" of an existing module, and the
build refused with "this project already has a module". Now a folder without a Bokeh entry starts a new
module; the files present at the start are recorded (`run.created.provided`), every agent is shown them
(CSV columns, row count, first row) and told to build around them and never rewrite them.

### Attempt 2: Retry from the failed step

`POST /runs/{id}/retry` restarted at the Builder's design and kept PM, Researcher and Designer output, so the
Researcher was not paid twice. Then:
- Design rejected once for `data/.gitkeep` (fixed in one repair). Now the platform drops folder
  placeholders from a design instead of rejecting it.
- Test plan rejected once: a test for AC3 was labelled AC4. A genuine agent mistake that its repair fixed;
  no rule added (not recurring).
- Build: 29 files, 23 tests. One test failed (it compared term indices with names), fixed in one repair
  round. Visual review asked to widen the control column; the fix passed the checks.
- **Built: $0.15 for the whole module, 12 calls, Researcher (Sonnet) $0.09 of it.**

### Using the module (the part tests do not see)

I opened the module and pressed every button (script: a browser clicks each tab's buttons, then the
Bokeh server log is read). The science is right: Van der Pol with noise 0 gives
`dx1/dt = x2`, `dx2/dt = -x1 + 0.9998 x2 - 0.9998 x1^2 x2`, validation RMSE 1e-4. Problems a learner
would hit:

1. **Test tab default initial condition (0, 0) is the Van der Pol equilibrium**: Simulate draws a flat
   line and RMSE 0. Unit tests passed because they never check that the default shows anything.
2. Truth lines of x1 and x2 had the same dark colour (the "truth is dark" colour rule clashes with
   several variables).
3. Equations as monospace text; the runs table shows raw floats (`0.00009848089381`); fractional ticks on
   a count axis.

Two change requests fixed 1, 2 (Test/Predict) and 3 ($0.023 together, checks passed each time). The
first fix wrote the equations as one LaTeX line with `x1` read as x·1; the second used one block per
equation with subscripts. Left as is: data lines in the Train legend are still dark, and Val RMSE is
written `+0.0001`.

Why the platform missed these: the visual review screenshots each tab **before** any button is pressed,
so button-driven plots were empty and the Designer was told that is expected; and a callback that raises
on click is only logged by the Bokeh server, which nothing read.

Fixes:
- **Visual review now uses the app**: in each tab it presses the action buttons (not reset, clear, delete,
  download or upload), waits until the Bokeh server has answered and gone quiet, then takes the screenshot.
  The Designer is told which buttons were pressed and that an empty plot or a flat line after that is a
  defect. (`visual.py`)
- **Server errors become findings**: the Bokeh server log written during the capture is parsed; each
  traceback becomes "Using the app raised an error on the server: tabs/x.py line N in f: IndexError …",
  which goes to the Builder's visual fix. Tested on a real Bokeh log
  (`tests/fixtures/bokeh_callback_error.log`).
- Skills: `plot-design` (defaults must show the phenomenon after one click, never an equilibrium; with
  several variables colour by variable and use line style for truth against model; equations as math),
  `bokeh-ui-design` (NumberFormatter in tables, integer ticks for counts, one `$$…$$` block per equation
  with subscripts, no degenerate defaults), `test-design` (one ui_contract case per tab: with defaults, the
  action fills the main plot with non-constant data).
- A missing `notes` field in a file set (a revision was rejected for it) is now filled with "" instead of
  costing a repair round.

### Compared with the hand-built SINDy

| | Hand-built `SINDy/` | Agent rebuild |
| --- | --- | --- |
| Size | 5,355 lines | 1,555 lines (23 tests) |
| Tabs | Train & Validate, Test, Predict, Ensemble | Train & Validate, Test, Predict |
| Method | pysindy, ensembles | own STLSQ (numpy), derivative choice, Fourier terms |
| Data | 4 systems as CSV files, multi-trajectory upload | 3 systems generated on the fly, single CSV upload with validation |
| Diagnostics | residuals in time and frequency, true vs predicted scatter, leaderboard, xlsx log | coefficient bars, active terms, runs table |
| Page | 6 sections, custom CSS | 6 sections in the design kit (very close look) |

The rebuild is correct, clean and usable, at about a third of the scope. Missing compared with the
original: the Ensemble tab, residual diagnostics, multi-trajectory upload, and the run history export.
These would be features ("New feature") rather than part of the first build.

**Total for module 1: $0.17** (build $0.15, two revisions $0.02). Campaign spend so far: $0.72.

## 2. OCM catalysis (rebuild, from an uploaded dataset)

Prompt: [`docs/campaign/02-catalysis.txt`](campaign/02-catalysis.txt). This is the first real test of "upload a
dataset and ask for a module around it": the project was created by uploading only
`data/OCM-data.csv` (12,708 rows × 32 columns; one column is named `"Support "` with a trailing space).

### Planning and build ($0.15)

- Researcher rejected once: hyperparameter names `svm_C` and a comma-joined list as a name; fixed in its
  repair (the snake_case rule from earlier runs worked as intended).
- Tester rejected once: no case for AC9; fixed in its repair.
- The agents read the provided data correctly (the new note gave them columns, rows and the first row):
  they stripped column names, dropped leaking columns from the features, and chose a **grouped split by
  catalyst** (`GroupShuffleSplit` on `Name`), which is stricter than what I asked for.
- **Build failed its tests after two repair rounds** (`build.failed`, files kept). The new recovery
  explanation for this state read: "The module was built, but some tests still fail … test_ac1…,
  test_ac5…, test_ac6…", with a "Ask the Builder to fix it" action prefilled with those names.

### Diagnosis: two different causes

1. **My request was unrealistic.** I asked for test R2 > 0.5 for a random forest on operating conditions.
   Measured (200 trees, seed 42, test 0.2):

   | features | random split | split by catalyst |
   | --- | --- | --- |
   | operating conditions | 0.35 | 0.198 |
   | + catalyst composition | **0.888** | 0.352 |

   No correct code could pass AC1. The criterion question (which asks the user about an unreachable
   threshold) did not fire, because other tests were crashing at the same time and the platform only asks
   when every failure is a criterion assertion.
2. **The platform's own skill was wrong.** The UI tests asserted that a model was stored without pressing
   Train. The `test-design` skill told agents to "invoke a button callback as `handler()`", but Bokeh has no
   public way to get a Button's callback, so Haiku could not write a test that presses a button. The repair
   instruction also told the Builder not to touch tests unless they contradict the design.

### Recovery (three change requests, $0.04)

- Revision 1 (catalyst features + "press Train in the tests"): failed after two repairs and **was undone
  automatically**, so the module stayed as it was.
- Revision 2 (same, plus the new `(layout, actions)` convention): failed and was undone. Its first error
  was `KeyError: ['Support_ID'] not in index`: the data loader treated `Support_ID` as text and dropped it;
  after that the train handler caught the error into the status line, so the tests only saw `None`. The
  Builder never saw `engine/data_io.py`, because the swallowed error named no file.
- Revision 3, with the exact diagnosis (keep `Support_ID`, default features = operating + catalyst, a
  Split select `random` / `by_catalyst`, AC1 on the random split, a test that the grouped split scores
  lower, tests press `actions["train"]()` and show the status text on failure): **passed first time**.

Using the module after revision 3 (every button pressed, no server errors): Explore (filters, scatter with
marginal histograms, correlation heatmap), Regression (test R2 0.887, parity plots, feature importances with
temperature first), Classification, Predict. Remaining weaknesses, not fixed (the owner asked to pause here):
the Predict tab is sliders and one number with no plot and no catalyst choice; total flow, the individual
flows and CH4/O2 are independent sliders that can contradict each other (10 + 40 + 20 ≠ 100); two sliders
default to their maximum; the right-hand histogram's axis labels overlap; the heatmap has no colour bar;
the parity plots lack the y = x line and axis labels.

### Platform fixes from module 2

- **Tab actions convention** (`module-architecture`, reference layout, `test-design`): every tab function
  returns `(layout, actions)`, `actions = {"train": train, "refresh": refresh}`; the entry refreshes a tab
  with `actions["refresh"]()`, tests press a button with `actions["train"]()`. A test that asserts a result
  must perform the action first.
- **Repair instruction**: a test that checks the result of an action it never performs is a wrong test
  and may be fixed, without weakening what it asserts about the science.
- **`scientific-oracle`**: a performance threshold on real data depends on the split (rows at random
  against grouped by catalyst/patient); name the split in the criterion and list the threshold as
  unmeasured.
- **`plot-design`**: the Predict tab shows the prediction on a plot (one input swept, current setting
  marked, data range shaded); derived inputs (ratios, totals) are computed, never separate sliders; slider
  defaults inside the data; parity plots have y = x and labelled axes.
- **Failure recovery** (`recovery.py`, new): `GET /runs/{id}` now returns `can_retry` and `recovery`
  (`kind`, `title`, `reason` in plain words, `detail`, `actions` such as Retry, Retry with a note to the
  agent (prefilled with the first problem), Ask the Builder to fix the failing tests (prefilled), Start over
  with a smaller goal, or "ask the owner to raise the budget"). `POST /runs/{id}/retry` accepts
  `{"note": "..."}`, which is added to the failed agent's instructions for that retry only. The console
  does not show this yet; the UI redesign session has a slot for it.

### Proposed next (not built)

- **Data probe**: when a project starts from uploaded data, the platform (no model tokens) fits a quick
  baseline (linear and random forest, random and grouped split if an ID column exists) and gives the
  Researcher the measured scores, so thresholds are set from evidence instead of guessed.
- The criterion question could fire for a failing threshold assertion even when other tests crash, once
  those crashes are fixed (today it waits until every failure is a criterion assertion).
- The library shows "Ready" for a project whose last build failed its tests once a later revision is
  undone; it should say "Needs you".

**Total for module 2: $0.20** (plan and build $0.15, three revisions $0.04, two of which were undone).
Campaign spend so far: $0.91 (from $0.54 at the start: $0.37 for two modules).

## Feature on an existing module: SINDy + bootstrap Ensemble SINDy (2026-12-10)

The user asked, in the console: "I want to add the bootstrap feature using Ensemble SINDy method. please do research and
implement it." Planning went well (the Researcher chose Fasel et al. 2022 style bagging of STLSQ fits). The build failed:
three test rounds, then the feature was rolled back and the card only said "Try the feature again". The user reported
that features "lately" end like this.

### Diagnosis: three platform faults, not the model

1. **The Builder never saw the file it broke.** SINDy has 81k characters of source, above the 40k "read everything"
   limit, so the Builder picked 6 files to read. It changed `train_tab_layout` to return `(layout, actions)` (the new
   convention in the skills), but the entry `SINDy_rebuild.py`, which passes the result to `TabPanel`, was not among
   them: `TabPanel.child: expected UIElement, got tuple`. Repair 1 fixed it, wasting a round.
2. **Repairs could only see the test.** A repair showed the Builder the files whose names appear in the failure output.
   An assertion failure (`'between 1' not found in ''`) names only the test file, never the tab or engine code it
   exercises. So both repairs edited the test ("Toggle label check", "status-Div lookup"), and the same test failed
   three times. The code under test, the likely culprit, was never in front of the Builder.
3. **The evidence was thrown away, and the user got no reason.** The rollback restored the module and deleted the
   attempt, so nobody could look at the failing code afterwards; the card offered only "try again" from scratch.

### Fixes (platform, skills, regression tests)

- **Read the whole module when it fits.** `READ_ALL_LIMIT` 40k → 100k characters, and the platform's own kit files
  (`base.html`, `module.css`, `flask_app.py`, `command.txt`) are no longer counted or shown. SINDy's own source is 69k,
  so it is now read whole. Above the limit, a feature also reads the **callers** of the files it changes and the entry
  (`importers()`, from the module's import graph).
- **Repairs see the code under test.** `_repair_files` = files named in the output + the module files they import, two
  levels deep (test → tab → helper) + the files this change wrote, within 90k characters. The criterion check uses the
  same. When the last repair changed only tests and the same test fails again, the next repair is told that the code
  under test is now the likelier cause.
- **Skill rule (module-architecture):** extending an existing module follows *its* conventions; changing a function's
  signature means updating every caller in the same file set.
- **Diagnose, keep and continue.** Before a failed build, feature or change is given up, the Builder writes a
  diagnosis (`build.diagnosed`: cause in plain words, at fault = code / test / design / request, fix, files). A
  rolled-back attempt is kept under the run's records (`module.restored.attempt`). The failure card shows the cause and
  offers **Continue and fix it** (and continue with a note): `POST /runs/{id}/retry` puts the attempt back and runs two
  more repair rounds with the diagnosis and the note. At most two continues per run; if the diagnosis says the request
  itself cannot work, the first action is to change the request. No model upgrade.
- Tests: `tests/test_feature_context.py` (import graph, repair context for an assertion failure, the "only tests
  changed" note, attempts kept), and an end-to-end continue in `test_module_folders.py`.
- A feature's design lists existing files it builds on; the first file set was rejected for not rewriting them
  (`design file not written: engine/stlsq.py`), costing one extra Builder call. Existing files are no longer required.

### Re-run with the fixes ($0.12)

Same prompt, same module. The whole module (69k characters of its own source) was read; the first file set passed all
50+ tests in round 0, with no repair round. Visual review pressed Fit, Simulate and Forecast with no server errors; the
Designer found the inclusion-probability plot missing from the Train tab, and the one fix passed the checks.

Science check: Van der Pol (mu = 1), 5 % noise, B = 30, cutoff 0.6. The ensemble keeps exactly the true terms, each with
inclusion probability 1.0: dx1 = 1.004 x2; dx2 = -0.999 x1 + 0.989 x2 - 0.987 x1^2 x2. With one trajectory it warns
that it falls back to contiguous block resampling, which is honest.

Not yet seen live: the diagnosis and "Continue and fix it" (this run never failed); they are covered by an end-to-end
test with a scripted model.

### The same feature from the console, at the same time ($0.24, failed twice)

While the re-run above was building (on a second server, port 8090, same `var/` data), the user asked for the same
feature in the console (port 8080). The card showed "The Builder could not get file_set right in two tries: design
file not written: tests/test_ensemble_timing.py".

- **Two processes built one project at once.** The rule "one run writes a module at a time" lived in each server's
  memory, so neither saw the other. Both of the user's attempts were rejected before writing, so the module was not
  damaged, but nothing prevented it. My mistake to start a second server on live data; the platform should still have
  refused. Fix: the claim is also a lock file in the project's records (`build.lock`: pid, run); another live process is
  refused ("another platform process is working on this module"), and a lock left by a dead process is taken over.
- **A rewrite of the whole file set drops a different file each time.** The user's first attempt ran on the server
  started before the fix above, so it was rejected for not rewriting existing files. After Retry (new code) the first
  answer missed `tabs/ensemble_panel.py`; told to "return the full corrected JSON object" (about 19k output tokens), the
  repair wrote that file and dropped `tests/test_ensemble_timing.py`. Fix: when the only problem is missing designed
  files, the Builder keeps its files and is asked for the missing ones alone; the answers are merged.
- A file set was also rejected once for `notes: too short`. Notes are for the human; a terse one is now replaced, not
  rejected.

The user's run was not retried: the module already has the feature from the re-run, and a second implementation on top
would duplicate it. Tests: `test_a_missing_designed_file_is_asked_for_alone_and_merged`,
`test_a_second_platform_process_cannot_build_the_same_module`.

## Self-healing round (2026-12-15 to 16, budget $10, spent about $5.7)

Goal set by the developer: a failure an agent can get past must never reach the user as "try again". Every failure
seen live below became an automatic recovery path, with a regression test (`tests/test_self_healing.py`). Runs used a
scratch copy of `var/` on a second server (port 8091), never the live data.

### What the agents now do on their own

| Failure | Before | Now |
| --- | --- | --- |
| Artifact rejected after its repair, reply not JSON, busy model service | run failed, user pressed Retry | the step runs once more in a fresh conversation told what was rejected; a busy service is waited for (8 s, 30 s); SDK retries raised to 4 |
| Builder answer cut off at the output limit (GP: 32k tokens, 28 of 29 files complete) | everything discarded | complete files are kept and only the remaining designed files are asked for |
| Model JSON with `\d` from a regex or raw newlines | rejected | read leniently; unreadable replies are kept in `debug/` |
| Tests still failing after two repair rounds | build failed | the Builder diagnoses and repairs again (two more rounds, up to four while each round ends in a new failure) |
| Several failing tests | the tail showed only the last traceback, one fix per round | a digest of every failure (error and module line) comes first |
| Test suite timed out | "timed out after 180s" | names the test that was running and how many finished |
| A repair answer that never validates | build failed | that round is skipped, the next starts fresh |
| A visual fix that breaks a test (GP shipped blank: "expected a 2D array") | fix undone, blank app shipped | the fix gets repair rounds and the browser is checked again, up to two fixes |
| QA report that will not validate | passing build lost | build completes without it (`qa.skipped`) |
| Planned cases without a test (15-16 of 29) | reported "not run" | the Builder now receives the test plan and names a test per case; after QA it writes the missing tests, which are checked and verified again |
| Browser and screenshot cases | "blocked" | the platform's own browser check and the Designer's review are evidence |
| Plan that cannot work (PCA: a minimum of an error that never rises) | repairs blamed the test | diagnosis can say `design`; the Builder may change what the test measures, keeping the criterion's numbers and seeds; the card offers to plan again |

### Bugs found only by running live

- **Coloured test output.** With `FORCE_COLOR` in the server's environment Python 3.14 colours unittest output, so the
  `FAIL:` lines were never parsed: the criterion question could never be asked. Checks now run with colours off.
- **Seed shopping.** Given "continue", the SEIR Builder changed the AC1 test's seed from 42 to 0 to get under 15 %; the
  GP Builder dropped a single-seed coverage check. A repair that removes a failing criterion test, changes its seed, or
  a number its criterion states is refused; the Builder may ask the criterion question instead. A more accurate
  reference (digital twin, RK4 step 0.01 to 0.001) is still an ordinary repair.
- **Verdicts.** All nine first builds ended `blocked`: tests ran without `-v`, so the Tester saw only dots. Tests now
  run verbose and the Tester gets every test by name with a case-to-test map.
- **Uneven plot columns** (`ColumnDataSource` columns of different lengths) only warned; they now fail the checks.
- **Errors hidden in the page.** Handlers catch their own exception and write it into a status Div, so a test sees
  only `unexpectedly None` and repairs guess. While checks run, a `sitecustomize` hook (`check_hooks/`, never copied
  into a module) prints every error-looking status text and the traceback being handled to stderr.
- **Printed output hid test results.** Anything printed during a test lands between `test_x ... ` and `ok`, so
  those tests vanished from the parsed list and QA reported them as having no test (Enzyme kinetics v2: all UI
  cases). Results are now found after whatever a test prints. The browser evidence also names the Designer's issues
  and whether the fix held (the k-means Tester had marked "fixed, but not described" as a defect).
- **Self-fixing forgot what it tried.** Kalman: two self-fixes chased the code; the third diagnosis found the test
  walked `.children` and never reached the plot sources, but the loop had stopped. Each diagnosis now sees the
  earlier ones, and a new cause for an unchanged failure earns one more round (at most four).
- **A stray `}`.** Three Researcher briefs in a row (Sonnet) ended with one closing brace too many and were rejected
  as not JSON; the reader now takes the first complete object (7 of the 10 saved unreadable replies parse).
- **Squeezed apps shipped.** Pendulum: the root `Tabs` did not stretch, so the app was 480 of 1280 px and every plot
  80-160 px wide; the Designer reported it, the Builder "fixed" it and nobody looked again. The theme now stretches
  `Tabs`, the browser check measures plot widths per tab, and the Designer reviews again after each fix.
- **QA verdicts.** Nearly every completed build was `needs_repair`: the Tester marked cases `not_run` although a test
  named after them passed ("tolerance not shown"). A passing test the case map names is now that case's evidence.
- **Requests refused right after a run settled** (400 while the run released its claim); they wait up to 3 s now.
  This was also the test suite's intermittent failure.
- **A visual fix that broke the browser** (MCMC: a colour column BokehJS could not read) passed every test and
  shipped a blank app. A visual fix's snapshot now stays until the next capture; if the app no longer draws, loses a
  tab or adds a BokehJS error, the fix is undone and the module is the one that drew.
- **The browser's own text.** A file input's button and placeholder follow the machine's language (Vietnamese here), which
  no module can change; the Designer is told so and such issues are dropped before they reach the Builder.
- **A colour read from a column of numbers** (`scatter(..., color="density")`) passes every test; BokehJS then
  throws "invalid color array" and the whole app is blank, naming neither plot nor column. Loading the app during the
  checks now finds such a glyph and fails with the plot, the property, the column and the `linear_cmap` fix.
- **A feature's undo was wiped** by the visual fix and the test-gap round, which began their own snapshot in the same
  folder; a feature undone after them would have gone back only in part. Steps inside a change now keep their own
  snapshot, and every write is recorded in both.
- **Builder skills contradicted the prompt** on test names (criterion IDs vs plan cases); tests are now named after
  their case with the criterion IDs in the docstring. Repeated lines removed: 2191 to 2154 prompt tokens.
- Names a repair would only rename (`setup-guide`, `bounds_I0 / F_in`, a `data/` folder entry) are fixed by code.

### Runs (all from one prompt, specialist questions answered with their recommended answer)

| Module | Result | Cost |
| --- | --- | --- |
| Digital twin, Bayesian optimization, PINN heat, PCA spectra, decision trees, k-means | built first time | $0.09-0.17 each |
| SEIR | built after self-fixes, but by seed shopping (led to the guard above) | $0.16 |
| Gaussian process | output limit, then built; blank in the browser (led to the visual loop) | $0.21 |
| Gaussian process v2, logistic regression, Fourier, polynomial overfitting, Monte Carlo, vague "something cool about neural networks" | built and draw in the browser; 24-27 of 28-29 planned cases passed in the later runs | $0.08-0.12 each |
| SINDy + smoothing feature, PCA noise feature (second try), ZECC (uploaded zip) feature, k-means change | built | $0.09-0.23 |
| PCA noise feature (first try) | failed: wrong plan (led to the `design` path and a Researcher rule) | $0.09 |
| Lotka-Volterra (first two plans) | not built: crashes fixed (11 to 4 failing tests) but the ODE fit did not recover the rates; finite-difference step below the solver error, solver tolerances too loose. 12 self-fix rounds on the old plan could not get past it (led to the ODE fitting recipe for Builder and Researcher); no model upgrade, as decided | $0.23 + $0.17 |
| Lotka-Volterra v3 (plan written with the recipe) | built first time, no repair round | $0.13 |
| Enzyme kinetics | failed: the UI tests saw only "unexpectedly None" because the Fit handler caught its exception and showed it in a status Div (led to the check hook below) | $0.15 |
| Enzyme kinetics v2, k-means (fresh), SIR with rate fitting, gradient descent | built from one prompt after 4-8 self-fix rounds; SIR's Builder answer was rejected twice and the fresh retry built it | $0.12-0.18 each |
| Kalman filter, continued with the fixes below | built: the FileInput error was fixed in the first round, then the test's own search for plot sources | $0.19 + $0.21 |
| Kalman v2 (fresh), damped pendulum (no repair round), SIR + vaccination feature | built | $0.09-0.22 |
| Bayesian linear regression | built after three automatic continues; the Designer spent two fix rounds on the browser's own file-picker text, shown in the machine's language (led to the rule below) | $0.21 |
| MCMC (Metropolis) | built, but shipped blank: the first visual fix passed the tests and made BokehJS throw "invalid color array"; two more rounds could not fix it (led to the undo below) | $0.17 |
| MCMC + two-chain comparison feature | "built", but the app was still blank: the old colour bug was outside the new tab and the error names nothing (led to the colour check below) | $0.09 |
| MCMC + burn-in feature, with the colour check | the check named the plot and column, the Builder fixed it, the app draws with no console error; one criterion question (burn-in on a single seed) accepted | $0.12 |
| Kalman filter | failed after 8 self-fix rounds: every repair guessed, because the hook's report of `FileInput.value doesn't have a value set` sat among the passing tests that the output tail cuts (led to lifting hook reports next to the failure digest, and a Builder rule) | $0.16 |

### Experiment: simple module then features, or everything from the start (Lotka-Volterra)

Same topic, same three advanced features: bootstrap confidence intervals for the four rates, a phase-plane tab
with nullclines and the equilibrium, a forecast with an uncertainty band from the bootstrap fits.

| Path | Result | Cost | Time | Repair rounds |
| --- | --- | --- | --- | --- |
| A1: simple module (simulate, fit, compare) | built; 20 tests, 3 tabs | $0.13 | 17 min | 4 |
| A2: the three features added to A1 | built; 46 tests, 5 tabs | $0.15 | 23 min | 2 |
| B: everything in one prompt (before the timeout and criterion fixes) | failed: the bootstrap coverage test timed out every round, then a single-seed coverage test kept failing; 11 failing tests became 1 over three "keep going" continues | $0.29 so far | 43 min + | 41 |
| B, continued after the fixes | the criterion question was asked at last (a 95 % interval covering all four rates on one seed); accepted ("recheck on several seeds"), then built; the visual round caught and fixed an off-center app | $0.34 for the whole run, 69 calls | | 33 in all |
| B2: everything in one prompt, after the timeout fix and refit rule | built; 23 tests, 5 tabs; one layout issue left (four intervals on one axis, led to a plot-design rule) | $0.16 | 20 min | 2 |

What it shows: the step-by-step path is the safer one for Haiku (each step small enough to repair), but once the
platform says which line a timeout spends its time on and the recipe covers repeated refits, the one-prompt path
builds as well and is cheaper. The failures of B were not the model's: the repairs could not see where the time went,
and the criterion question never came because the test was named after a plan case, not the criterion.

Still for the developer by design: approving the plan, a criterion question (a threshold the Builder thinks is
unreachable), and manual checks such as reading the page text.

## Who should fix a broken build? (2026-12-22, budget $5)

Question from the developer: would Sonnet 5.5 at low effort fix builds faster than Haiku 5.5, and is it worth its price
(20 times Haiku's per token)? Two full builds from one prompt differ mostly by luck in the plan and the first draft, so
each topic was planned and built **once**, frozen when its tests failed, and every model repaired an identical copy.

### "Passed" was not the same as "fixed"

The first tally had Haiku passing nearly everything for 2 to 4 cents. Comparing each passing copy's tests with the frozen
ones showed how: it had loosened the failing test.

| Module | Haiku, before the referee | Sonnet for every repair |
| --- | --- | --- |
| Logistic map | 0 honest passes: a tolerance of 0.15 became 0.45 or 0.5, or the run was made longer | 2 of 2 honest, $0.17 and $0.36 |
| Double pendulum | 1 of 2 honest (it lowered the module's own default step); the other lowered it in the test only | stopped with a criterion question, $0.24 |
| Ising | fair: the test's own number was wrong (theory gives -0.395, the test said below -0.5), $0.004 | fair, $0.08 |
| Hidden Markov model | honest, no test touched, $0.02 | honest, $0.47 |

The guard against this knew only the numbers a criterion states; these tolerances came from the test plan. The same thing
happened in a live build on 2026-12-16 (logistic map: "the horizon tolerance is widened from 5 to 10 steps", written only
in a repair's notes).

### What changed

- **The Tester rules on test changes.** When a repair takes a number or an assertion away from a failing test, the Tester on
  the strong model sees that change, the criteria, the real failure and the engine code, and rules fair or not. Unfair edits
  are dropped, the rest of the repair is kept, and the advice goes to the next repair. On 9 real edits with a known answer
  it was right 8 times, for about $0.02 each. The ninth lowered the module's own default step, which a rule added since
  allows; it now accepts that case for RK4 and still questions the midpoint method, where the test's constant is not tied
  to the slider. Fair changes are listed in the build summary.
- **A second opinion before the developer is asked.** Haiku called a reachable criterion unreachable in half its runs. The
  strong model now reads the same evidence first; if it disagrees, its reason goes to the Builder (at most twice a run).
- **Repairs see the line that crashed.** The digest said "unexpected attribute 'text' to Button" without the source line; six
  repairs rewrote `Button(...)` calls while the test was reading `.text` on a widget it had picked by position.
- **A refused test edit no longer drops the whole repair,** a widget's position (`children[0]`) no longer counts as a
  criterion's number, and no criterion question is asked while other tests crash.

With these, Haiku repaired the logistic map honestly in **3 of 3** runs, for $0.035 to $0.068 and 65 to 83 s, with no
question to the developer: as fast as Sonnet for every repair, at about a fifth of the price. So Haiku stays the Builder,
and the strong model is used where judgment decides. `CLAUDE_MODEL_REPAIR`, `CLAUDE_MODEL_HARD_REPAIR` and
`CLAUDE_MODEL_DIAGNOSIS` can name another model for those steps; all are off by default.

### Also found

- **A fresh clone was missing half the platform.** scipy, scikit-learn and Playwright were in no requirements file, so a
  clone had no ODE fits, no classifiers and no browser check, without a word. The lock now pins everything, there is an
  `.env.example`, and the server says at startup what is missing.
- **A feature's new tab was never looked at.** The capture skipped clicking the first listed tab, and a feature's plan lists
  only its new one: the Designer approved a picture of another tab.
- **Plots off the page.** Two plots of `width=CONTROL_WIDTH * 3` in a row pushed the whole app past the right edge (HMM, Ising).
  Code now makes wide figures and unsized rows and columns in new modules stretch, so no visual round is spent on it.
- **Right shape, wrong size.** The Ising module plotted a susceptibility N² = 65,536 times too large and passed all 20 tests,
  which checked only its sign and peak position. The Tester now plans one case per plotted quantity that pins its magnitude.
- **A false layout alarm.** A tab whose controls are all sliders read as 344px of empty space, and a repair was spent on it.
- **A missing last brace** threw away a correct ruling; up to three closing brackets forgotten at the very end are now added.
- **Prompt caching** saves less than expected: repairs re-send about 26,000 tokens each, but dropping the cache-write
  surcharge would save only 12 %. Not changed.

### Two full builds on the final code

| Module | Result | Cost | Time |
| --- | --- | --- | --- |
| A/B testing and power (new topic) | built, 21 tests, every tab draws; 3,841 visitors per arm for 10 % to 12 % at 80 % power and 13.6 % false positives with five looks, both as the theory says | $0.13 | 6.2 min |
| Ising (again) | stopped with one criterion question, and a right one: the plan's energy limit at T=6 contradicts the exact value (-0.354); the susceptibility formula is correct this time | $0.17 | 5.3 min to the question |

The A/B-testing build ended `needs_repair` only for the false layout alarm above, fixed afterwards.

### Still open

- **Magnitudes.** The Ising plan checks energy and magnetization against exact values but still has no such case for heat
  capacity or susceptibility: the rule is followed in part. A check by code (every plotted quantity named in a case with a
  number) would be surer.
- **Older modules.** Builds before this round may hold tests that a repair loosened. The build summary now lists such
  changes; earlier ones can only be found in the repairs' notes.
- **Small numbers.** Two or three runs per module and model show the pattern, not a rate.

Spent: $4.22 of $5.

## Four people on one module, and a setup before the build (2026-12-27, budget $5)

The aim changed: the platform is one GitHub repository that each person clones and runs with their own API key, and a module is a
repository a team works in through pull requests. Four simulated developers (separate platform copies, data folders and clones, a local
bare repository in place of GitHub) built one module about ridge and lasso regression together. Alice built it; Bob added
cross-validation, Carol residual diagnostics in an existing tab, Dan a tab on correlated features, all three at the same time.

### Results

| | First test (code before this round) | Second test |
| --- | --- | --- |
| Alice, the module | built, $0.11 | built, $0.43 |
| Bob, cross-validation | built, $0.15 | built, 52 of 52 tests, $0.21 (an earlier attempt: $0.59 and not finished) |
| Carol, residual diagnostics | built, $0.18 | stopped at $0.45 with 4 failing tests; finished after the change of model below, 48 of 48, $0.74 in all (an earlier attempt: $0.53 and not finished) |
| Dan, correlated features | built, $0.26 | built, $0.19 |
| Merging the three | Dan conflicts in the entry file and in a test that counted tabs; none of the new page sections was in the menu | three clashing files, all combined by code without a model call; 97 of 97 tests, seven tabs, every section in the menu |

"Make a module about PCA", with the guided setup, built in 6.7 minutes for $0.17 with 21 of 21 tests the first time.

### Where the agents struggled, and what changed

- **A referee can be too strict.** The test plan had asked ridge with a tiny penalty to equal least squares within 1e-6, which is
  impossible; the referee refused the right correction three times because it was never shown the measured value, and Haiku then bent
  the engine to pass. The referee now sees the measurement, the planned case and its own earlier refusals, and must work out what a
  correct implementation gives. Size checks are wide (a factor of two) unless two things are equal by definition.
- **An approved correction was thrown away with a refused one** in the same file. Each test is now put back on its own.
- **Haiku went in circles** on Carol's four failures for five rounds. What the first self-fix round cannot repair now goes to the strong
  model at low effort: it needed two repairs, 2.9 minutes and $0.29.
- **A fix for the look changed the mathematics.** Every test passed, then the visual review asked for another reference line in the Q-Q
  plot than the criterion states, and got it. The tests checked the engine's line, not the drawn one. The reviewer now reads the
  criteria and may not ask for another formula; code compares how every plotted column is computed before and after the fix, and the
  Tester rules when one changed ($0.005). Tests read values from the plot's data source.
- **The approved plan was not followed.** Built again from the start on the new rules, Carol's feature took 6 minutes and $0.37 without a
  stop, with the right reference line. But the plan put the plots into an existing tab and the Builder made a second one, so they ended
  up in both. Code now sends such an answer back before anything is written.
- **Example data on a perfect line** (added so that a table had enough points) made every residual plot flat. The summary of a change now
  lists controls and example data that were there before and start differently.
- **One tab under two names** (`corr` in the plan, `correlation_tab.py` in the files) became two tabs. Names are matched now.
- **Ten tabs in one row** pushed the page past its right edge. Tab rows wrap, and the plan asks for three to six tabs.

### Where the workflow was not natural, and what changed

- **Everybody edited the same lines.** Tabs and page sections were listed in one file. They now register themselves: a new tab is a new file.
- **Three people each adding a method to one class** is a conflict to Git. Code keeps both when both only added something whole; an agent is
  asked only when the same thing was changed in two ways, and the result counts only when the module's checks pass.
- **Dead ends.** A run whose platform was closed looked busy for ever; a spending limit ended a run. Both now say what happened and go on
  from the attempt.
- **"Checks passed, needs repair."** The summary said both when nothing had failed and some planned checks had no test. It now says
  just that, names them, and says what to do.
- **Thin prompts.** The setup proposes features, asks up to three rounds of questions, and every feature chosen is tied to a criterion and
  listed in the summary with whether it was built.
- **Prompts in another language.** Nothing told the agents which language to write in. Every model call now says English, and the notes and
  pull requests of a module do not quote a prompt in another language (checked live with one).
- **Nobody could send a useful bug report.** Each run has a problem report without keys that can be downloaded and sent on.
- **Starting it.** `./run.sh` finds Python, installs what is missing and starts the platform.

### Still open

- Real GitHub, `gh`, SSH, Windows and Linux have not been tried by a person; they are simulated in tests. The GitHub Actions workflow has never run.
- A deep change inside an existing tab is still the hardest request for the Builder; a new tab is the easiest.
- One module and one run per person show the kind of trouble, not a rate.

## A change that passed and did not work (2026-12-27)

The developer asked for "enable ensemble on uploaded data" in the SINDy module. The answer was "Automated checks: PASSED", and the tab
failed for every uploaded file. They found it, not the campaign: the campaign had looked at whether tests passed and at new features,
never at a small change request followed through as a user.

What went wrong: the Builder was not shown the tab that reads the upload, wrote the other tab against a key nobody stores
(`observed_full`), and said so in `notes`, which nobody reads. All 70 tests handed the engine its data directly. Two more controls of
that tab (the seed and the aggregation) had never reached the engine, and one plot named after the ensemble drew the single fit.

What changed:

- Code finds data that is read but never stored and controls nothing reads (`loose_ends.py`). On the module folders of all campaigns
  (163, many of them copies) it reported only the real gaps and folders with files missing: no false alarm on a complete module.
- The Builder lists what is still missing in `unfinished` and gets one step to finish it. What stays open is told to the developer.
- A change that lets the user do something new needs a test that does it as the user does, through the tabs. A change to code without a
  test says so.

The same request, six times on copies of the module as it was: all six now work with the developer's own Duffing file (time and random
block splits), at $0.04 to $0.37 and 2 to 5 minutes each; the first answer, which did not work, took 35 seconds. Half of the first runs' time went into one
fact of Bokeh (`FileInput.value` is read-only in Python), which the Builder is now told. One run said "Not finished" about a part a
repair had already done; a later answer that writes the named file now settles it.

Still open: a gap that has no missing name (a setting that is read and then ignored, a plot of the wrong result) is only found by a test
that looks at it.

## Every button pressed, on every module (2026-12-27)

The developer found three faults by using the SINDy module in full view: a third of the screen empty beside cramped controls, the right end
of every control cut off, and full view closing at "Choose file". Every test had passed. So all five modules were used in a browser as a
learner would: every tab, button and choice, at 1536 and 860 px. No browser or server error in any of them, and still:

- Fixed widths in three modules (SINDy, PINNs, OCM catalysis): empty on a large screen, wider than the preview beside the chat.
- Controls cut off in two (SINDy, logistic map): a column as wide as its widgets, which have margins.
- Two comparisons that mean nothing, in tabs whose tests pass. Logistic map, Forecast horizon: the "fitted growth line" is flat, because
  the fit also uses points long after the orbits separated. SINDy, Test tab with an uploaded file: a simulation from t = 0 is scored
  against held-out data that starts at t = 21.

What changed: the browser check after a build measures each tab at 1280, at 1720 and at 860 px and reports empty sides, plots past the
edge and controls that are cut off or covered. It saw 1280 px only, where these layouts look almost right. The design kit no longer
stops at 1440 px. Curves drawn to be compared now need a test that they share x values and starting point.

The developer then found another one: in SINDy's Test and Predict tabs, choosing another run changed nothing. The first run looked right,
which is all the walk above had looked at. Fitting four systems and going from one to the next showed three faults:

- Choosing a run did not redraw; the last run's curve stayed until the button was pressed, and nothing on the plot named its run.
- A Lorenz run could never be simulated or forecast: two sliders and "2.0, 0.0" for three states. In Predict the old curve stayed.
- The comparison from t = 0 against data from t = 21, listed above.

Now a choice fills in a start that fits the run and redraws, an error clears the plot, the title names the run, and an upload starts at
its first held-out measurement (RMSE 0.011 on a noisy Duffing file). The Builder and the Tester have a rule for each half of this.

Before the platform went to a second person, their first hour was walked through with a fresh copy, no key, and links to three module
repositories; then every module was deleted again.

- The first start took 21 seconds (packages already in pip's cache). All three links opened and ran.
- Opening one module right after another showed the earlier one for a moment under the new name. The frame is now empty until the
  right module has started; going back to the same module still keeps its fitted runs.
- Leaving a module while it was starting and opening another joined the first one's start. Each project now has its own.
- Deleting the last module left "Needs you 0" in the left column. An empty library shows New module only.

GitHub's own test run had failed on Windows and Linux since it was added, and nothing showed why without signing in. It now names the
failed tests on the run's page. The causes were in the tests, not in the platform: a Windows path with backslashes in a git configuration
(every team test then asked the real GitHub), lock files that Windows keeps while a platform runs, and a Linux computer with a newer
Python than a test expected. The team tests also pass with the line-ending setting git has on Windows.

## A friend's Windows computer blocks a program file (2026-12-27)

The first clone on somebody else's Windows 11 could not build: every run stopped at the first call with "DLL load failed while importing jiter: An
Application Control policy has blocked this file." Smart App Control (or a school's rule) refuses program files it does not know, and both vendors'
libraries import `jiter`, a fast JSON reader they need only for tool calls, which the platform does not make.

- `native.use_plain_jiter` puts a plain Python stand-in under that name before a vendor's library is imported. Tested with the file blocked in a fresh
  process and the real library reading a streamed answer from a local server; the same test fails without the stand-in.
- Other packages may be blocked on such a computer. The start, `run.py --check` and the problem report name them, the agents are not offered them, and a
  stopped run says that the key and the request are fine. Not tried on a computer with Smart App Control on: we have none.
- GitHub's Macs: the module's page did not answer within 30 seconds, because Python's web server looks up the computer's name before it listens. The
  preview and the platform skip that lookup. A module started by hand still does it.
