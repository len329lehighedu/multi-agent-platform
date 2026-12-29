---
name: module-architecture
description: The SINDy layout: a Bokeh app embedded in a Flask page with learning sections; train, test and predict in separate files.
owner: builder
---
# Module architecture

A module is one folder that runs alone with `python3 flask_app.py` and is downloaded as a .zip (layout in the attached reference).

- `<Module>.py` (the entry, role `entry`, named after the folder): `build_app()` returns `build_tabs(Engine(), {})` from the kit's `module_tabs`, which finds every `tabs/*_tab.py`; never list tabs here, so a new tab is only a new file. It ends with `curdoc().theme = THEME` and `curdoc().add_root(build_app())`. No module-level mutable state.
- `engine/`: all science and upload validation; never imports Bokeh, so it is testable alone.
- `tabs/<id>_tab.py`: one file per `ui_spec` tab exposing `<id>_tab_layout(engine, storage)`, which returns `(layout, actions)`: `actions` maps each button and the tab's refresh to its no-argument function (`{"train": train, "refresh": refresh}`); opening a tab calls its `refresh` (the layout function computes nothing: the page would stay blank), and tests press `actions["train"]()`. The platform adds the tab's title and order (`TAB = {...}`).
- `templates/index.html` (role `page`) only extends the design kit: `{% extends "base.html" %}`, `{% block title %}` and `{% block heading %}`. The kit's shell embeds the app, typesets equations and lists the sections.
- `templates/fragment/<name>.html` (role `page`), one per `ui_spec` section: `<div class="sv-page">` with the kit's classes; no `<style>` or `<script>`; under about 120 lines.
- `app_paths.py` (paths from `__file__`), `data/`, pinned `requirements.txt`, `tests/` (engine tests, UI contract tests, one smoke test that calls `build_app()` and looks for tab titles, never their number: a teammate may add one).
- Written by the platform, never in a new module's design (in an existing one `module_theme.py` may get new values and keeps every name): `flask_app.py`, `command.txt`, `templates/base.html`, `static/css/module.css`, `module_theme.py`, `module_tabs.py`.

**Results that tabs share.** One engine function makes a shared result, with every key, under one name in `storage`. A tab that needs it earlier calls that function; it never stores a shorter version there. What one tab uses alone stands under that tab's name.

Extending an existing module: follow its own conventions, even where they differ from the above (a tab function that returns only a layout keeps doing so). A new feature that calculates something gets its function in `engine/` (a new file where you can) with its own test in `tests/`; the tab only reads its controls, calls the engine and draws. If you change a function's signature or return value, update every caller in the same file set. Put new work in new files where you can: teammates may be changing the others.

In `design_spec`: every file with its role, the engine API (function, inputs, outputs), and each acceptance criterion in `criteria_map`. Tabs, controls and plots are in `ui_spec`; do not repeat them.
