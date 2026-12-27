# Console redesign

**The layout of both pages changed on 2026-12-27: see "Library and module page, second design" right below. Where the older sections
describe library cards, "Recent runs", the run bar or the download in the header, that section wins.**

## Library and module page, second design (2026-12-27)

Chosen by the owner from three drawn options (quiet rows, wide bands, dark column): the rows that open in place, with the light grey column.

**Library.** No top bar and no boxes: two flat grounds.

- The grey column holds the logo, New module, Needs you (with the reason under each waiting module), and every module as a quiet heading
  with its features under it, so it is clear which feature belongs to which module. A heading folds its features. The filled row is the
  one that was open last. The API spend stays at the bottom; only the features scroll.
- On white, one row per module: a small plot, the title, the project name, the state, the version and when. A row opens in place (one at
  a time) with the plot, what it teaches, its last four features, Open module, Download .zip and Delete.
- A feature shows a name, not the sentence that asked for it (`board.run_names`): the title the agents gave it, without "feature for the
  SINDy module"; a feature asked for again is "try 2". The full request is the tooltip.
- A dot always stands next to a word or a tooltip that says the state. A plan that waits for approval is amber, not "Built".
- What was open last and which modules are folded is kept in the browser (`localStorage`), not on the server.

**Module page.** The run bar is gone; everything sits in one bar over the module:

- chat and home buttons, Get latest / Prompt / Pull request / Review, the feature on screen (a menu of the module's other features), New
  feature, then what is not shared yet and the team buttons. A longer team message takes its own line, together with its buttons.
- The chat is 3/8 of the width (it was 5/12), so the module is wider.
- The phase ("Working", "Plan to approve") and the stage track sit over the conversation, only while there is something to say.
- Download left this page (it is in the library). The problem report moved to the end of the Checks tab; failure cards keep theirs.

Under 900 px the column becomes a short head and the features are reached from each row.

**After the owner used it (same day).**

- The logo has one size and one place on both pages, so it does not move when a module opens. The header, the toolbar and the chat share
  the grey of the library's column; only the workspace is white.
- Full view stays when a file dialog opens. The browser always ends its own full screen then; the module keeps the whole window, and
  "Fill the screen" brings the browser's full screen back. Esc leaves the browser's full screen first, then full view.
- "Open a folder" is a folder browser: places (Modules, Home, Desktop, Documents, Downloads, disks), Up, and a click to go in. Modules are
  marked and chosen with one click. The path can still be typed under it.

## First redesign

Status: implemented on branch `ui-redesign` (December 2026). Scope: the home (module
library) and the project console in `apps/web/`. No API route, event or backend file changes.

## What stays

The owner likes the current console, so this is an evolution, not a new look:

- The white "lab" instrument panel: `#f5f7fa` ground, white surfaces, ink `#0f1722`, one brand blue,
  amber = needs a human, green = verified, red = failed. Sans for reading, mono only for data.
- Module library home, the pipeline board, chat on the left, Module / Agents / Files / Usage on the right,
  the collapsible chat rail, the agent graph.
- Every element id the JavaScript uses, every route, every event handler and its meaning.

## What is wrong today

1. **Activity floods the chat.** A feature run writes 60+ activity lines between two messages; the plan
   and the questions get lost. Coding agents (Claude Code, Codex) fold tool calls into one collapsible
   row per burst and keep the conversation readable.
2. **Status is scattered.** The stage pills sit above the tabs, the phase text sits under the composer,
   the gates (question, plan approval, threshold, failure) look like ordinary hints.
3. **"Failed" is a dead end.** A failed run shows a red line and a disabled composer; the only way out is
   a small Retry button, when the server allows it.
4. **The home answers "what exists" but not "what needs me".** The pipeline board is folded away; the
   library cards only link through their title and carry a status eyebrow.
5. **Small craft debts.** 84 px top bar, equal-width stage boxes with a blinking cursor, unicode arrows as
   icons, tabs without arrow-key navigation, mono used for prose (status line, prompt).

## Patterns borrowed

| From | Pattern | Here |
| --- | --- | --- |
| Claude Code (desktop) | Tool calls fold into one row; plan approval is a card; side panes for diff, preview, files | Activity groups, gate cards, workspace pane with tabs |
| Codex (app and web) | Task list with status and "Needs input"; diff with +/- counts; live task sidebar | "Needs you" and "Recent runs" on the home; change counts in Files |
| Lab notebooks, Jupyter, Observable | A run is a protocol: numbered steps, timestamps, evidence next to claims | Stage track named as protocol steps; mono timestamps and run ids |
| The SINDy exemplar | Figure first, then text that teaches | Library cards keep the plot cover; the whole card opens the project |

## Home

```text
┌─ STEM VISUALIZATION ── / Library ─────────────────────────────── [ New module ] ┐
├──────────────────────────────────────────────────────────────────────────────────┤
│ Module library                         4 projects · 3 modules · 0 need you  $$▮▯ │
│ ┌ new-module form (create | upload) — unchanged, shown on "New module" ───────┐ │
│ ┌──────────────────────────────────────────────────┐ ┌─ Needs you ───────────┐ │
│ │ [cover] [cover] [cover]                          │ │ ● kNN · plan to approve│ │
│ │ title   title   title       (whole card = link)  │ │ (empty: "Nothing is   │ │
│ │ objective                                         │ │  waiting for you.")   │ │
│ │ Method / Audience                                 │ ├─ Recent runs ─────────┤ │
│ │ ▮▮▮▮▮▯ stage track · v1 · 19 files · 3 d ago  ↓  │ │ ✓ Feature · Regression │ │
│ └──────────────────────────────────────────────────┘ │ ✓ Module  · PINNs      │ │
│                                                        └───────────────────────┘ │
│ ▸ Project pipeline (board, unchanged)                                             │
└──────────────────────────────────────────────────────────────────────────────────┘
```

- **Needs you** lists every project whose latest run waits for the developer, with the reason the server
  already gives (`column`, `reason`). It sits first in reading order.
- **Recent runs** is a Codex-style task list built from `projects[].runs`: status icon, kind, goal,
  project, time. A row opens that run.
- Library cards lose the status eyebrow; status moves into a footer with the six-step stage track,
  version, file count and relative time. The title link stretches over the card; Download stays its
  own link.

## Project console

```text
┌─ STEM VISUALIZATION ── / Library / Regression ──────────── [Download .zip] [New feature] ┐
├─ Run bar ────────────────────────────────────────────────────────────────────────────────┤
│ Feature: Add cross-validation ▾   Scope ─ Plan ─ Design ─ Build ─ Test ─ Review   ● Ready │
├──────────────────────────────────┬───────────────────────────────────────────────────────┤
│ Conversation        [activity] « │ Module  Agents  Files  Usage            running · Reload│
│                                  │ ┌───────────────────────────────────────────────────┐ │
│ You                              │ │                                                   │ │
│   Add a cross-validation tab…    │ │          live module / agent graph / files        │ │
│ ▸ 14 steps · Tester replied  ✓   │ │                                                   │ │
│ PM  Project plan …               │ │                                                   │ │
│ ▸ 31 steps · Feature verified ✓  │ │                                                   │ │
│   files: engine/cv.py tabs/cv.py │ │                                                   │ │
│ ┌ gate card (question / plan /  ┐│ │                                                   │ │
│ │ threshold / failure + actions)││ │                                                   │ │
│ ┌ composer ─────────────────────┐│ │                                                   │ │
│ │ Describe a change…            ││ │                                                   │ │
│ │ (Change | New feature)  ⌘↵ Send│ └───────────────────────────────────────────────────┘ │
└──────────────────────────────────┴───────────────────────────────────────────────────────┘
```

- **Run bar** joins the run picker, the stage track and the phase in one line. Stages keep their server
  names in the data but read as protocol steps: Scope, Plan, Design, Build, Test, Review.
- **Activity groups**: consecutive activity events fold into one `<details>` row: icon, count, the latest
  step that says something (a failure stays in the row). Groups open folded; the newest breathes while
  agents work; each step carries its time. "Agent activity" still hides them all. A reopened run places
  each stored message at its `message.created` event, so history interleaves like the live view.
- **File chips**: `build.files_written` lists files as buttons that open the file in the Files tab.
- **Messages**: your messages keep the blue bubble; agent messages are plain text under the agent name,
  like a transcript; the project plan is a document card.
- **Gate cards** above the composer: question, plan approval, threshold decision and failure all share one
  card shape (icon, title, plain-language text, actions), amber for "needs you", red for "failed".
- **Composer**: one box with the mode switch and Send inside it, a `⌘↵` hint, the prompt in sans.
- **Workspace**: one pane with underline tabs (arrow keys move between them), the preview state at the
  right of the tab strip.

### Second pass: reading and evidence

- **Type**: one sans for everything people read: Hanken Grotesk (OFL, self-hosted in
  `apps/web/static/fonts/`), an open stand-in for the sans in Claude's apps, which is not licensed for
  reuse. Mono is kept for code, paths, diffs, test output and raw errors only.
- **Agent messages as text**: a light Markdown pass in the browser (`renderMarkdown()` in `app.js`): the
  `PROJECT PLAN:` line becomes the plan title, short lines before a list become headings, `-`/`1.`
  lists, fenced code, inline `code` and bold, `Label:` lead-ins in bold, and test outcomes (passed,
  failed, blocked, not run, ready for review) as small coloured marks. Your own messages stay verbatim.
- **Checks tab**: the run's evidence in one place, built from events already stored: QA verdict and
  counts; acceptance criteria with the cases that cover them and their status; test cases with the
  Tester's evidence; defects; each automated test round (command, time, output folded); the visual
  review. The tab badge shows the failing count, or `!` when the verdict is not ready for review.
- **Files tab**: each changed file shows `+added −removed` lines, the summary adds the total, and
  "Changed only" filters the list. Counts come from the existing `/diff` route, so they are measured
  against the baseline (upload or first build), not per run. A per-run view needs a diff between two
  commits, which no route offers today.

## Failure card slot

Today a failure ends in a red line and, sometimes, Retry. The card turns it into a way forward; no failure
UI sends the developer to start over (owner feedback, December 2026):

```text
┌ ✕  The Builder could not finish                                    ┐
│ Plain-language reason (one or two sentences).                       │
│ ▸ Technical detail (the raw error, folded)                          │
│ [Keep going] [Keep going with a hint]                               │
│ Continues from the failed attempt and fixes what broke. (hint)      │
└─────────────────────────────────────────────────────────────────────┘
```

- The server words it: `GET /runs/{id}` returns `recovery` (`{kind, title, reason, detail, actions}`,
  computed from events by `recovery.py`) and `can_retry` (docs/api-contract.md). A failure event
  (`agent.failed`, `build.failed`, `revision.failed`) shows a client-side card at once and then
  fetches the run; the server's card replaces it if the console still shows that failure. No toast.
- Actions, the first one primary: `retry` posts `POST /runs/{id}/retry`; a retry with `note: true` opens a
  note box under the reason (prefilled from `prefill`, at most 1,000 characters, Escape cancels, ⌘↵
  sends) and posts `{"note": ...}`; `change` puts `prefill` in the composer in "Change this module"
  mode; `new_run` ("Plan it again", offered only when the diagnosis blames the request or plan) opens a
  blank run with `prefill` as the goal; `wait` has no button and reads as the hint line. The run bar
  reads "Stopped", and its long form "The agents stopped. Keep going, or give them a hint." Each action's `hint` shows under the buttons for the focused or hovered one.

## Guided setup (December 2026)

Most people type a thin prompt and are not sure yet what they want. A new run now plans with them first
(contract: docs/team-and-setup-design.md). The aim is one or two minutes with a knowledgeable colleague.

- New run: the bare prompt box gets a light guide instead of a long form. It has one line on what helps
  (topic or method, who it is for, data, what learners should be able to do) and three example starters
  that only fill the box. Change and feature runs keep their own short text.
- The console sends `setup: true` for every run that plans first, so not for "Change this module". A
  `brief.proposed` event opens a Brief tab (first in the workspace) and an amber gate in the composer with
  "Open the brief".
- The brief, top to bottom: the topic, round and status; one line for someone in a hurry (the recommended
  answers are already picked); what the agents understood; from round 2, what changed since the round
  before (computed in the console from the two briefs); features grouped core, recommended and advanced,
  each a checkbox card with its one-line why; questions grouped as fieldsets, with options side by side
  where they fit, the recommendation preselected and tagged, "Pick any" where several answers are allowed,
  and a "Something else" field and "I don't know yet" on every question; assumptions and what is left out;
  one notes field. A sticky bar holds "Ask me more / update" (refine, off in round 3) and
  "Looks right, make the plan" (confirm).
- A chat message while the brief is open goes out as refine, with the form's current choices and the text
  as notes, so typing never throws the ticks away.
- The brief on `GET /runs/{id}` carries what was sent before (`answers`, `unsure`, `other`, and `selected`
  on features), so the next round shows the developer's answers on any computer. localStorage only keeps
  edits not sent yet in this round, so a reload loses nothing. A question they were unsure about takes the
  new recommendation. Each question's own answer travels as `other`. From round 2, the server's
  `changes` (text and why) are shown when present, and otherwise the console works them out.
- After confirm the tab reads as a short record: the features kept and dropped, each answer, the notes.

## Team work on a shared module repo (December 2026)

Four students, no subscription each, working the way a coding agent does: get latest, prompt, open a pull
request on the module's GitHub repo, review, merge (contract: docs/team-and-setup-design.md, "The loop").
The words stay plain: "Get latest", "Open a pull request", "2 new from the team". Git terms only appear
under Details.

- New module has two more ways to start. "Open from GitHub" takes a pasted repo link (https or SSH) and
  posts `/projects/clone`. "Open a folder" (a list then, a folder browser since 2026-12-27, see the top) lists `GET /module-folders`, each tagged "Already open here",
  "Shared on GitHub" or "No flask_app.py", and also takes a typed path.
- A quiet strip under the run bar comes from `GET /projects/{id}/team`. On a linked project it starts with
  the loop as four small steps (Get latest, Prompt, Pull request, Review), with the current one marked, so
  a newcomer sees the shape without a tutorial. It then reads one of:
  - "Up to date with the team"
  - "2 new from the team" (first author and subject, the rest folded)
  - "3 changes not shared yet", with Open a pull request
  - "Your pull request is open" with its link, and Update the pull request when there are newer changes
  - "main has moved", with Bring it in (combine)
  - "Merged. Get latest to go back to main."

  It turns amber when GitHub cannot be reached and red on a conflict. A button shows only when its action
  is `ok`; otherwise the server's `why` appears. Checked with `fetch=1` when a linked project opens and on
  the refresh button, and without fetch after a build, a change or a saved file. Never in a loop.
- Open a pull request is a dialog. The title and description come from `team/share-draft`; the files have
  checkboxes, with the draft's paths ticked and blocked files left out with their reason. One button sends
  it. "Send straight to the shared version (main)" is a small choice folded under "Other ways to share".
  The result step links to GitHub: either the pull request itself, or GitHub's page with everything filled
  in and "one step left".
- Teammates' work (`team/branches`, hidden when the endpoint is missing) lists open pull requests with
  who, what, the number of files and when. "Try it" starts a review (`POST team/review`): its checks and
  its preview, in the Module tab, under a violet bar that says whose version it is, that Files and Checks
  still show one's own folder, and "Close their version" (`DELETE`). "Open on GitHub" opens the compare page.
- A module that lives in the platform gets "Share with my team", a two-step publish dialog.
- Saving is protected. Reading a file returns `X-File-Hash`, and the save sends it back as `base_hash`
  (the save answers with the new `hash`). A project without a run (just linked or uploaded) saves through
  `PUT /projects/{id}/files/...`. A file that changed underneath answers 409, and the editor keeps what was
  typed: "Load the new version", then "Put my text back" or "Copy my text".
- "Not shared yet" counts only files that can go out. Blocked ones (a secret, a large file) never do.
- Every message says what happened, whether the work is safe, and the next step. A refusal (409) adds
  that nothing was changed; other errors do not claim it.

Help when something goes wrong: every failure card ends with "Get a problem report" (from
`/runs/{id}/problem-report`, no keys in it) and one line saying to send the file to whoever is helping.
The end of the Checks tab has the same download. A plan older than the module (`plan.stale`, or `stale` on
the run) shows its message and files at the approve button; approving stays allowed. A run the platform
was closed during (`run.interrupted`) shows its message above the composer, next to the usual recovery
card. When `/config` returns a `notice` (the wanted provider is not in use, for example no API key so runs
replay a recorded demo), an amber line under the top bar says so on every page.

From the walkthrough on the real endpoints (two students new to git, December 2026):

- Until the plan is approved, the stage bar stays on Plan. The planning workflow moves the run through
  design, building and qa while every agent only plans its part, and the bar read as "Build done, Test
  done" when nothing was built.
- The team strip appears as soon as a first build finishes, without a reload.
- The Brief tab follows the run: once the plan is approved it says the Builder is working, after the
  build that the module was built from this brief.
- Words for newcomers: the Files panel counts "files changed since the last version" instead of
  "uncommitted changes"; a merged pull request says "Get latest to carry on from the team's version",
  not "go back to main"; a linked module's empty chat says edits reach the team through a pull request,
  not a .zip; the teammates list says "work your teammates sent to GitHub", since a pushed branch
  shows there before anyone opens the pull request.
- The share dialog's last step shows the backend's message plus one next step, not two sentences that
  say the same thing. The publish dialog's example link uses the module's name.
- An empty "why" line no longer takes a row in the team strip, so at 1280px it stays one line.

Both changed the same lines (`mergeable: false`, `actions.resolve.ok`): the strip says so ("A teammate
changed the same lines as your pull request in tabs/train_tab.py") in amber, not red, and its main button
is "Let the agents combine them", with one line: "They work on a copy. Your folder changes only if both
parts work together." While `POST .../team/resolve` runs (up to a few minutes) the strip is `aria-busy`,
its icon breathes (still under reduced motion) and the line says the folder stays as it is. The answer
opens a panel under the strip that stays until "Got it": `done.message`, then `done.choices` as "Where one
version had to win. Look at these:", and "Try the module", which opens the Module tab. A 409
`cannot_resolve` opens the same panel in red with the backend's message, which already says nothing
changed and how to do it by hand, plus the check output when there is one. A message that already says
nothing was changed no longer gets the console's own "nothing was changed" sentence added.

## Accessibility

- Keyboard: tabs follow the ARIA tab pattern (arrow keys, Home, End); activity groups are native
  `<details>`; library cards are one link each plus their Download link; gate actions are buttons.
- Contrast: all text pairs at or above 4.5:1 (checked by script), the green and faint greys darkened
  where they fell short on the tinted ground.
- Motion: one live cue (the running stage), off under `prefers-reduced-motion`.

## Not in this change

Live module beside the chat on wide screens, the details drawer and per-agent model choice stay as
planned in PRODUCT.md. Needing backend work, so left for the session that owns it: a per-run diff
(changes between a run's first and last commit), Stop for a running run, a live progress line while an
agent works, and a one-click rollback to an earlier version from the console.
