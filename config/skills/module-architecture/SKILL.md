---
name: module-architecture
description: The SINDy layout: a Bokeh app embedded in a Flask page with learning sections; train, test and predict in separate files.
owner: builder
---
# Module architecture

A module is one folder that runs alone with `python3 flask_app.py` and is downloaded as a .zip (layout in the attached reference).

- `<Module>.py` (the entry, role `entry`, named after the folder): `build_app()` creates a fresh engine and storage per Bokeh session and returns `Tabs`; the file ends with `curdoc().theme = THEME` and `curdoc().add_root(build_app())`. No module-level mutable state.
- `engine/`: all science and upload validation; never imports Bokeh, so it is testable alone.
- `tabs/<id>_tab.py`: one file per `ui_spec` tab exposing `<id>_tab_layout(engine, storage)`, which returns `(layout, actions)`: `actions` maps each button and the tab's refresh to its no-argument function (`{"train": train, "refresh": refresh}`), so the entry refreshes a tab when it opens and tests press a button with `actions["train"]()`. Split a tab file over about 400 lines.
- `templates/index.html` (role `page`) only extends the design kit: `{% extends "base.html" %}`, then `{% set sections = [("storyline", "About"), ...] %}` in the `ui_spec` order, then `{% block title %}` and `{% block heading %}`. The kit's shell already embeds the app and typesets equations.
- `templates/fragment/<name>.html` (role `page`), one per `ui_spec` section: `<div class="sv-page">` with the kit's classes; no `<style>` or `<script>`; under about 120 lines.
- `app_paths.py` (paths from `__file__`), `data/`, pinned `requirements.txt`, `tests/` (engine tests, UI contract tests, one smoke test that calls `build_app()`).
- Written by the platform, never in a design: `flask_app.py`, `command.txt`, `templates/base.html`, `static/css/module.css`, `module_theme.py`.

Extending an existing module: follow its own conventions, even where they differ from the above (a tab function that returns only a layout keeps doing so). If you change a function's signature or return value, update every caller in the same file set: the entry builds the tabs, and tests call them.

In `design_spec`: every file with its role, the engine API (function, inputs, outputs), and each acceptance criterion in `criteria_map`. Tabs, controls and plots are in `ui_spec`; do not repeat them.
