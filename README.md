# Module Foundry

API-first multi-agent development environment for building reviewable STEM learning modules.

This repository is being rebuilt as a product that next year's cohort can use through a chat interface. A user creates a run, talks with specialist agents, reviews decisions, watches implementation and QA progress, and receives a module workspace plus traceable evidence.

**New here? Read the [user guide](docs/user-guide.md):** setup, building a module, working as a team, and what to do when something fails.

## Start

You need Python 3.12, 3.13 or 3.14, not 3.15 yet ([python.org](https://www.python.org/downloads/); on Windows tick "Add python.exe to PATH") and, for
the check of each module in a real browser, Chrome, Edge or Chromium. macOS, Windows and Linux work the same way:

```bash
git clone https://github.com/len329lehighedu/multi-agent-platform.git
cd multi-agent-platform
./run.sh                # on Windows: double-click run.bat, or type run.bat
```

The first start makes the `.venv` folder, installs the packages (a few minutes) and creates `.env`. Open `.env`, put your API key after
`CLAUDE_API_KEY=`, stop with Ctrl+C and start again. Then open <http://127.0.0.1:8080>.

- **Without a key** every run is a free recorded demo, whatever you ask for; the start and the console say so. To choose that on purpose, set
  `MODULE_FOUNDRY_PROVIDER=replay` in `.env`.
- **What is ready, what is missing:** `./run.sh --check` says it in one list and changes nothing (exit code 1 when something is left for you).
- **Update:** stop the platform, `git pull`, run `./run.sh` again. It installs packages only when their list changed. Your modules, runs and `.env` stay.
- **Port 8080 is taken:** `./run.sh --port 8090`, or `PORT=8090` in `.env` to keep it.
- **One key per person.** Your modules and your spending record stay in `var/` on your computer, so the budgets in `.env` count only your own calls.
  Give each person their own key with its own limit in the Claude Console, and never commit or share `.env`.
- **PyTorch is optional**, for modules such as PINNs: `.venv/bin/python -m pip install -r requirements-modules.txt`
  (Windows: `.venv\Scripts\python -m pip ...`). It has no build for Macs with an Intel processor.
- **No browser to install?** `.venv/bin/python -m playwright install chromium` (Windows: `.venv\Scripts\python -m ...`) adds one for the platform only.

### By hand

The same steps without `run.py`. macOS and Linux:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.lock.txt
cp .env.example .env
PYTHONPATH=src .venv/bin/python -m module_platform
```

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\python -m pip install -r requirements.lock.txt
Copy-Item .env.example .env
$env:PYTHONPATH = "src"; $env:PYTHONUTF8 = "1"; .venv\Scripts\python -m module_platform
```

## Working as a team

Each module lives in its own GitHub repo, and everyone works on it through pull requests, with the platform writing the code.

**The lead, once per module:** create an empty repo on GitHub, add the others under Settings > Collaborators, and share the module to it from
the platform. Optional: protect `main` (Settings > Branches, require a pull request), so that nothing reaches it without a review.

**Each person, once:** clone the platform and start it with their own key (above), install [git](https://git-scm.com/downloads), press **This
computer** at the bottom left of the module library and do what is marked there (your name in git, and signing in to GitHub), accept the invitation to the module repo, and open that repo in the platform.
GitHub Desktop is not enough: it keeps its git and its sign-in to itself.

**Then, for each piece of work:**

1. **Get latest**, so you start from what the others finished.
2. **Prompt**: the agents plan, build and check the feature in your copy of the module.
3. **Open a pull request**: the platform puts your changes on their own branch and writes the text.
4. **Review**: a teammate reads it on GitHub, or tries the branch in their platform.
5. **Merge** on GitHub. Everyone gets latest, and the next piece starts from there.

Smaller pieces, one tab or one feature each, are easier to review and rarely collide. The design is in
[docs/team-and-setup-design.md](docs/team-and-setup-design.md).

## Settings

Providers (the server picks one with `MODULE_FOUNDRY_PROVIDER`; the default is `replay`):

- `claude` — live calls; needs `CLAUDE_API_KEY` and `CLAUDE_MODEL` (the strong model, for example
  `claude-sonnet-5-5`) in the ignored `.env`. Optional: `CLAUDE_MODEL_FAST` (default
  `claude-haiku-5-5`), `CLAUDE_MODEL_STRONG`, `CLAUDE_BUDGET_USD` (total stop, default 90),
  `CLAUDE_MODULE_BUDGET_USD` (per project, default 1.00), `CLAUDE_THINKING_FAST=on` (thinking is
  off for fast models), `CLAUDE_EFFORT_FAST` / `CLAUDE_EFFORT_STRONG`. Spend is at `/api/v1/spend`.
- `openai` — live calls; needs `OPENAI_API_KEY` (and optional `OPENAI_MODEL`) in the ignored `.env`.
- `replay` — a recorded run from `config/replay/demo.json`; works offline, useful as a demo fallback. Set `REPLAY_DELAY` (seconds, default 1.2) to pace it.

Create a run:

```bash
curl -X POST http://127.0.0.1:8080/api/v1/runs \
  -H 'Content-Type: application/json' \
  -d '{"goal":"Build an interactive heat-transfer module"}'
```

## What is inside

The current foundation provides:

- persistent runs, messages, stages, and event history;
- an HTTP API for a future web chat client;
- a framework-neutral model-provider interface;
- an agent catalog loaded from versioned repository configuration;
- one folder per module, created by the agents or uploaded, downloaded as a .zip that runs with `python3 flask_app.py`;
- explicit, validated workflow transitions;

The developer console at `/` shows the orchestrator handing work to the Planner, Architect, Builder and QA agents, with a live graph, stage tracker and event timeline. The Project Manager, Researcher, Builder and Tester each return a validated artifact, and the Project Manager ends with one consolidated plan: what the module does, the algorithm, how success is defined, and what you can do with the MVP. After you approve the plan, the Builder writes the module, its tests run, and the page is checked in a browser. The Project Manager may pause the run to ask you one question. See [docs/process.md](docs/process.md).

## Architecture

```text
Web chat / cohort UI
        │ HTTP + event stream
        ▼
Module Foundry API
        │
        ├── run store
        ├── orchestrator state machine
        ├── agent catalog
        ├── model-provider adapter
        └── workspace manager
                │
                ▼
        one module folder per project (upload / download .zip)
```

See [architecture.md](docs/architecture.md), [product-vision.md](docs/product-vision.md),
[agent-contract.md](docs/agent-contract.md), and [api-contract.md](docs/api-contract.md).

## Verify

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```

On every push GitHub runs the same suite on Linux, Windows and macOS, and does what a newcomer does on seven kinds of computer: clone, start, build a
module in a browser, download it and run it (`scripts/walk_through.py`, `.github/workflows/tests.yml`).

## Repository map

```text
run.sh, run.bat           start the platform (they find Python and call run.py, which sets everything up)
apps/web/                 developer console (workflow viewer)
config/agents/            role prompts + manifest (skills, model tier)
config/skills/            16 role-owned skills, loaded by the orchestrator
config/schemas/           artifact schemas (task_spec, research_brief, ...)
config/replay/            recorded agent responses for offline demos
docs/                     product, architecture, and API decisions
src/module_platform/      API-independent orchestration core + Flask adapter
tests/                    foundation acceptance tests
var/                      local run state, logs and rollback snapshots (ignored)
```

Deferred work is tracked in [docs/deferred-decisions.md](docs/deferred-decisions.md).

## Credits

- Icons of the agents, the workspace tabs and the choices: [Diggicons](https://diggicons.devs.dev), adapted from Solar by 480 Design,
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/); the line width was changed. The GitHub mark is a trademark of GitHub.
- Font: Hanken Grotesk, SIL Open Font License 1.1 ([details](apps/web/static/fonts/README.md)).
