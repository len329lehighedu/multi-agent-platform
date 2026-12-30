# HTTP API contract

Prefix: `/api/v1`

The foundation is synchronous and local. Long-running agent work will later return jobs and stream events without changing the run/message resource shapes.

## Health

`GET /health`

## Agent catalog

`GET /agents` returns public agent IDs, display names, skill IDs, the model tier, and the model and effort the
default provider uses for that tier (`model`, `model_label` such as "Sonnet 5.5", `effort`); the console shows them
under each agent. System
prompts are intentionally not part of the browser-facing response.

## Runs

`POST /runs`

```json
{"goal":"Build an interactive heat-transfer module","created_by":"minh"}
```

`GET /runs` lists runs. `GET /runs/{run_id}` returns one complete snapshot.

## Conversation

`POST /runs/{run_id}/messages`

```json
{"content":"Use SI units and target sophomore learners","target_agent":"learning_planner"}
```

The target is optional. The orchestrator remains responsible for final routing.

`POST /runs/{run_id}/chat` accepts `{"content":"..."}` and returns HTTP 202.
The first call starts the planning workflow; if the run is `awaiting_user`, the
content is the answer and the workflow resumes. Work runs in a background thread.
A finished or already-working run returns 400. The workflow ends with a project plan for approval and builds nothing.

`POST /runs` also accepts an optional `"provider"` (`claude`, `openai` or `replay`);
`GET /config` lists available providers and the default. The default is `replay` unless
`MODULE_FOUNDRY_PROVIDER` names another, so a paid provider is never used by accident. It returns
`{"providers", "default_provider", "wanted_provider", "notice"}`: `default_provider` is the one in use,
`wanted_provider` is what `MODULE_FOUNDRY_PROVIDER` asks for (`null` when unset), and `notice` is one plain
sentence to show when they differ (usually a missing API key, so every run is the recorded demo), or when the platform was updated on
disk and not restarted, else `null`.

`GET /readiness` says what this computer has and lacks, before work starts: `{"items": [{"id", "for", "title", "ok", "text", "needed"}],
"ready": {"build", "team"}, "missing": [ids]}`. `for` is `build` (packages, key, browser) or `team` (git, name, github). An item that is not
`ok` also carries `fix` and, where they help, `commands`, `link` and `action: "sign_in"`; `needed: false` is advice that stops nothing.
No account name, key or token is in the answer. `POST /readiness/github` opens GitHub's own sign-in page through Git Credential Manager
(it comes with Git for Windows) and returns `{"signed_in"}` once the developer is done there. The console opens this panel by itself when
something is missing that was not missing before, and when a team action answers `git_missing` or `sign_in`.

`GET /runs/{id}/problem-report` returns a Markdown file to send to someone who can help: the request, where the run stands and why
(the recovery card), the last failing checks, the last 60 steps, uncommitted files, and the versions of the platform, Python and
packages. API keys, tokens and passwords are removed and the home folder is shortened to `~`.

## Guided setup

`POST /runs` accepts `"setup": true` (only the JSON value `true`; a `change` run ignores it). The first chat message then starts
the setup instead of the plan: one call on the strong model looks into the topic and proposes a brief. Without `setup`
a run plans at once. While the brief waits for the user, the run is `awaiting_user` in stage `intake`.

`GET /runs/{id}` returns the brief as `brief` (`null` without one); it is the source of truth for a form. While the next round is
being written it is the last brief with what the user just sent.

```json
{"round": 2, "status": "proposed", "complete": false, "topic": "Principal component analysis",
 "understanding": "two sentences: what the lesson is about and why it matters",
 "features": [{"id": "F1", "title": "Scree plot", "why": "one line for someone who has never seen it", "level": "core", "selected": true}],
 "questions": [{"id": "Q7", "group": "Learners", "question": "Who is it for?", "why": "decides how much theory the page carries",
                "options": [{"value": "first_year", "label": "First-year students", "explain": "little linear algebra"}],
                "recommended": ["first_year"], "multiple": false, "settles": ["Q1", "Q2"]}],
 "answers": {"Q1": ["first_year"]}, "other": {"Q2": "one page of theory"}, "unsure": [],
 "settled": [{"id": "Q1", "question": "…", "options": [], "values": ["first_year"], "own": "", "answer": "First-year students", "source": "user"}],
 "changes": [{"text": "Added a noise slider", "why": "you said real data"}],
 "assumptions": ["…"], "out_of_scope": ["…"]}
```

- `level` is `core`, `recommended` or `advanced`; advanced features start unselected unless the user asked for them. `status` is
  `proposed` or `confirmed`. `complete` is true when no question is open.
- `questions` are the open ones of this round. `settles` (optional) names earlier questions whose answers pull against each other;
  the answer to this one goes before them.
- `answers`, `other` and `unsure` are the user's choices so far, over all rounds. `settled` holds every decision with its readable
  `answer` and `source`: `user`, `request` (the request says it; `said` quotes the words, which code has found there) or
  `recommended` (left alone, or sent back exactly as recommended). A guess is never `user` or `request`; it is in `assumptions`.
- `changes`: from round 2 on, what the agent changed and why, in plain words (may be empty).

`POST /runs/{id}/brief` (202, the run with `brief`)
`{"action", "features": {"F1": true}, "answers": {"Q1": ["first_year"]}, "other": {"Q2": "free text"}, "unsure": ["Q3"], "notes": "free text"}`

- Everything but `action` is optional. `other` is the user's own answer; with option values in `answers` both count. A value in
  `answers` that is no option is also taken as their own answer. A question in `unsure` ignores its answer. Ids of earlier rounds are
  accepted, to change or reopen a decision. An unknown id, a wrong type or a run without an open brief is a 400 and changes nothing.
- `confirm` settles the brief and starts planning; unanswered questions take the recommendation.
- `refine` asks for the next round: questions the user is unsure about come back under the same id, explained with their topic;
  choices that conflict become a question. The user's choices are carried by code, never by the model. After round 3 `refine` makes no
  model call: it keeps the choices and notes and returns the brief to confirm.
- `notes` is stored as a user message. A chat message while a brief is open is `refine` with that text as `notes`.

A request of at most 40 words gets 6 to 10 questions, a longer one only what it leaves open; both get 6 to 12 features. A run on a
project that already has a module gets a shorter setup about the addition (at most 5 questions, 2 to 6 features), knowing its files,
tabs and earlier features.

Events: `brief.started`, `brief.proposed` (the data is the brief itself), `brief.answered` (what the user sent, with `round`),
`brief.confirmed` (`features`, `answers`, `unsure`, `other`, `notes` as submitted, and the settled `brief`), then `workflow.started` and
the planning events. The setup call is an `agent.started` / `agent.completed` pair of the `researcher` with `step: "setup"`. A brief that
does not validate is repaired and retried like a planning step (`artifact.rejected` with `name: "setup_brief"`, `workflow.retried` with
`step: "setup"`); if it still fails, `brief.skipped` (`round`, `reason`) and a plain message follow, and the run plans the old way
(first round) or gives the last brief back with the choices in it (`brief.proposed` again, later rounds). A restart loses nothing:
an open brief stays open, and a round that was being written is given back.

Planning starts from the confirmed brief: every planning agent receives it in compact form and may ask only about a real conflict in it.
The `task_spec` then has `feature_criteria` (`[{"feature_id", "feature", "criterion_ids"}]`): code checks that every selected feature has a
criterion and that no criterion stands alone for more than two, asks the Project Manager once, and writes the criterion itself for a
feature still missing. `build.completed` carries `features` (`[{"id", "title", "status", "criterion_ids", "checked_by"}]`; `status` is
`there`, `partly`, `not_working` or `not_checked`), read from the criteria, the test plan's cases and the QA results; the build summary
lists them.

What the model is told in a setup is one file, `config/agents/guided-setup.md`; the limits are constants in `brief.py`.

## Projects

`POST /projects` `{"name": "..."}` creates a project for a new module (names are unique,
case-insensitive, at most 80 characters). Its module lives under the data root in a folder named after
the project (`Gas Laws` -> `Gas_Laws/`), which is also the folder name in the download.

`POST /projects/upload` (multipart form) creates a project from an existing module: `files` is either
many files whose names are relative paths (a browser folder pick, `SINDy/engine/x.py`) or one `.zip`;
`name` is optional (the top folder or zip name is used). Paths are checked (no absolute paths or `..`);
hidden folders (`.git`), environments, caches, `logs/` and `__MACOSX` are skipped; at most 50 MB and
3,000 files. The files are copied in: agents change the platform's copy, never the original.

Folder and file names are plain ASCII (`Équations d'état` -> `Equations_d_etat/`; `module/` when no Latin letter is
left), because Bokeh cannot serve an app under any other name; the project keeps its own name.

`GET /projects/{id}/download` returns the module as `<Name>.zip` with one top folder `<Name>/`, without
hidden folders or caches. The download is offered under the project's own name (`filename*`). When the module has no `command.txt`, one is added to the zip (nothing is
written into the module): `python3 flask_app.py` for modules whose page the platform wrote, two commands
for a module with its own `flask_app.py`, `bokeh serve --show` for a Bokeh-only module.

`GET /projects` lists projects with `run_count`, `versions` (completed builds), `files`, `has_module`, `open_points` (how many things are
not right in a module that is ready, also when a later change was put back) and
their `runs` (each with a short `name` for lists, `status`, `built`, and `needs_you` while it waits for an answer or for a plan to be
approved); `GET /projects/{id}` returns one, with `module_dir`, `external`, `entry` (the Bokeh entry
file), `has_page` (a Flask page with `templates/index.html`), `python` (the interpreter that runs it) and
`download_name`.

`POST /runs` accepts `project_id`, an optional `provider` (the console sends none, so the server default
from `MODULE_FOUNDRY_PROVIDER` applies) and an optional `mode`. The run is a `module` run when the project
has no module yet, otherwise a `feature` run that plans the addition first. With `"mode": "change"` on a
project that has a module, the run is a `change` run: it starts in `review` and every chat message is a
direct change request to the Builder (no planning), as after a build. Runs without `project_id` keep their
own private workspace. `DELETE /projects/{id}` permanently deletes the project, its module copy and all
its runs (`{"deleted": true, "runs_removed": n}`); it returns 400 while any of its runs is working.

`GET /projects/{id}/files` and `GET /projects/{id}/files/{path}` read the module before any run exists.
`GET /projects/{id}/changes` returns `{"since", "changes": [{"path", "status"}]}`: files changed
(`modified`, `added`, `deleted`) since the upload or the first build (`since` is `"upload"` or
`"first build"`). `GET /projects/{id}/diff?path=...` returns one file's unified diff against that baseline.
Unknown projects return 404 `project_not_found`.

`POST /projects` also accepts `module_path`, an absolute path to a folder outside the platform and its data
root (new, or an existing module, opened in place): the project is then *linked* to it (`external: true`).
`POST /module-folder` `{"module_path"}` reports what that would do. For such a project `changes` and `diff`
compare with the folder's last git commit instead (`repo`, `branch`, `conflicts`; hidden files such as
`.gitignore` are listed, a rename is a deleted and an added file), a build approved while the folder has
uncommitted work adds `module.uncommitted`, and deleting the project leaves the folder on disk. Runs never
commit; see [Team work](#team-work) for what the developer can do with git.

A linked folder is one people work in too, so the platform never replaces what someone else changed there:

- A file that changes while the Builder writes (a `git pull`, an editor) is shown to it and asked for again
  (`module.changed_during_run` with `step`, `files`, `asked_again`); when it keeps changing the step stops.
- A rollback leaves files alone that someone changed after the platform wrote them (`module.restored` with
  `skipped`, and a chat message). Continuing a kept attempt has the Builder make its change again on top of
  files that changed since (`build.files_written` with `skipped`).
- A plan made before the module changed: `GET /runs/{id}` (and the approve response) has
  `stale: {"message", "files", "head_then", "head_now", "commits"}` or `null`; approving stays allowed and
  records it as the event `plan.stale`. `module.version` (`head`) marks where planning began.
- 409 `unresolved_conflicts` (files with an unfinished merge) and 409 `folder_missing` (the folder was moved)
  refuse runs, chat, approval, retries, edits, download and preview. A missing folder is never made again;
  `GET /projects/{id}` has `folder_missing`.

## Planning artifacts

Planning runs Project Manager (`task_spec`), Researcher (`research_brief`), Designer (`ui_spec`: page
sections with an outline, and per tab the controls, plots with axes, scale and series, and the update
mode), Builder (`design_spec`: files, engine API, performance, criteria map), Tester (`test_plan`) and the
Project Manager again (`project_plan`). Each is an `artifact.accepted` event; `GET /runs/{id}/artifacts`
returns them by name.

`test_plan.magnitudes` (optional) pins the size of what is plotted: one entry per plot of the `ui_spec` that is not an image,
`{"plot", "case_id", "at", "expected", "tolerance"}` or `{"plot", "skip_reason"}`. When plots are missing the Tester is asked
once (`magnitudes.asked` with `plots`); then the plan is accepted as it is. The plan and the build summary list each remaining plot
under "Plots whose size no test will confirm", the summary also those whose test did not pass. It never blocks a plan or a build.

## Approval, build and changes

`POST /runs/{run_id}/approve` (no body) starts the build after `plan.ready`; HTTP 202. It returns 400
when there is no plan, the plan was already approved, or the run is not waiting for review.

After `build.completed` or `build.failed`, `POST /runs/{run_id}/chat` is a change request for the
Builder (`revision.requested`). When it only asks something, the Builder answers and nothing changes
(`revision.answered`). Before the plan is approved, chat returns 400.

`POST /runs/{run_id}/criteria` `{"criterion_id", "statement"}` rewords one criterion of a plan that waits for approval (HTTP 200, no model
call; 400 before a plan and after approval). Event `criterion.changed` (`criterion_id`, `before`, `statement`, `why`, `by`, `quote`?), also
used when an answer or the Tester changes one; `GET /runs/{run_id}/artifacts` returns criteria as they read now. Code sets `source` (`user` or
`planner`) and `quote` on each criterion: only numbers in the user's words bind a repair. `test_plan.magnitudes` and `cases` may carry `expression`, which
code works out into `expected`. `artifact.accepted_with_notes` (`agent_id`, `name`, `step`, `notes`): accepted with open remarks.

### Work handed over with open points

A build or change ends in `build.completed` / `revision.completed` whenever the module opens. `checks_passed` says whether every check
passes. `open` lists what is not right yet as `{"test", "says", "before"}`: a failing check (`before`: it failed already when this work began;
`checks.before` holds that first run) and, with an empty `test` and also when every check passes, what the page still shows wrong, a part that
is not connected, a planned file that was not written, and a defect the Tester found and the Builder could not mend in one try. With it come `can_undo`, and `halted` when a spent budget or a refused key ended the repairs. `recovery` then has `kind: "open_points"`, the same `open`, and these actions:

- `retry`: the Builder goes on from here, with an optional `note`. A try that leaves more open, or stops with an error (`build.try_stopped`), is undone.
- `accept`: `POST /runs/{run_id}/accept` keeps it as it is (`build.accepted`).
- `undo`: `POST /runs/{run_id}/undo` puts the module back to how it was before this feature or change (`build.undone`).
- `restart`: `POST /runs/{run_id}/retry` `{"restart": true}` writes the part again from the approved plan or the request; offered after one press.

`accept` and `undo` return 400 when nothing waits for the user's word.

`GET /runs/{run_id}/files` lists the module files; `GET /runs/{run_id}/files/{path}` returns one as
plain text. Events: `plan.approved`, `build.files_written` (`files`, `deleted`, `scaffolded`: boilerplate the
platform added, `brought`: data a person brought that the Builder added to or changed), `build.files_read` (the files the Builder chose to read in a large module),
`build.checks` (`passed`, `command`, `output`, `round`), `build.completed`, `build.failed`,
`revision.requested`, `revision.completed`, `revision.failed`, `build.retried`, `module.uncommitted`
(the folder had uncommitted changes when the build was approved; a warning, never a block) and
`module.restored` (`files` put back after a feature or change that does not open, or an undo). A finished build or feature of a linked module writes a note for the team,
`docs/history/<date>-<slug>.md` (goal, criteria, decisions, what was checked; by code, `history.written` with
`path`); agents that plan a feature get the latest five, up to 5,000 characters. `build.checks` runs the module's
unit tests with the module's interpreter, loads the entry file as a Bokeh app and renders every page of
`flask_app.py` (`/` and each `/fragment/<name>`), so API misuse or a broken page is a failed check. After a repair the tests that failed run first (`partial: true` when they still
fail); the whole suite, the app and its pages run once they pass, and always before a build counts as passing.

`POST /runs/{run_id}/retry` (no body, HTTP 202) runs a failed step again. When a planning step failed
(a provider error, or an artifact rejected after its repair) it restarts at that step and keeps every
artifact accepted before it (event `workflow.retried` with `step` and `agent_id`). When the build stopped
while the Builder was writing (such as an output limit) it builds again from the approved plan, and a change
request that stopped before anything was written is asked for again (event `build.retried`). A build, feature or change stopped by an exception or a spent budget *after* its files were written (while testing or repairing) continues from them (event `build.continued` with `after`: `agent.failed` or `run.interrupted`). When a build, feature or change still failed its tests after the repair rounds, it continues from that attempt (event `build.continued` with `after`: the failure it continues from): a rolled-back attempt is put back from the run's records (`module.restored` carries `attempt`, the folder it was kept in, and `attempt_files`), the checks run, and two more repair rounds follow with the Builder's diagnosis and the note; the run ends as a normal build or `revision.completed`, or is diagnosed and put back again when it still does not open. There is no limit to the presses; each has its own spending ceiling. It returns 400 in any other state. Approve, retry and change requests also return 400 while another run of the same project writes the module, in this process or in another platform process on the same data (a `build.lock` in the project's records names the server and run; a lock left by a server that no longer runs is taken over). An optional body `{"note": "..."}` (at most 1,000 characters) is the developer's guidance: for a planning step it is recorded on `workflow.retried` and added to that agent's instructions for this retry only; for a continue it is recorded on `build.continued` and added to the repairs.

Agents recover on their own before a failure reaches the developer (`healing.py`). A planning step whose answer is still rejected after its repair, or whose call fails in a way a new try can get past (a busy or unreachable model service, an answer cut off at the output limit, a reply that is not JSON), runs once more in a fresh conversation told what went wrong (`workflow.retried` with `auto: true`, `error` and, unless the service was only busy, `note`). The Builder's file-set calls do the same (`agent.retried` with `auto: true`); a repair round whose answer never validates is skipped (`build.repair_skipped`) and the next round starts fresh. Tests still failing after the repair rounds are diagnosed and repaired again with the diagnosis, up to two times (`build.continued` with `auto: true` and `attempt`), and up to six while each round ends in a failure not seen before or a fresh diagnosis of the same failure names a cause the earlier ones did not (each diagnosis is told the earlier ones), unless the diagnosis puts the fault on the request; only then is the run reported as failed. While the checks run, an error a button handler catches and shows in a status text is printed with its traceback and given to the repairs (`check_hooks/`, never part of a module). A request sent the moment a run of the same project settles waits up to 3 seconds for that run to release the module instead of being refused. A build whose tests pass completes even when its QA report cannot be had (it will not validate, the budget is spent, the key is missing, the call is refused): `qa.skipped` gives the `reason` and the build summary says so. A busy service is waited for (8 s, then 30 s) before the retry. A spent budget, a missing API key and a refusal are never retried. Repairs, diagnoses and rulings together stop at `REPAIR_USD` per request or press.

Before a failed attempt is given up, the Builder diagnoses it (event `build.diagnosed`: `label`, `available`, and when available `cause` in plain words, `at_fault` — `code`, `test`, `design` or `request` — `fix`, `files` and `ways`: up to three things the person can choose between when a check could not be mended, each with `title`, `means`, `do` and `asks_for_less`; the card offers them in place of Fix these). A diagnosis that fails is recorded with `available: false` and never stops the run.

`GET /runs/{run_id}` also returns `notice` (one or two sentences to know before the next build or change, or `null`: the platform was updated and not restarted; less is left of the spending limit than such work usually costs; nothing is refused for it), `can_retry` and `recovery`: for a run that stopped on a failure (`agent.failed`, `build.failed`, `revision.failed`) and has not recovered since, or that handed over work with open points, `{"kind", "title", "reason", "detail", "actions"}` in plain words (after failed tests also `diagnosis`, the last available `build.diagnosed` data or `null`; its cause is part of `reason` and its fix is the first action's hint), else `null`. `kind` is `closed`, `budget`, `key` (the provider refused the API key: HTTP 401 or 403), `credit` (the key's account is out of credit or at its spending limit; neither this nor `key` is retried automatically, and the card has a `wait` action saying who can fix it before `retry`), `too_long`, `service`, `invalid_artifact`, `error`, `open_points`, `tests_fail`, `feature_rolled_back` or `change_undone`. Each action has `action` (`retry`, `restart`, `accept`, `undo`, `change`, `new_run` or `wait`), `label`, `hint`, and optionally `prefill` (suggested text) and `note: true` (a retry that asks the developer for a note). A `budget` card offers "Keep going" once the budget has room again. Computed from events (`recovery.py`), no model tokens. A card never sends the developer back to start over: its first action is `retry` labelled "Keep going" (the agents pick up where they stopped), the second a hint for them; `new_run` appears only when the diagnosis puts the fault on the request or the plan, or no attempt is left to go on from. `actions` is never empty for a failure the user can act on. A failed planning step is retried twice on its own before any card, and self-fixing goes on for up to six rounds while it makes progress.

An exception anywhere in a feature or a change puts the module back (`module.restored`) before the run is reported as
failed; the attempt is kept and continues. A new module's files stay where they are.

While a run is `active` its record names the platform server working on it (`process`: `{"pid", "server"}`, else `null`).
Each server holds an operating-system lock on `<data>/servers/<server>.lock` while it runs. At startup, active runs whose
server is gone become `failed` with the event `run.interrupted` (`agent_id`, `message` in plain words) and a `closed` recovery
card; a half-finished feature or change is put back first. Runs of another live server on the same data are left alone.
If the platform was closed (or the budget ran out) while an accepted threshold was being put into its test, the criterion
question is asked again.

A rejected artifact is kept in the run's records at
`artifacts/rejected/<name>-<attempt>.json`; `artifact.rejected` gives that `path`.

Names are compared loosely across artifacts (case, spacing and a trailing "(note)" do not matter), and
the Researcher's hyperparameter names must be snake_case identifiers. A design rejection says exactly
what to add (the control or the tab file) and lists what the design has now. What code can settle is not sent back
(`artifact.tidied` lists it): a design that only forgot files its tabs and sections need gets them added, a test case of layer
`unit` becomes `engine`, and one of layer `manual` moves to `not_runnable`. A `manual` criterion named in `not_runnable` counts as covered.

`PUT /runs/{run_id}/files/{path}` with `{"content": "...", "by": "name"}` saves a developer's edit to a
module file. It applies the Builder's rules (relative path inside the module, an allowed suffix,
at most 200,000 characters), takes the project's single-writer claim (400 while an agent is writing),
keeps a copy of the file's previous content in the platform's records, runs the same checks as a build
and returns `{"saved", "path", "edit", "hash", "checks"}`. An optional `base_hash` is the hash of the file the editor
opened, from the `X-File-Hash` header of the routes that return a file's text (`""`: the file is new); when the file
is another one by now the save is refused with 409 `file_changed` and nothing is written. Without it a save works as
before. `PUT /projects/{id}/files/{path}` and `POST /projects/{id}/revert-edit` do the same for a project without a
run (no run event is recorded). A file whose checks fail is kept, with the failing
output returned. Event: `file.edited` (`path`, `by`, `edit`, `checks_passed`; `app` when every test passes and only these plots or
tables are hard to read).
`POST /runs/{run_id}/revert-edit` with `{"edit": "<id>"}` undoes the latest manual edit, only while the
file is still exactly as that edit left it (else 400); event `file.edit_reverted`. The console's Files tab is the
editor for these routes, and it restarts the preview after each save.

## Live preview

The preview runs the module the way `python3 flask_app.py` does, as subprocesses on `127.0.0.1` with the module's
interpreter (generated code never runs inside the platform process). A module with a page
(`flask_app.py` and `templates/index.html`) runs `bokeh serve <Entry>.py` and `flask_app.py` with
`BOKEH_URL` and `PORT` pointing at it; the preview shows the page (`mode: "page"`). A Bokeh-only module
(an earlier `main.py` directory app) runs `bokeh serve` alone (`mode: "bokeh"`). Logs go to the
platform's records, never into the module folder.

- `GET /projects/{id}/preview` returns `{"state", "url", "message", "log", "mode"}`; `state` is `running`,
  `stopped`, `failed` or `no_entry` (no script that calls `curdoc()`). `log` is the tail of the logs on failure.
- `POST /projects/{id}/preview` starts, or restarts so changed code is loaded, and waits until the
  module answers. Starts of one project are serialized.
- A running preview whose module moved to another commit with other files (a pull) is started again by the
  next `GET`, and right away by the team routes; its `url` changes.
- `DELETE /projects/{id}/preview` stops it. Deleting a project also stops its preview.

At most three previews run at once; the oldest is stopped first, and all stop when the platform exits.

## Team work

A module that several people build lives in its own GitHub repository; each member has a clone in the modules folder
(`MODULE_FOUNDRY_MODULES`, default `modules/` next to the platform) linked to a project. The loop is get latest,
prompt, open a pull request, review, merge on GitHub, get latest. `team.py` runs git only for these calls, with the
member's own git identity and sign-in; it never asks for a password or token, never force pushes, and never uses
`reset --hard`, `clean` or `stash`. A refusal is 409 with a `message` that says what to do next; `error` may also have
`files`, `checks` or `detail` (the end of git's own answer).

- `GET /module-folders`: `{"root", "items": [{"path", "name", "entry", "repo", "remote_url", "linked_project_id"}]}`.
- `GET /folders?path=`: one folder of this computer for "Open a folder": `{"path", "name", "parent", "entry", "empty", "blocked", "linked_project_id",
  "items": [{"name", "path", "module", "linked_project_id", "remote_url"}], "more", "places": [{"name", "path"}]}`. Without `path` it starts in the modules
  folder. Only folder names are given, never files; hidden folders are left out; `blocked` says why the folder itself cannot be a module.
  403 for any other computer.
- `POST /projects/clone` `{"url", "name"?}`: clones an `https://` or `git@` address into the modules folder and links
  it; 201 with the project. An address with a name or token in it is refused.
- `GET /projects/{id}/team?fetch=1`: the state below; `fetch=1` asks the remote first (`fetch_error` says why it could not).
- `POST .../team/publish` `{"remote_url"}`: the first share of a module that lives in the platform. Copies it to the
  modules folder, adds a starter `.gitignore`, commits, pushes to the empty repository, and links the project (its
  earlier runs too) to that folder. When any part fails the project keeps working on the platform's copy, which is only read.
- `POST .../team/pull`: get latest. Refused when a file with unshared changes, or one git ignores, is among those that come in; other unshared files stay as they are. Fast-forward on the default branch, or on a work
  branch a teammate added to. When the work branch is merged (also squashed): back to the default branch, then fast-forward.
  Then the module's checks run. The update always succeeds; `done.checks`, `done.failing` (names) and `done.request` (a change request for
  the Builder, or null) say what this version fails.
- `POST .../team/combine`: merges the newest default branch into work that is not merged yet, only when that is clean,
  then runs the module's checks. The merge stays when they fail (nothing is sent), so the Builder can fix it;
  `done.failing` and `done.request` as for `pull`, and the message says which failures the team's version already has.
- `POST .../team/resolve`: both changed the same lines (`actions.resolve.ok`). In a copy of the repository, files where both only
  added something whole (functions, imported names, parts of a page) are combined by code; for the others an agent on the strong model
  combines the versions of each conflicted file; code checks that nothing either side added is missing (a line nobody had to choose about is
  asked for once more, then named in `done.choices`), and the module's checks run there. What no agent can combine is kept by code: a file one
  deleted and the other changed stays; of a picture or a table that is not UTF-8 the team's is used and the member's is put beside it as `<name>-<member>`. When the two together fail a check that each passed alone, the agent tries once more and may then also correct the test that fails (a test that says "my tab is the last one").
  The member's folder takes the merge over; `done.choices` says where one version had to win, `done.failing` and `done.request` what is left for the
  Builder, as for `combine`. The folder also keeps the first combination when only the second try cannot be asked. Otherwise 409 `cannot_resolve` and nothing changed.
  `pull`, `combine` and `resolve` never start a merge in the member's folder: it moves to the finished result in one step, or stays as it was.
- `POST .../team/share` `{"message", "paths", "mode"?, "title"?, "description"?, "share_anyway"?}`: runs the module's checks (a failure the
  team's version does not have: 409 `checks_failed` with `failing`, nothing shared; points the last build handed over open: 409
  `open_points` with `open`, until sent again with `share_anyway: true`; both kinds of known failures are named in the commit message and the
  pull request text), commits exactly these paths, pushes. `mode` `pull_request` (default) starts a
  branch `<name>/<slug>` when the default branch, or a branch that is already merged, is checked out; otherwise it
  updates the branch's pull request. `direct` pushes to the default branch, when that is checked out (else it is a pull request). With `paths: []` it sends commits that
  were not sent yet. 409 `teammate_first`: the commit is made but the push was not possible; combine, then share again. Every refusal after the commit carries `saved: true`: send again with no paths, and `share-draft` returns the text it was given.
  The first commit of an empty repository always goes to its default branch.
- `GET .../team/share-draft`: `{"message", "title", "description", "paths"}`, by code from the finished runs that wrote
  the changed files.
- `GET .../team/branches?fetch=1`: an array of teammates' branches that are not merged:
  `{"branch", "author", "subject", "when", "ahead", "files": [path], "mergeable"}`.
- `POST .../team/review` `{"branch"}`: checks the branch out as a git worktree under the data root, runs its checks,
  starts its preview: `{"branch", "folder", "path", "commit", "files", "commits", "checks", "preview", "fetch_error"}`. The
  member's folder is not touched. One review per project; `DELETE` ends it (`{"ended"}`) and removes only that worktree.

`pull`, `combine`, `share` and `publish` return the new state plus `done`: `{"action", "message", "files", "checks"}`
(`share` also `commit` and `branch`).

```json
{"linked": true, "path": "/work/modules/Gas_Laws", "git_installed": true, "repo": true, "branch": "bob/noise-slider",
 "remote_url": "https://github.com/team/gas-laws", "fetched_at": "…", "fetch_error": null,
 "ahead": 1, "behind": 2, "unpushed": 0, "diverged": true, "mergeable": true,
 "incoming": [{"author": "Ann", "subject": "Add a residual plot", "when": "…"}],
 "changes": [{"path": "tabs/a.py", "status": "modified", "blocked": null}, {"path": ".env", "status": "added", "blocked": "looks like a secret"}],
 "conflicts": [], "in_progress": null, "default_branch": "main", "work_branch": "bob/noise-slider",
 "pull_request": {"branch": "bob/noise-slider", "url": "https://github.com/team/gas-laws/compare/main...bob/noise-slider?expand=1&title=…",
                  "created": false, "merged": false, "pushed": true, "message": null},
 "review": null,
 "actions": {"pull": {"ok": false, "why": "…"}, "combine": {"ok": true, "why": null}, "resolve": {"ok": false, "why": "…"}, "share": {"ok": true, "why": null}, "publish": {"ok": false, "why": "…"}}}
```

`ahead` and `behind` count against the default branch as last fetched (`behind` also what a teammate pushed to the same
work branch); `unpushed` are commits only this computer has. `conflicts` are files with an unfinished merge, or, when
`mergeable` is false, the files both sides changed on the same lines. `mergeable` is `null` when there is nothing to
merge or git is older than 2.38. `pull_request.url` is GitHub's page with title and text filled in, or the pull request
itself (`created: true`) when the GitHub command line tool is installed and signed in; `null` with a `message` for
another host. Files that look like keys, hold conflict markers or are over 100 MB are `blocked` and never shared. The
project's write lock is held while git changes the folder; the calls are refused while agents work, a build waits for an
answer, a merge or rebase is unfinished, or no branch is checked out.

## Usage reports

Computed from run events, so they need no extra logging. Each Claude call records its model. Calls of a step that was rejected in the end are recorded as `agent.billed` (`usage`, `outcome: "rejected"`), so reports match the spend ledger. `GET /runs/{id}/report` returns one run: totals per agent (`agents`, with the models used) and per model (`models`), cost,
calls and output tokens per agent and step, repair rounds, revisions, rejected outputs grouped by kind
and failed test runs grouped by kind (`assertion`, `bokeh_load`, `missing_package`, `syntax`,
`import_error`, `timeout`, `exception`). `GET /reports?project_id=` aggregates real (priced,
not replayed) runs and lists `recurring` problems (two or more) with a hint of the skill that could
prevent them; `include_replayed=1` adds replayed runs. `PYTHONPATH=src .venv/bin/python -m
module_platform.reports` writes the same summary to `var/reports/usage.md`. The console shows it in the
Usage tab.

## Criterion questions

When tests tied to an acceptance criterion still fail after one repair round, and every failure is an
assertion in a test named after a criterion ID (`test_ac1_...`, no crash, no Bokeh load error), the
Builder is asked once per criterion and request whether the code or the threshold is wrong, in a build, a feature or a change. A `threshold` verdict is
accepted only when its `measured` value appears in the real test output; then the run pauses
(`awaiting_user`, event `criterion.question` with `criterion_id`, `statement`, `measured`, `current`,
`proposed`, `reason`). A `code_bug` verdict keeps repairing (event `criterion.checked`).

`POST /runs/{id}/criterion` with `{"decision": "accept" | "keep" | "stop"}` answers it (HTTP 202;
event `criterion.answered`). `accept` lets the Builder change only that assertion (`criterion.amended`,
listed in the final summary and given to the Tester), `keep` gives the Builder further repair rounds
(`criterion.kept`), `stop` hands over what is there with the point open. Chat returns 400 while a question waits.

## Limits that were guessed

A new test that misses its limit by less than ten times goes to the Tester (strong model, one call, once for each test) before any repair, when
the limit is not the user's. When no correct implementation can meet it, the limit is corrected in the test and in the criterion; else the
repair is told what is wrong. Event `limits.checked`: `tests`, `corrected` (test -> why). `tests.judged` and `tests.changed` follow as for a repair.

## Tests about the whole module

At the end of a build or change that wrote tests, the tests that look at the whole app run once more on a copy with an empty tab. Event
`tests.whole_module` names those that then fail; the Builder corrects them and they are run with that tab again, or they stay and the summary says so (`left`; `tried` when a repair was really made, so that it is not paid for again).

## Changes to failing tests

A repair that changes what a failing test checks (its body, decorators, or the helpers, constants and fixtures it uses in
its file; its deletion; a support file under `tests/` it imports) goes to the Tester on the strong model before it is
applied, one call per repair (a Builder working with tools gets the ruling at once and corrects its copy: `build.edit_refused`). Comments, messages, formatting, added assertions and another way to find a widget are not
sent. A suite that ran out of time counts the test it was in as failing. Event `tests.judged`: `tests`, `unfair`, `fair`
(test -> reason), `paths`, `reason`, `advice`. Unfair edits, and every deletion in the same repair, are dropped
(`build.repair_refused`) and the rest is kept. The checks also fail when a planned test was skipped, or when a test that failed
before is skipped or gone without a ruling (`build.checks` lists them in `must_run`).

A fix for the look of the page may not change what a plot computes or, with the default settings, the numbers it draws. When it does, the Tester rules on it before it is written: event
`plots.judged` with `plotted` (data source and column, or series, plot and tab), `allowed` and `reason`. A refused fix is asked for once more. The summary of a
change also lists controls and example data the module already had that now start at something else.

Every repair that writes or deletes a file under `tests/` keeps a diff in the run's records (`artifacts/test-changes/<build or
revision-N>/NN-<label>.diff`; event `tests.changed`: `label`, `files`, `tests` that now check something else, `path`). The build
summary, and the message of a finished change, list every test that ends up expecting something else than before the repairs, with
the line that changed and whether the Tester approved it.

## Read before it runs

Before an answer of the Builder is written, its Python files are read together with the module's (`static_pass.py`): a name another
file does not define, a package that is not installed, Bokeh names, keywords and uses of `select()` that do not exist (asked of the
module's own interpreter). For a build, a feature or a change also the loose ends below and pages whose text is not in English. The
Builder is asked once more for the files concerned (event `artifact.rejected`), and the second answer is taken as it is. A repair with
tools is told once when it calls `finish`. A plan artifact in another language is sent back once, too. If the second answer fails other checks, the first one is taken. What stays is named in the
closing message (a plan: `artifact.accepted_with_notes`), never a reason to stop.

## Parts left unconnected

Passing tests do not show that a change is complete. After the checks pass, the platform looks for data that is read but that no
file stores (every entry of the tabs' shared `storage`), for a control whose value no file reads, also from `storage` (both `loose_ends.py`) and for names
that are not there (`static_pass.py`), by code and only what this work added, and takes the
Builder's own `unfinished` list from its `file_set`. When there is any, the Builder gets one step to finish it, with the files it needs
and a test that does what the user does. Events: `change.unfinished` (`label`, `found`, `said`) and `change.finished` (`passed`,
`files`, `left`). What is still open is among the open points (`open`), and also in `unfinished` of `revision.completed` or `build.completed`. The
message also says when a change to `engine/` or `tabs/` came without a test.

## Spend

Money spent with the same key outside this copy, such as test rounds on scratch data, can be written down in
`var/spend-elsewhere.json` as `[{"label", "usd"}]`: it is shown, and counts against the total budget.

`GET /spend` returns `{"spend": {"total_usd", "budget_usd", "calls", "by_model", "by_project",
"module_budget_usd", "elsewhere": [{"label", "usd"}], "all_usd"}}`, or `{"spend": null}` when the Claude provider is not configured. Calls are
priced from real token usage and persisted in `var/spend.json`, which is read again and changed under a file lock
(`spend.json.lock`), so two copies of the platform on the same data keep one total and share one budget. A call is refused with a
`ProviderError` once the total reaches `CLAUDE_BUDGET_USD` (default 90) or one project reaches
`CLAUDE_MODULE_BUDGET_USD` (default 1.00).

## Events

`GET /runs/{run_id}/events/stream?after=0` is a server-sent event stream
(`event: run_event`, `id` = sequence; resumes from `Last-Event-ID`). It sends an
`event: end` and closes when the run is no longer `active` (paused, finished or
failed); reopen it from the last sequence after the next user message.

While the run is active the stream also carries `event: activity`: what the agents do between two events, as a list of
`{"id", "agent_id", "text", "passing", "age"}`. `agent_id` is an agent or `platform` (checks and browser: code), `age` the seconds since the line
began. The same `id` with other text is the same thing further on; a `passing` line ("Thinking") goes when the next comes. It is
read off the answer while it arrives and off the Builder's tools (`activity.py`), costs no tokens, is kept in memory only, and has
no sequence: a new connection gets the lines of now. The record of the work stays the events.

Workflow event types: `brief.*` (see Guided setup), `workflow.started`, `handoff.requested`, `agent.started`
(lists the skills loaded and the estimated prompt size), `agent.completed`,
`artifact.rejected`, `artifact.accepted`, `plan.ready`, `question.asked`,
`workflow.paused`, `question.answered`, `handoff.returned`, `workflow.completed`,
`agent.failed`.

`GET /runs/{run_id}/artifacts` returns the accepted artifacts by name
(`task_spec`, `research_brief`, `design_spec`, `test_plan`, `project_plan`).
See [process.md](process.md).

`GET /runs/{run_id}/events?after=0`

Events have monotonically increasing sequence numbers. Future SSE delivery will use the same sequence for resume.

## Workflow transition

`POST /runs/{run_id}/transitions`

```json
{"stage":"planning","reason":"Intake is complete"}
```

This endpoint is an internal/development surface until authorization rules are implemented.

## Error shape

```json
{"error":{"code":"invalid_request","message":"goal is required"}}
```
