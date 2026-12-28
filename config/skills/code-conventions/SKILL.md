---
name: code-conventions
description: Coding rules for generated modules: clarity, determinism, visible failures.
owner: builder
---
# Code conventions

- English comments and docstrings. Comment the why, especially mathematical choices.
- Type hints and short docstrings on every public engine function.
- Failures are visible: raise with a readable message; never return placeholder zeros or swallow exceptions. The UI catches and displays the message.
- Determinism: every random choice takes a seed from the config; record the seed with the run.
- Functions do one thing; split a file before it passes about 400 lines.
- Validate at the boundary (uploads, user input) in `engine/`, once, and reuse the validator across tabs.
- Match the interpreter and package versions stated in the context; exact pins in `requirements.txt`; no unused imports or dead code.

**Mistakes seen in real builds, do not repeat:**
- Name each test after its plan case and start its docstring with the criterion IDs it checks (`"""AC3: best degree in range."""`): the platform reads them to tell an unreachable criterion from a bug.
- Tests use `unittest` only: `pytest` is not installed, and importing it fails the whole suite.
- An empty file is rejected: give `__init__.py` a one-line docstring. No placeholder or hidden files (`data/.gitkeep`).
- Write each file once; no repeated blocks or padding.
- A change request changes at least one file; if no code change is needed, say so and return the file that records it.
- Statistical tests (best degree, recovery rate across seeds) need a margin: choose thresholds from measured behaviour on several seeds, never exactly at the edge.
- Reading a Bokeh `FileInput.value` before a file is chosen raises `UnsetValueError` (a `ValueError`): catch it and treat it as no upload.
- Tests find plot sources and widgets with `list(layout.select({"type": ColumnDataSource}))` (a class alone raises "no attribute 'items'"); walking `.children` misses renderers and panels.
- Work an expected value out once, from the criterion (a ratio: which over which); never `or True`.
- A tab reads only what another tab stores with its run (uploads too); every control reaches the engine.
