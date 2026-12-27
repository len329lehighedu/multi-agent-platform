# Team work and guided setup (design, 2026-12-27)

The platform is one GitHub repo that each member clones and runs locally with their own API key. A module lives in its
**own** GitHub repo, cloned next to the platform. This page is the contract between the parts being built in parallel;
`docs/api-contract.md` takes over once they are merged.

```text
work/
  multi-agent-platform/     the platform (git pull to update it); records stay in its var/
  modules/<Name>/           one clone per module, shared through GitHub
```

## Principles

- Agents never run git. The platform runs git only when the developer presses a button that says what it does.
- Never lose anyone's work: no force push, `reset --hard`, `clean`, `stash`, or branch switching. When unsure, refuse and say why
  in one plain sentence with the next step.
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
| `POST /projects/{id}/team/pull` | Get latest: only onto a clean folder, only fast-forward |
| `POST /projects/{id}/team/combine` | histories diverged but merge cleanly: merge, run the module's checks |
| `POST /projects/{id}/team/share` `{"message", "paths": [...]}` | checks, commit of exactly these paths, push |

```json
{"linked": true, "path": "/work/modules/Gas_Laws", "git_installed": true, "repo": true, "branch": "main",
 "remote_url": "https://github.com/team/gas-laws", "fetched_at": "…", "fetch_error": null,
 "ahead": 1, "behind": 2, "diverged": true, "mergeable": true,
 "incoming": [{"author": "Bob", "subject": "Add noise slider", "when": "…"}],
 "changes": [{"path": "tabs/a.py", "status": "modified", "blocked": null}, {"path": ".env", "status": "added", "blocked": "looks like a secret"}],
 "conflicts": [],
 "actions": {"pull": {"ok": false, "why": "You have 1 change that is not shared yet. Share it first."},
             "combine": {"ok": true, "why": null}, "share": {"ok": true, "why": null}, "publish": {"ok": false, "why": "…"}}}
```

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
