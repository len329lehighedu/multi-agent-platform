# Module Foundry development instructions

This repository is an API-first multi-agent product. Work from the repository root.

## Sources of truth

- Product behavior: `docs/product-vision.md`
- Architecture boundaries: `docs/architecture.md`
- HTTP contract: `docs/api-contract.md`
- Faults seen before, and what stops them: `docs/known-faults.md`
- Runtime agent definitions: `config/agents/`
- Runtime skill content: `config/skills/`
- Python implementation: `src/module_platform/`

Do not add generated learning modules to the product root. Each project's module is one folder named after the project under the configured data root: created by the agents, or uploaded (a folder or a .zip, copied in; the developer's original is never touched), and downloaded as a .zip that runs with `python3 flask_app.py`. A project may instead be linked to a folder outside the platform: usually a clone of the module's own GitHub repository in the modules folder, shared by a team. Agents never run git, and a run never commits, stages or switches branches (it reads git status and diffs only); git changes something only in `team.py`, on an explicit click by the developer (get latest, share as a pull request, combine, publish). There, never force push, `reset --hard`, `clean` or `stash`; change branch only to start a work branch or to go back to the default branch once the work is merged; refuse with a plain sentence when unsure. A linked folder is one people work in too: compare a file with what the agent was shown before writing it, and never undo or overwrite what someone else changed. Platform records (run artifacts, logs, preview logs, rollback snapshots, the upload baseline, a teammate's branch checked out for review) stay under the data root and never go into a module folder; the one exception is a short note per finished build or feature in a linked module's `docs/history/`, written by code for the team. Do not make the orchestration core depend directly on a specific model vendor or web framework.

Everything in this repository, and everything the agents write into a module, is in English, whatever language people write their prompts in. Examples and test data for names with other letters use other languages than Vietnamese.

A fault seen once in a build is not closed by a sentence in a skill. It gets a check in code that catches its general cause in any module, a test that fails without the check, and a line in `docs/known-faults.md`. Try such a check on finished modules first: one that blames good work costs a paid repair.

Preserve user decisions, agent messages, stage transitions, tool results, failures, and QA evidence as structured run events. Human questions are first-class workflow states, not exceptions hidden in chat history.

The earlier prototype is not in the working tree; recover it from git history if needed. Do not reintroduce dependencies on it.

Run foundation tests with:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```
