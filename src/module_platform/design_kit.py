"""The STEM VISUALIZATION design kit, distilled from the SINDy module.

Four boilerplate files give every generated module the same page and plot style without the
agents spending tokens on it (and without the mistakes seen in real builds, such as the Bokeh
app embedded in <head> or equations left as raw $...$):

- templates/base.html    page shell: header, section navigation, section area, app area, MathJax
- static/css/module.css  page styles and the components section HTML uses (sv-* classes)
- module_theme.py        Bokeh theme and layout constants (sizes, colours) used by the tabs
- module_tabs.py         finds the tabs (`tabs/*_tab.py`) and puts them in the app, so a new tab is a new file

The platform writes a kit file only when the module refers to it (index.html extends base.html,
a tab imports module_theme) and never replaces one somebody edited, so an uploaded module with its
own design is left alone (`newer_theme` is the one replacement).
"""

from __future__ import annotations

import hashlib
from pathlib import Path

BASE_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{% block title %}Module{% endblock %} | STEM VISUALIZATION</title>
  <link rel="stylesheet" href="{{ url_for('static', filename='css/module.css') }}">
  <script>window.MathJax = { tex: { inlineMath: [['\\(', '\\)'], ['$', '$']] } };</script>
  <script id="MathJax-script" async src="https://cdn.jsdelivr.net/npm/mathjax@3/es5/tex-mml-chtml.js"></script>
  {% block head %}{% endblock %}
</head>
<body>
  <!-- Written by Module Foundry (design kit). The module's index.html extends this file. -->
  <header class="sv-header"><h1>{% block heading %}Module{% endblock %}</h1></header>
  <nav class="sv-navbar" aria-label="Module sections">
    {% for name, label in (sections if sections is defined else auto_sections) %}
    <a href="#" class="sv-nav-link" data-page="{{ name }}">{{ label }}</a>
    {% endfor %}
  </nav>
  <main>
    <div class="sv-sections"><div id="page-content" aria-live="polite"></div></div>
    <section class="sv-app" id="module-app" aria-label="Interactive module">
      {{ script | safe }}
    </section>
  </main>
  <script>
    async function loadPage(page, link) {
      document.querySelectorAll('.sv-nav-link').forEach((a) => a.classList.toggle('active', a === link));
      const target = document.getElementById('page-content');
      try {
        const response = await fetch('/fragment/' + page);
        target.innerHTML = response.ok ? await response.text() : '<p>This section could not be loaded.</p>';
      } catch (error) {
        target.innerHTML = '<p>This section could not be loaded.</p>';
      }
      // Sections arrive after the page loaded: typeset their equations now.
      if (window.MathJax && MathJax.typesetPromise) MathJax.typesetPromise([target]);
      document.dispatchEvent(new CustomEvent('sv:section', { detail: page }));
    }
    document.querySelectorAll('.sv-nav-link').forEach((a) => a.addEventListener('click', (event) => {
      event.preventDefault();
      loadPage(a.dataset.page, a);
    }));
    document.addEventListener('click', (event) => {
      const jump = event.target.closest('[data-jump="app"]');
      if (jump) { event.preventDefault(); document.getElementById('module-app').scrollIntoView({ behavior: 'smooth' }); }
    });
    const first = document.querySelector('.sv-nav-link');
    if (first) loadPage(first.dataset.page, first);
  </script>
  {% block scripts %}{% endblock %}
</body>
</html>
"""

MODULE_CSS = """/* STEM VISUALIZATION module styles (Module Foundry design kit, after the SINDy module). */
:root {
  --sv-primary: #2c3e50;   /* headings, emphasis */
  --sv-accent: #183346;    /* step numbers, icons, eyebrows */
  --sv-text: #4f5f6f;      /* body text */
  --sv-muted: #8a94a0;     /* captions */
  --sv-line: #e2e6ea;      /* card borders */
  --sv-band: #b2e3f4;      /* section band: the STEM VISUALIZATION website colour */
  --sv-nav: #f4f4f4;
  --sv-radius: 12px;
}
*, *::before, *::after { box-sizing: border-box; }
html, body { width: 100%; overflow-x: hidden; }
body { margin: 0; background: #fff; color: var(--sv-text); font-family: "Inter", system-ui, -apple-system, "Segoe UI", sans-serif; font-size: 16px; line-height: 1.6; scroll-behavior: smooth; }

/* Shell */
.sv-header { display: flex; align-items: center; justify-content: center; min-height: 80px; padding: 12px 20px; background: #fff; }
.sv-header h1 { margin: 0; color: var(--sv-primary); font-size: 28px; letter-spacing: -0.5px; text-align: center; }
.sv-navbar { display: flex; flex-wrap: wrap; justify-content: center; background: var(--sv-nav); }
.sv-nav-link { padding: 14px 24px; color: rgba(0, 0, 0, .7); font-size: 16px; font-weight: 450; text-decoration: none; transition: background .2s, color .2s; }
.sv-nav-link:hover { color: #000; background: #e5e4e4; }
.sv-nav-link.active { color: #000; background: #e9e9e9; }
.sv-nav-link:focus-visible { outline: 2px solid var(--sv-accent); outline-offset: -2px; }
.sv-sections { background: var(--sv-band); padding: 40px 20px; }
#page-content { min-height: 120px; }
.sv-app { padding: 40px 24px; overflow-x: auto; min-height: 600px; }
/* The app uses the whole page width, whatever the screen. */
.sv-app > *:not(script) { width: 100%; box-sizing: border-box; }

/* Section content: a centred column, wider rows for grids */
.sv-page { max-width: 1080px; margin: 0 auto; }
.sv-page h2 { color: var(--sv-primary); font-size: 28px; line-height: 1.25; letter-spacing: -0.5px; margin: 0 0 18px; }
.sv-page h3 { color: var(--sv-primary); font-size: 20px; margin: 32px 0 10px; }
.sv-page p { margin: 0 0 14px; max-width: 70ch; }
.sv-page b, .sv-page strong { color: var(--sv-primary); }
.sv-eyebrow { margin: 0 0 8px; color: var(--sv-accent); font-size: 13px; font-weight: 600; letter-spacing: .06em; text-transform: uppercase; }
.sv-lead { font-size: 18px; }
.sv-separator { border: 0; border-top: 1px solid rgba(24, 51, 70, .2); margin: 36px 0; }

/* Hero: the question on the left, the method as numbered steps on the right */
.sv-hero { display: flex; gap: 48px; align-items: flex-end; margin-bottom: 40px; }
.sv-hero > :first-child { flex: 1.15; }
.sv-hero > :last-child { flex: .85; }
.sv-steps { display: grid; grid-template-columns: 1fr 1fr; gap: 14px; margin: 0; padding: 0; list-style: none; counter-reset: sv-step; }
.sv-steps li { position: relative; padding: 18px 14px 14px 40px; background: #fff; border: 1px solid var(--sv-line); border-radius: 10px; counter-increment: sv-step; }
.sv-steps li::before { content: counter(sv-step); position: absolute; top: 16px; left: 12px; width: 20px; height: 20px; border-radius: 50%; background: var(--sv-accent); color: #fff; font-size: 11px; font-weight: 700; display: grid; place-items: center; }
.sv-steps b { display: block; color: var(--sv-primary); font-size: 14px; }
.sv-steps span { color: var(--sv-muted); font-size: 13px; }

/* Cards: why it matters, what each control does */
.sv-cards { display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 20px; margin: 20px 0 32px; }
.sv-card { padding: 20px; background: #fff; border: 1px solid var(--sv-line); border-radius: var(--sv-radius); }
.sv-card h3, .sv-card h4 { margin: 0 0 6px; color: var(--sv-primary); font-size: 16px; }
.sv-card p { margin: 0; font-size: 14px; }

/* Equations, figures, notes, tables */
.sv-equation { margin: 18px 0; padding: 16px 20px; background: #fff; border-left: 4px solid var(--sv-accent); border-radius: 8px; overflow-x: auto; }
.sv-figure { margin: 20px 0; }
.sv-figure img { display: block; max-width: 100%; border: 1px solid var(--sv-line); border-radius: 10px; }
.sv-figure figcaption { margin-top: 6px; color: var(--sv-muted); font-size: 13px; }
.sv-callout { margin: 18px 0; padding: 14px 18px; background: #fff; border-radius: 10px; border: 1px solid var(--sv-line); }
.sv-callout.warn { border-color: #e7c27a; background: #fffaf0; }
.sv-table { width: 100%; border-collapse: collapse; background: #fff; border-radius: 10px; overflow: hidden; margin: 16px 0; font-size: 14px; }
.sv-table th, .sv-table td { padding: 10px 14px; border-bottom: 1px solid var(--sv-line); text-align: left; }
.sv-table th { color: var(--sv-primary); background: #f7f9fa; }

/* Check your understanding: native disclosure, no script needed */
.sv-qa { display: grid; gap: 12px; margin: 16px 0; }
.sv-qa details { background: #fff; border: 1px solid var(--sv-line); border-radius: 10px; padding: 14px 18px; }
.sv-qa summary { cursor: pointer; color: var(--sv-primary); font-weight: 600; }
.sv-qa details[open] summary { margin-bottom: 8px; }

/* Jump to the app */
.sv-jump { display: inline-flex; align-items: center; gap: 8px; padding: 10px 22px; border: 1.5px solid #000; border-radius: 25px; background: #fff; color: #000; font-size: 14px; text-decoration: none; }
.sv-jump:hover { background: var(--sv-primary); color: #fff; border-color: var(--sv-primary); }
.sv-page p.sv-center, .sv-center { max-width: none; text-align: center; }

@media (max-width: 760px) {
  .sv-hero { flex-direction: column; align-items: stretch; gap: 24px; }
  .sv-steps { grid-template-columns: 1fr; }
  .sv-nav-link { padding: 12px 14px; }
  .sv-sections, .sv-app { padding: 24px 16px; }
}
"""

MODULE_THEME = '''"""Plot style and layout sizes shared by every tab (Module Foundry design kit, after the SINDy module).

Use these instead of choosing sizes and colours per plot, so every tab of every module reads the same way:

    from module_theme import THEME, CONTROL_WIDTH, MAIN_HEIGHT, DIAGNOSTIC_HEIGHT, COLORS, PALETTE, section_label, status_div
    curdoc().theme = THEME          # once, in the entry file, before add_root
"""

from bokeh.models import Div
from bokeh.palettes import Category10
from bokeh.themes import Theme

CONTROL_WIDTH = 320       # left column of controls in every tab
MAIN_HEIGHT = 500         # the tab's main plot (sizing_mode="stretch_width")
DIAGNOSTIC_HEIGHT = 280   # up to three diagnostic plots in one row below the main plot
PALETTE = list(Category10[10])

# One meaning, one colour, in every tab.
class _Colors(dict):
    """A name of the module's own, such as COLORS["supply"], gets a colour of the palette and keeps it in every tab."""

    def __missing__(self, name):
        free = [colour for colour in PALETTE if colour not in self.values()]
        self[name] = free[0] if free else PALETTE[len(self) % len(PALETTE)]
        return self[name]


COLORS = _Colors({
    "train": "#1f77b4",       # training data / fitted on
    "validation": "#ff7f0e",  # held-out data
    "truth": "#2c3e50",       # exact or reference solution
    "prediction": "#d62728",  # model output
    "accent": "#2ca02c",
    "muted": "#8a94a0",
})
FOCUS_WIDTH, CONTEXT_WIDTH = 2.8, 1.3   # line widths: the selected series and the others

THEME = Theme(json={
    "attrs": {
        "Plot": {"background_fill_color": "#ffffff", "border_fill_color": "#ffffff", "outline_line_color": "#e2e6ea",
                 "min_border_left": 50},
        "Title": {"text_font_size": "14px", "text_color": "#2c3e50", "text_font_style": "bold"},
        "Axis": {"axis_label_text_font_size": "13px", "axis_label_text_color": "#4f5f6f", "axis_label_text_font_style": "normal",
                 "major_label_text_font_size": "12px", "major_label_text_color": "#4f5f6f", "axis_line_color": "#b8c2cc",
                 "major_tick_line_color": "#b8c2cc", "minor_tick_line_color": None},
        "Grid": {"grid_line_color": "#eef1f4"},
        "Legend": {"label_text_font_size": "12px", "background_fill_alpha": 0.85, "border_line_color": "#e2e6ea",
                   "location": "top_right", "click_policy": "hide"},
        # Tabs is the app's root: without this every stretch_width plot inside it is squeezed to a sliver.
        # A long row of tab titles wraps: ten tabs in one line once made the whole page wider than the screen.
        # Its tabs share one grid column: one tab that cannot shrink (three 320 px readouts in a row) made every tab run past
        # the right edge of a narrower window.
        "Row": {"stylesheets": [":host { min-width: 0; } .bk-Div, .bk-Figure, .bk-DataTable { flex-shrink: 1; min-width: 0; }"]},
        "Tabs": {"sizing_mode": "stretch_width",
                 "stylesheets": [":host { min-width: 0; } :host(.bk-above), :host(.bk-below) { grid-template-columns: minmax(0, 1fr); } .bk-header { flex-wrap: wrap; overflow: visible; max-width: 100%; }"]},
    }
})


def section_label(text: str) -> Div:
    """A small uppercase heading between rows of a tab, e.g. section_label("Residual analysis")."""
    return Div(text=f"<b>{text.upper()}</b>", styles={"color": "#2c3e50", "font-size": "13px", "letter-spacing": "0.06em",
                                                    "margin": "18px 0 4px"})


def status_div(text: str = "") -> Div:
    """A status line under the controls; set .text with ok(...) or error(...)."""
    return Div(text=text, styles={"font-size": "13px", "color": "#4f5f6f", "padding": "4px 0"})


def _status(color: str, mark: str, target, message) -> str:
    text = f"<span style='color:{color}'>{mark}{target if message is None else message}</span>"
    if message is not None:  # ok(status, "Fitted") also sets the status line it is given
        target.text = text
    return text


def ok(target, message: str | None = None) -> str:
    """Green status text: `status.text = ok("Fitted")`, or `ok(status, "Fitted")`."""
    return _status("#247008", "", target, message)


def error(target, message: str | None = None) -> str:
    """Red status text with a warning sign: `status.text = error("n must be positive")`, or `error(status, "...")`."""
    return _status("#c0392b", "&#9888; ", target, message)
'''

MODULE_TABS = '''"""Puts every tab of tabs/ into the app (Module Foundry design kit).

A tab is one file, `tabs/<id>_tab.py`, with

    TAB = {"title": "Cross-validation", "order": 50}

    def <id>_tab_layout(engine, storage):
        ...
        return layout, {"fit": fit, "refresh": refresh}

Adding a tab is adding a file: the entry never changes, so two people can add tabs at the same time.
"""

import importlib
from pathlib import Path

from bokeh.models import TabPanel, Tabs

FOLDER = Path(__file__).resolve().parent / "tabs"


def find_tabs() -> list[tuple[str, str]]:
    """(id, title) of every tab in reading order: by `order`, then by name."""
    found = []
    for path in sorted(FOLDER.glob("*_tab.py")):
        name = path.stem.removesuffix("_tab")
        info = getattr(importlib.import_module(f"tabs.{path.stem}"), "TAB", {})
        found.append((info.get("order", 1000), name, info.get("title") or name.replace("_", " ").capitalize()))
    return [(name, title) for _order, name, title in sorted(found)]


def build_tabs(engine, storage) -> Tabs:
    """The app: one panel per tab file. Opening a tab calls its `refresh` action, when it has one."""
    panels, refreshers = [], []
    for name, title in find_tabs():
        built = getattr(importlib.import_module(f"tabs.{name}_tab"), f"{name}_tab_layout")(engine, storage)
        layout, actions = built if isinstance(built, tuple) else (built, {})
        panels.append(TabPanel(child=layout, title=title))
        refreshers.append((actions or {}).get("refresh"))
    tabs = Tabs(tabs=panels, sizing_mode="stretch_width")

    def opened(attr, old, new):
        if refreshers[new]:
            refreshers[new]()

    tabs.on_change("active", opened)
    return tabs
'''

KIT_FILES = {"templates/base.html": BASE_HTML, "static/css/module.css": MODULE_CSS, "module_theme.py": MODULE_THEME, "module_tabs.py": MODULE_TABS}


# Every module_theme.py this kit wrote before the present one (sha256 of the text with LF ends). When MODULE_THEME changes, add
# the hash it had: tests/test_design_kit_versions.py says so and prints it.
EARLIER_THEMES = {
    "4200bb6844c25792", "8473830cc270cb38", "1adef48cfd2189a4", "9b78a4c85ee57bb8",
    "5b40862857c945b1",
}


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:16]


def newer_theme(module: Path) -> str | None:
    """The present module_theme.py for a module that still has an earlier one nobody edited, else None.

    The Builder may not write this file, so a layout fault that lives in it could never be repaired: two paid fixes of a live
    module's tab changed nothing, because its theme was from before the one that lets tabs shrink (2026-12-28)."""
    path = Path(module) / "module_theme.py"
    if path.is_file() and fingerprint(path.read_text(encoding="utf-8", errors="replace")) in EARLIER_THEMES:
        return MODULE_THEME
    return None


def wanted(module: Path) -> list[str]:
    """Kit files the module refers to but does not have yet."""
    module = Path(module)
    index = module / "templates" / "index.html"
    uses_base = index.is_file() and "base.html" in index.read_text(encoding="utf-8", errors="replace")
    base = module / "templates" / "base.html"
    ours = uses_base and (not base.exists() or "Module Foundry (design kit)" in base.read_text(encoding="utf-8", errors="replace"))
    uses = lambda kit: any(kit in path.read_text(encoding="utf-8", errors="replace")
                           for path in module.rglob("*.py") if path.name != f"{kit}.py" and "__pycache__" not in path.parts)
    paths = []
    if uses_base:
        paths.append("templates/base.html")
    if ours:
        paths.append("static/css/module.css")
    paths += [f"{kit}.py" for kit in ("module_theme", "module_tabs") if uses(kit)]
    return [p for p in paths if not (module / p).exists()]


def scaffold(module: Path) -> list[str]:
    written = []
    for path in wanted(module):
        target = Path(module) / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(KIT_FILES[path], encoding="utf-8", newline="\n")  # LF on Windows too: teammates share these files
        written.append(path)
    return written
