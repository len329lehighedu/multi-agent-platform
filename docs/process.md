# Platform process

No agent builds anything until a project plan exists and the user has approved it.
This document describes the planning phase that is implemented today and the
gate that the build phase will require.

## Roles

| Role | Owns | Artifact |
| --- | --- | --- |
| Project Manager | Scoping, routing, the final plan | `task_spec`, then `project_plan` |
| Researcher | Model, inputs, hyperparameters, algorithm, packages, scientific oracle | `research_brief` |
| Designer | What the learner sees: page sections (outline), each tab's controls, plots and reading order | `ui_spec` |
| Builder | File structure, engine API, train/test/predict separation, performance; then the code | `design_spec` |
| Tester | Test cases, edge cases, oracle checks (later: the QA report) | `test_plan` (later `qa_report`) |

The agents are a team. The Project Manager leads: it plans the work, passes accepted artifacts on, reviews the plan against
the user's own words before anybody approves it, and accepts the finished work by the code, not by anybody's report. A
specialist whose part depends on a colleague's asks them (`colleagues.py`): the colleague answers, and corrects their own part
when the question shows that it is wrong. A correction passes the same checks as the part did; after the plan is approved,
parts are only explained, not changed. When a repair does not help, the Builder can ask in the middle of its work, and before
the next try the Tester says what the tests should ask for and the Researcher whether the science is right. Every question,
answer and correction is an event of the run (`team.asked`, `team.answered`) and is shown under Agents. What the Project
Manager finds missing goes back to the Builder once; what is still missing then is named to the user.

## Planning phase

```text
user request
  → PM: task_spec      (at most one question to the user)
  → Researcher: research_brief
  → Designer: ui_spec
  → Builder: design_spec
  → Tester: test_plan
  → PM: project_plan   (the consolidated plan for the user)
  → user approves      (build phase starts only after this; not implemented yet)
```

Every artifact must pass two deterministic checks before the next step begins:

1. **Schema** (`config/schemas/*.json`): required fields, types, enums.
2. **Consistency** (`src/module_platform/artifacts.py`): every acceptance criterion
   is mapped by the design, covered by a test case and listed in the plan's success
   definition; every UI-exposed hyperparameter has a control in the ui_spec; every
   ui_spec tab and section has its file in the design; a main plot per tab; a new
   module's sections end with `questions` (no `storyline` first, or more than 9 plots
   in a tab, is only remarked in the plan); an edge case and an oracle check exist; the plan names the
   Researcher's algorithm exactly. Names are compared loosely (case, spacing, a
   trailing "(note)"); a rejection says what to add and what is there now.

Another spelling or a plain synonym of a label, a name that is no identifier and a list left out
because it is empty are put right by code (`settle` and `tidy_names`), without a second answer.
A failure triggers a targeted repair request that lists exactly what failed, then fresh
attempts. An artifact that still fails is mended by code (`usable.py`) and accepted with open
remarks in the plan (`artifact.accepted_with_notes`); only one that lacks what the next step
cannot do without stops the run. All of it is recorded as events.

Each criterion is marked by code as the user's or ours (`source`, with the user's words in
`quote`). Only numbers the user gave bind a repair. Every other number is an estimate made
before anything ran: the plan says so, and a wrong one is corrected (`criterion.changed`) and
named in the build summary. The user can reword a criterion in the plan before approving it.

## The project plan the user sees

Rendered by code from the `project_plan` artifact (no extra model tokens):
what the module will do, the algorithm and why, how success is defined (per
acceptance criterion, with the measuring test and tolerance), what the user can do
with the MVP, what is out of scope, how it will be built and verified, and the
risks. It always states that nothing has been built or run.

That is the record the team works from. The console shows a person the plan's `short` part instead, in the Brief tab: what they will
get, one plain line for each criterion, and what is good to know. The Project Manager writes it with the plan; code keeps it short
(`artifacts.tidy_short`) and never sends a plan back for it. A plan without it is shown by its own sentences, cut down.

## Approval, build and changes

Nothing is built until the user approves the plan.

1. **Approve.** `POST /runs/{id}/approve` records `plan.approved` and starts the build. Chat is
   closed between `plan.ready` and approval.
2. **Build.** The Builder returns whole files as a `file_set` artifact. Code checks paths (relative,
   no `..`, allowed file types, size) and that every file in the design exists, then writes them to
   `<workspace>/module/` and snapshots them with git. After two answers the files that are good are
   taken (also when an answer is cut off every time), and a file nobody wrote becomes an open point;
   only without an app file or an engine is it asked for from the start. Data the user brought is
   never written over (later changes may add to it, or change it when the user names the file).
3. **Test.** The orchestrator runs the module's own `tests/` as a subprocess. No model tokens.
   A failure goes back to the Builder, which repairs with tools on a private copy of the module
   (`workbench.py`): it reads, edits, runs the tests, measures, and hands over when they pass. A
   change to a failing test is ruled on by the Tester. Repairs stop at a spending ceiling per
   press (`REPAIR_USD`), not when the user has nothing.
4. **Hand over.** Whatever opens is handed over, with what is not right yet in plain words
   (`delivery.py`) and a way on for each: fix it, fix it with a hint, keep it as it is, undo it,
   write the part again. A try that leaves more open than before is undone. The run is a failure
   (`needs_review`) only when the module does not open; then a feature or change is put back and
   its attempt kept. A check that failed before the work began is said to be older than it.
5. **Verify.** The Tester reads the real test output and reports one result per planned case
   (`qa_report`). Cases the automated run did not exercise must be `not_run` with a reason.
   Code sets a case with a test named after it to that test's result, and works out the verdict. A
   defect that is news (not what the Designer noted, not a remark about tests) goes to the Builder
   once; what is left is an open point.
6. **Summary.** Code renders the result for the user (per-case evidence, defects, what was not run).
7. **Changes.** After a build the chat accepts change requests. The Builder gets the current files
   and what the message before was about, and returns only the files it changes, or an answer when
   the message is a question. Tests re-run with the same repairs, and the change is handed over the
   same way. A module without tests is judged by opening it.

## Module folders and the page layout

Each module is one folder that runs alone, in the SINDy layout (`src/module_platform/layout.py`):

```
<Module>/
  <Module>.py            Bokeh app: build_app() per session; curdoc().add_root(build_app())
  flask_app.py           page that embeds the app with server_document(BOKEH_URL)  (platform)
  templates/index.html   the learner's page; templates/fragment/<name>.html are its sections
  static/  engine/  tabs/  data/  tests/  requirements.txt  README.md
  command.txt            how to run it: python3 flask_app.py                        (platform)
```

- Ways in: **Create new module** (a name; the agents plan and build it) or **Upload existing
  module** (a folder or a .zip, copied into the platform). Either way the module lives under the data
  root in a folder named after the project, and **Download .zip** (under Modules) gives
  it back as `<Name>/`. Agents never touch the developer's original files: to take changes home, unzip
  over the original and review them with `git diff`.
- An uploaded module takes direct changes: with "Change this module" the Builder edits the files and the
  tests run, with no plan (a `change` run). "New feature" plans first, like a build.
- The page sections are the teaching around the app, chosen by the Designer: `storyline` first (the
  question and the steps), the method with its equations, a guide per tab when needed, and
  `questions` last (check your understanding). A new design must include `templates/index.html`, a
  file per section and exactly one entry script.
- **Design kit** (`src/module_platform/design_kit.py`, distilled from SINDy): `templates/base.html`
  (header, section navigation, the light-blue section band, the app below, MathJax typeset after each
  section loads), `static/css/module.css` (the `sv-*` components: hero, numbered steps, cards,
  equation, figure, callout, table, questions) and `module_theme.py` (Bokeh theme, layout sizes and one
  colour per meaning: train, validation, truth, prediction). A new module's `index.html` must extend
  `base.html` and its sections may not carry `<style>` or `<script>`; the platform writes a kit file only
  when the module refers to it and never replaces one somebody edited, so an uploaded module keeps its own design. An
  earlier `module_theme.py` nobody edited is brought up to date when the browser measures a layout fault: the Builder may
  not write that file, so a fault in it could not be repaired any other way.
- `flask_app.py`, `command.txt` and the design kit are boilerplate: the platform writes them when a module with a page
  lacks them (no tokens, never wrong) and never overwrites ones somebody edited. Run directly, the platform's
  `flask_app.py` also starts the Bokeh server on a free port, opens the browser, and stops the server on
  Ctrl+C, a kill or a closed terminal: one command starts the module.
- The module runs with its own interpreter: a `.venv` in the folder or its parent, else the platform's,
  unless only `python3` on PATH can import the module's requirements (as for SINDy with `pysindy`). The
  agents are told that interpreter's packages.
- The Files tab marks files changed since the upload or the first build and shows their diff.
- Rollback: before a feature or change writes a file, the platform copies its original into the run's
  records (copy on first write). A failed feature or change puts back exactly those files and removes
  files it created; nothing else is touched.
- **Used like a person before anybody sees it** (`src/module_platform/layout.py`, the load check): the app is opened, each control is
  set to another value, each tab's button is pressed and every other tab opened after it. An error on the way, a page that computes for
  more than 8 seconds before it is there, or a slider that freezes the page fails the checks, with the line it comes from. So does a
  mistake in the code that a callback catches and only writes into a status text. On the same walk (`check_hooks/foundry_drawn.py`) the
  plots and tables are read: one that stays empty after its buttons, axes without titles, points outside a fixed range, two series in
  nearly one colour, a series or error bars that cannot be drawn, a formula shown as typed, or a table with raw numbers go to the Builder,
  and to the person as open points when they stay. What may be meant that way (only flat lines, a plot that waits for the learner or for a
  control the checks do not use, a line that hides another or is far from its data, fewer plots than planned) is a question for the Designer,
  who sees the pictures.
  Last (`check_hooks/foundry_tried.py`), each choice of a short list is followed by the buttons of every tab, and the module's own data
  file is uploaded where the page takes one: only an error is a fault. Controls that were not tried are named beside the command.
- **Visual review after a build** (`src/module_platform/visual.py`): once the checks pass, a headless
  browser (Playwright with the installed Google Chrome) opens the preview and captures the page and each
  ui_spec tab. Code records what it can tell alone (the app did not render, a tab is missing, console
  errors); the Designer reviews the screenshots against the ui_spec; the Builder fixes what was found in
  one round, the checks run again, and a fix that breaks them is undone. The Designer thinks before it
  answers here (without that, Haiku repeated its old notes about new pictures), and the check never waits for
  the browser to close. At the time limit the finished pictures are used; tabs nobody opened are `not_seen` and named in
  the closing message. Events: `visual.captured`,
  `visual.reviewed` (`verdict`, `issues`), `visual.fixed`, or `visual.skipped` with the reason. It costs
  about a cent (Haiku with images), is skipped for replay runs, and can be turned off with
  `MODULE_FOUNDRY_VISUAL=off`. Screenshots stay in the run's `artifacts/screens/`.
- Large modules: above about 40,000 characters of source, the Builder first chooses files from a map
  (each file with its size, docstring and definitions) and reads only those (`build.files_read`).
- Through the API a project can instead point at a developer's own folder (see api-contract.md); the
  platform then reads git status and diffs only; it commits, pulls and pushes only when the developer clicks (see Team work
  in the API contract).

## Projects and features

A project is a named container for one module. Its runs share the module folder; each run keeps its
own artifacts and chat under the data root.

- The first run in a project builds the module (`kind: module`); when the folder already holds a
  module, the first run is a feature.
- Every later feature is a new run (`kind: feature`) and goes through the same loop as the first
  build: scope, research, design, tests, plan, user approval, build, verify. Planning agents are told
  the module already exists, receive its file map and the goals of earlier builds, and design only
  the addition. Code skips the "engine/ must exist" rule for features but still requires tests.
- The Builder receives the existing files (all of them, or the ones it chooses from the file map
  when the module is large), and the whole test suite runs, so a feature cannot silently break
  earlier work. A feature that opens is handed over, also with open points, and can be undone. When
  the module no longer opens it is restored and the run ends with `build.failed` (`rolled_back: true`).
- Small edits after a build (layout, labels, colours) remain "changes" on the same run, with no new
  plan. The composer offers an explicit choice: change this module, or new feature (plans first).
- Only one run per project may write to the module at a time. Agents only receive their project's
  files and artifacts.

## Who asks the user

With the guided setup (the console's default for a new module or feature) the questions come before planning: the agent
looks into the topic, proposes features and asks what decides the module, for at most three rounds, and the team
plans from the confirmed brief (`brief.py`; see api-contract.md, Guided setup). The steps below then ask only about a real conflict.

Each planning step may ask one question (the run pauses in `awaiting_user` and resumes on the answer):
the Project Manager only when the goal or scope is unclear (it organizes and scopes the specialists'
work), the Researcher about the depth of the science (how advanced the method is, which advanced
hyperparameters learners control, or a number that cannot be reached), and the Builder, while
designing, about code and system design choices (shared state, button versus live update, speed
against accuracy). Each question states its reason and a recommended answer.

## Skills and cost

Skills live in `config/skills/<name>/SKILL.md`, are owned by one role, and are
loaded by the orchestrator, not requested by the agent. Reference material loads
only when a task tag requires it. Run
`PYTHONPATH=src .venv/bin/python -m module_platform.skills` to see prompt sizes.
Agents have a model tier (`fast` or `strong`) in `config/agents/manifest.json`. With Claude, `fast`
is `CLAUDE_MODEL_FAST` (default Haiku) and `strong` is `CLAUDE_MODEL` (Sonnet); today the Researcher
is `strong` (Sonnet) and the Project Manager, Builder and Tester are `fast` (Haiku), all at medium
effort; thinking is off for fast models. Choosing a model per agent from the console is planned for deployment. With OpenAI use
`OPENAI_MODEL_FAST` and `OPENAI_MODEL_STRONG`.

Every Claude call is priced from its real usage and added to `var/spend.json`; the total budget and
the per-module budget stop further calls with a readable error (see api-contract.md, Spend).
Measured on the first live runs: a small module with a cross-validation feature cost about $0.15.

Use the Usage tab or `python -m module_platform.reports` to see where tokens go and which problems recur
before adding a rule to a skill: skill text is sent with every call, so only recurring problems earn one.

## Generated module contract

- Modules import only the packages installed in their interpreter (see Module folders); the list is
  given to the Researcher and Builder (`src/module_platform/environment.py`).
- The entry is `<Module>.py`, a Bokeh script, embedded in the Flask page; earlier modules with a
  `main.py` directory app still preview as Bokeh-only.
- Tests use `unittest`. After they pass, the platform loads the entry as a Bokeh app and renders every
  page; a callback with the wrong signature, a removed Bokeh class, a template error or a page that
  does not embed the app goes to the repair loop.
- The Builder must not loosen a test to make it pass. Tests are named after the criterion they check
  (`test_ac1_...`); when only such assertions fail after a repair, the user is asked once whether to
  accept a measured, reachable threshold, keep it, or stop (see api-contract.md, Criterion questions).
- A build that stops while the Builder is writing can be retried from the approved plan
  (`POST /runs/{id}/retry`) without planning again. A build that wrote files but failed its tests
  goes on from there with one press, or is written again from the plan.
