# Overnight report: 15 to 16 December 2026

Goal for the night: agents get past errors on their own and build a complete MVP module from one prompt, and the
developer never ends up at "error, press retry". Budget for this round: $10. Every run is described in
[docs/test-campaign.md](../test-campaign.md), section "Self-healing round".

## 1. What was done

- About 35 real builds on a separate server (port 8091, scratch data); the live `var/` was never touched.
  - New modules: digital twin, Bayesian optimization, PINN heat, PCA, decision trees, k-means, SEIR, Gaussian process, logistic regression, Fourier, Monte Carlo, enzyme kinetics, SIR, gradient descent, Kalman filter, damped pendulum, heat equation, MCMC, Bayesian linear regression.
  - Features added to existing modules: SINDy + smoothing, PCA + noise, ZECC (uploaded zip), SIR + vaccination.
- Every error caught became a platform fix or a skill rule, with a regression test.
  - 32 commits on `main` (including the morning work in section 2b), since merged with the frontend's wording branch and pushed (`5d737ea`).
  - 187 tests; the whole suite passed at least twice in a row after every change.
- The experiment you asked for, on one topic (Lotka-Volterra): (A) a simple module and then features, against (B) the complex module from the start.

| Path | Result | Cost |
| --- | --- | --- |
| A1: simple module | built, 20 tests, 3 tabs | $0.13 |
| A2: three features added to A1 (bootstrap CIs, phase plane, forecast with an uncertainty band) | built, 46 tests, 5 tabs | $0.15 |
| B: everything in one prompt, old code | failed: the bootstrap test timed out, then a single-seed coverage test kept failing | $0.29 |
| B continued after the fixes | the right criterion question was asked; once accepted it built, and the visual round also centred the app | $0.34 for the whole run |
| B2: everything in one prompt, new code | built first time, 20 minutes, only 2 repair rounds | $0.16 |

**Conclusion:** after the fixes, a complex one-prompt module builds, and more cheaply than going step by step. B's
first failure was not the model's: the platform did not show the Builder which line a timeout spent its time on, and
the criterion question was never asked.

## 2. What improved

**What the agents now handle without you:**

- **Errors hidden in the page:**
  - A handler that caught its exception and wrote it into a status Div left the tests seeing only "None". During checks a hook now prints that error with its traceback, and the Builder fixes the right place.
  - Output printed during a test no longer hides that test's result.
- **Self-fix loop:**
  - Remembers the diagnoses it tried, so it does not repeat them.
  - A new cause for the same failure earns another round, up to six.
  - A timeout reports the line that was running when it stopped.
- **No more "retry" or "start over" UI:** every failure card offers only "Keep going" or "Keep going with a hint", continuing from where it stopped with the files kept. A run continues automatically up to four times.
- **Layout (as you asked):**
  - The app is centred and spans the page (up to 1440 px); time plots are wide enough for the whole trajectory.
  - The browser measures each plot's width and how far off centre the app is. A squeezed or off-centre app is fixed and measured again, and the Designer looks again after each fix.
- **QA no longer wrongly strict:**
  - A passing test counts as evidence.
  - A minor defect never changes the verdict.
  - Tests named after a plan case, or naming the criterion in their docstring, are tied to the right criterion.
- **Fixed overnight:**
  - A visual fix that leaves the app blank in the browser (MCMC: "invalid color array") is undone automatically, back to the version that drew.
  - The Designer no longer asks to translate the Vietnamese text on the file-picker button: the browser draws it in the machine's language and no module code can change it.
- **JSON reading:** a stray `}` at the end of a Researcher reply no longer breaks that step.
- **The test suite's old intermittent failure:** requests sent right as a run finished were refused. Fixed.

**Result:**

- Most modules build from one prompt with nothing from you beyond approving the plan and answering specialist questions.
- Each module costs about $0.10 to $0.22.

## 2b. Morning of 16 December (after "finish what's left")

- **A colour read from a column of numbers left the app blank:** the MCMC module was blank because
  `scatter(..., color="density")` took its colour from a column of numbers. BokehJS only says "invalid color array",
  naming neither plot nor column, so three visual fixes guessed the wrong file. Loading the app during the checks now
  finds this and fails with the plot, the property, the column and the fix (`linear_cmap`).
  - **Proven on a live run:** a burn-in slider added to MCMC ($0.12). The check caught the old bug, the Builder fixed
    it, the app draws again with no console error, and the Designer had nothing to fix.
  - The feature run before it (comparing two chains, $0.09) showed the problem: it "built" but the app stayed blank.
- **A feature's undo was wiped:** the visual fix and the test-gap round erased the feature's snapshot, so a feature
  undone after them went back only in part. Each step now keeps its own snapshot; the regression test fails on the old
  code and passes on the new.
- **Builder prompt budget:** 2,191 down to 2,154 tokens (repeated rules removed). A contradiction was fixed on the way:
  the skill said to name tests after the criterion, the build prompt after the plan case. Tests are now named after
  the case, with the criterion IDs in the docstring.

## 3. Still to do

- **Restart your server (port 8080)** so it runs the new backend code.
- **Not yet proven on a live run:** undoing a visual fix that breaks the app, and the file-picker text filter; both
  have regression tests only (the two morning runs did not hit those cases).
- **Prompt budget:** the Builder has 46 tokens left (2,154 / 2,200) and the Researcher 19 (2,181). More rules need
  more trimming first.
- **For the developer, by design:**
  - approving the plan;
  - answering a criterion question when the Builder thinks a threshold cannot be reached;
  - manual checks, such as reading the text on the page.
- **Worth doing next:** the visual round allows at most two fixes. The Designer sometimes leaves a minor issue (four
  confidence intervals on one axis, for example); the new plot-design rule is probably enough, but worth reviewing.

## 4. API usage (updated 16 December, 09:35 EST)

| | Amount |
| --- | --- |
| Total since the project started | **$7.03** (979 calls) |
| This self-healing round | **$5.70 / $10** (this morning added $0.21) |
| By model, total | Sonnet $3.27, Haiku $3.75 |

## 5. A new prompt, never tested

Use it as written in the UI:

> Teach the logistic map and chaos: a bifurcation diagram over r, the Lyapunov exponent across r (negative where the
> orbit settles, positive where it is chaotic), recovering r from a noisy time series, and a forecast horizon tab that
> starts two orbits a tiny distance apart and shows how fast they separate.

This topic has never been built. It tries new things: a plot of thousands of points (the bifurcation diagram), a
quantity that changes sign (the Lyapunov exponent), estimating a parameter of a chaotic system, and a tab that
compares two trajectories over time. The time plots must span the page, so it also checks the new layout rule.
