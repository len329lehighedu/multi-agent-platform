# Module Foundry development instructions

This repository is an API-first multi-agent product. Work from the repository root.

## Sources of truth

- Product behavior: `docs/product-vision.md`
- Architecture boundaries: `docs/architecture.md`
- HTTP contract: `docs/api-contract.md`
- Runtime agent definitions: `config/agents/`
- Runtime skill content: `config/skills/`
- Python implementation: `src/module_platform/`

Do not add generated learning modules to the product root. Each project's module is one folder named after the project under the configured data root: created by the agents, or uploaded (a folder or a .zip, copied in; the developer's original is never touched), and downloaded as a .zip that runs with `python3 flask_app.py`. Through the API only, a project may instead point at a developer's own folder outside the platform; there the platform never commits, stages or switches branches (it reads git status and diffs only). Platform records (run artifacts, logs, preview logs, rollback snapshots, the upload baseline) stay under the data root and never go into a module folder. Do not make the orchestration core depend directly on a specific model vendor or web framework.

Preserve user decisions, agent messages, stage transitions, tool results, failures, and QA evidence as structured run events. Human questions are first-class workflow states, not exceptions hidden in chat history.

The earlier prototype is not in the working tree; recover it from git history if needed. Do not reintroduce dependencies on it.

Run foundation tests with:

```bash
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -v
```
