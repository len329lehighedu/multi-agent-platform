# Team work and guided setup (design, 2026-12-27)

The platform is one GitHub repo that each member clones and runs locally with their own API key. A module lives in its
**own** GitHub repo, cloned next to the platform. This page is the contract between the parts being built in parallel;
`docs/api-contract.md` takes over once they are merged.

```text
work/
  multi-agent-platform/     the platform (git pull to update it); records stay in its var/
  modules/<Name>/           one clone per module, shared through GitHub
```

## The loop (pull requests)

The owner's picture (2026-12-27): a coding agent such as Claude Code, without a subscription for each student. Everyone has the platform and a
clone of the module repo, and works the way developers do:

1. **Get latest**: the newest `main` from GitHub is in the folder and in the platform.
2. **Prompt**: the agents plan, build and check the feature in that folder.
3. **Open a pull request**: the platform puts the chosen files on a branch of their own, commits, pushes, and opens the pull
   request with its text already written (goal, what changed, what was checked).
4. **Review** on GitHub, and in the platform: a teammate's branch can be previewed and checked without disturbing one's own folder.
5. **Merge** on GitHub. Everyone gets latest; the author's folder goes back to `main`.

`main` always works; nobody pushes to it from the platform unless they choose to.

## Principles

- Agents never run git. The platform runs git only when the developer presses a button that says what it does.
- Never lose anyone's work: no force push, `reset --hard`, `clean` or `stash`. The platform changes branch in two cases only, both on a
  click: a new work branch from the current state (uncommitted files come along), and back to `main` from a clean folder once the work
  is merged. When unsure, refuse and say why in one plain sentence with the next step.
- Plain words in the console: "Get latest", "Share my changes", "2 new from the team". Git terms only in details.
- Platform records stay in `var/`. One exception, for the team: `docs/history/<date>-<slug>.md` in a linked module, a short note
  per finished build or feature (goal, criteria, decisions, what was checked), so a teammate's agents know why things are as
  they are. One file per feature, so members rarely touch the same one.

## Team API (`/api/v1`)

Errors use the usual envelope; a refusal is 409 with a plain `message`.

| Call | Does |
| --- | --- |
| `GET /module-folders` | `{"root", "items": [{"path", "name", "entry", "repo", "remote_url", "linked_project_id"}]}`: module folders found in the modules folder (`MODULE_FOUNDRY_MODULES`, default `modules/` next to the platform) |
| `POST /projects/clone` `{"url", "name"?}` | clones into the modules folder and links it; 201 with the project |
| `POST /projects` `{"name", "module_path"}` and `POST /module-folder` `{"module_path"}` | link an existing folder (exists today) |
| `GET /projects/{id}/team?fetch=1` | the team state below; `fetch=1` asks GitHub first |
| `POST /projects/{id}/team/publish` `{"remote_url"}` | first share of a module that lives in the platform: copies it to the modules folder, adds `.gitignore`, first commit, pushes to the empty repo, links the project to that folder |
| `POST /projects/{id}/team/pull` | Get latest, only onto a clean folder. On `main`: fast-forward. On a work branch that is merged: back to `main`, then fast-forward. Then the module's checks run and what fails is said |
| `POST /projects/{id}/team/combine` | on a work branch not merged yet while `main` moved, or diverged: merge the newest `main` in when that is clean, run the module's checks |
| `POST /projects/{id}/team/share` `{"message", "paths": [...], "mode"?, "title"?, "description"?, "share_anyway"?}` | checks, then commit of exactly these paths. `mode` `pull_request` (default): on `main` first a new branch `<name>/<slug>`; push the branch; returns `pull_request`. On an open work branch it updates the same pull request. `mode` `direct`: push to the current branch |
| `GET /projects/{id}/team/share-draft` | `{"message", "title", "description", "paths"}` suggested by code from the finished runs and their checks |
| `GET /projects/{id}/team/branches` | teammates' branches not merged yet: `[{"branch", "author", "subject", "when", "ahead", "files", "mergeable"}]` |
| `POST /projects/{id}/team/review` `{"branch"}` | check out that branch in a separate folder under `var/` (a git worktree), run its checks, start its preview; the member's own folder is untouched. `DELETE` ends it |

```json
{"linked": true, "path": "/work/modules/Gas_Laws", "git_installed": true, "repo": true, "branch": "main",
 "remote_url": "https://github.com/team/gas-laws", "fetched_at": "…", "fetch_error": null,
 "ahead": 1, "behind": 2, "diverged": true, "mergeable": true,
 "incoming": [{"author": "Bob", "subject": "Add noise slider", "when": "…"}],
 "changes": [{"path": "tabs/a.py", "status": "modified", "blocked": null}, {"path": ".env", "status": "added", "blocked": "looks like a secret"}],
 "conflicts": [],
 "default_branch": "main", "work_branch": null,
 "pull_request": {"branch": "bob/noise-slider", "url": "https://github.com/team/gas-laws/compare/main...bob/noise-slider?expand=1", "created": false, "merged": false},
 "actions": {"pull": {"ok": false, "why": "You have 1 change that is not shared yet. Share it first."},
             "combine": {"ok": true, "why": null}, "share": {"ok": true, "why": null}, "publish": {"ok": false, "why": "…"}}}
```

`pull_request.url` is GitHub's own page with title and text filled in, so no token is needed: one click there creates it. When the GitHub
command line tool is installed and signed in, the platform creates it itself (`created: true`, `url` is the pull request). `merged` is
true also after a squash merge (merging the branch into the newest `main` would change nothing).

The console shows a button when its action is `ok`, and `why` when it is not.

## Guided setup API

`POST /runs` accepts `"setup": true` (the console sends it; without it a run plans at once, as before). The first chat message then
starts the setup instead of the plan: the event `brief.proposed` carries a brief, the run is `awaiting_user`, and `GET /runs/{id}`
returns it as `brief`.

```json
{"round": 1, "status": "proposed", "topic": "Principal component analysis", "understanding": "two sentences: what the lesson is about and why it matters",
 "features": [{"id": "F1", "title": "Scree plot", "why": "one line for someone who has never seen it", "level": "core", "selected": true}],
 "questions": [{"id": "Q1", "group": "Learners", "question": "Who is it for?", "why": "decides how much theory the page carries",
                "options": [{"value": "first_year", "label": "First-year students", "explain": "little linear algebra"}],
                "recommended": ["first_year"], "multiple": false}],
 "assumptions": ["…"], "out_of_scope": ["…"]}
```

`level` is `core`, `recommended` or `advanced`. Every question also accepts free text and "I don't know yet".

`POST /runs/{id}/brief` (202) `{"action", "features": {"F1": true}, "answers": {"Q1": ["first_year"]}, "unsure": ["Q3"], "notes": "free text"}`

- `confirm`: the brief is settled (`brief.confirmed`) and planning starts from it; unanswered questions take the recommendation.
- `refine`: the agent answers what the user was unsure about, resolves contradictions, and proposes the next round (at most 3).
- A chat message while a brief is open counts as `refine` with that text as `notes`.

A short prompt gets more questions (6 to 10), a detailed one only what it leaves open. Every selected feature becomes at least one
acceptance criterion (checked by code), and the build summary says for each one whether it is there and how that was checked.
