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
.sv-app { padding: 16px 24px 24px; overflow-x: auto; min-height: 100vh; }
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

Use these instead of choosing sizes and colours per plot, so data, model and controls read the same way in every tab:

    from module_theme import THEME, tab_layout, control_panel, draw_points, draw_model, status_div, ok, error
    curdoc().theme = THEME          # once, in the entry file, before add_root

    p = figure(title="Data and model", x_axis_label="time (s)", y_axis_label="height (m)")
    draw_points(p, train_source, "t", "y", "train")           # every sample a dot: training blue, validation orange, test purple
    draw_points(p, validation_source, "t", "y", "validation")
    draw_model(p, model_source, "t", "y", "Model")            # a thick line in a colour no data has
    panel = control_panel(("1 Data", [system, noise, share]), ("2 Model", [degree]), ("3 Run", [train_button, status]))
    layout = tab_layout(panel, p, [residuals, parity], runs_table, intro="Blue points teach the model, orange points check it.")

Everything here is a starting point: draw anything else the topic asks for with Bokeh itself.
"""

import re

from bokeh.core.properties import value
from bokeh.layouts import column, row
from bokeh.models import (AbstractSlider, Button, CategoricalAxis, CheckboxButtonGroup, Column, ColumnDataSource, DataRange1d, DataTable, DatetimeAxis, Div, HoverTool,
                          LayoutDOM, Legend, LegendItem, Plot, RadioButtonGroup, Range1d, Row, Scatter, Slope, TableColumn, Toggle)
from bokeh.themes import Theme

CONTROL_WIDTH = 300       # the control panel at the left of every tab
MAIN_HEIGHT = 420         # the least height of the tab's main plot; it grows with the screen and with the control panel beside it
DIAGNOSTIC_HEIGHT = 260   # plots in a row below
# Categories and variables. The blue, orange and purple of training, validation and test data are not among the first: a class would read as a split.
PALETTE = ["#0e7490", "#c98a00", "#5b8c00", "#3b5bdb", "#8c564b", "#e377c2", "#4b5563", "#00a37a", "#c2185b", "#a16207"]
MODEL_COLORS = ["#c2185b", "#00a37a", "#111111", "#4a148c"]  # model lines, one per variable; told from the data by colour-blind readers too

# One meaning, one colour, in every tab.
class _Colors(dict):
    """A name of the module's own, such as COLORS["supply"], gets a colour of the palette and keeps it in every tab."""

    def __missing__(self, name):
        free = [colour for colour in PALETTE if colour not in self.values()]
        self[name] = free[0] if free else PALETTE[len(self) % len(PALETTE)]
        return self[name]


COLORS = _Colors({
    "train": "#1f77b4",       # training data / fitted on
    "validation": "#ff7f0e",  # held back to choose settings
    "test": "#7b2d8b",        # never seen by the model, for the final score
    "data": "#1f77b4",        # measurements without a split
    "truth": "#2c3e50",       # exact or reference solution, dashed
    "prediction": "#c2185b",  # model output
    "accent": "#00a37a",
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
                   "location": "top_right", "click_policy": "hide", "glyph_width": 26, "glyph_height": 26},
        # Tabs is the app's root: without this every stretch_width plot inside it is squeezed to a sliver.
        # A long row of tab titles wraps: ten tabs in one line once made the whole page wider than the screen.
        # Its tabs share one grid column: one tab that cannot shrink (three 320 px readouts in a row) made every tab run past
        # the right edge of a narrower window.
        "Row": {"stylesheets": [":host { min-width: 0; } .bk-Div, .bk-Figure, .bk-DataTable { flex-shrink: 1; min-width: 0; }"]},
        # Bokeh numbers the rows of a table itself, from 0, beside whatever the module numbers.
        "DataTable": {"index_position": None},
        "Tabs": {"sizing_mode": "stretch_width",
                 "stylesheets": [":host { min-width: 0; } :host(.bk-above), :host(.bk-below) { grid-template-columns: minmax(0, 1fr); } .bk-header { flex-wrap: wrap; overflow: visible; max-width: 100%; } "
                                 # A hidden tab keeps its size, so a short tab had the empty space of the longest one below it.
                                 ":host > [style*='visibility: hidden'] { height: 0; min-height: 0; overflow: hidden; } .bk-tab { font-size: 14px; padding: 7px 14px; }"]},
    }
})


# -- data and models -----------------------------------------------------------

DATA = {"train": ("Training data", "circle"), "validation": ("Validation data", "circle"), "test": ("Test data", "diamond"), "data": ("Data", "circle")}
ROLES = {"training": "train", "fit": "train", "val": "validation", "valid": "validation", "held out": "validation", "heldout": "validation", "hold out": "validation",
         "holdout": "validation", "held back": "validation", "dev": "validation", "testing": "test", "unseen": "test", "measured": "data", "observed": "data"}
# Up to so many dots on a plot: their size, their opacity, a white rim. Few dots are large; thousands stay readable as a cloud.
DOTS = ((100, 11, 0.9, True), (500, 9, 0.8, True), (2_000, 7, 0.65, False), (8_000, 6, 0.45, False), (20_000, 5, 0.3, False), (float("inf"), 3, 0.15, False))


def _role(name) -> tuple[str, str | None]:
    """(a key of DATA, the label when the name is not one of its kinds)"""
    key = " ".join(str(name or "data").lower().replace("_", " ").replace("-", " ").split())
    for end in (" data", " set", " points"):
        key = key.removesuffix(end)
    key = ROLES.get(key, key)
    return (key, None) if key in DATA else ("data", str(name))


def _source(source, *columns) -> ColumnDataSource:
    if not isinstance(source, ColumnDataSource):
        if not hasattr(source, "keys"):
            raise TypeError("source must be a ColumnDataSource, a dict of columns or a DataFrame; x and y are the names of its columns")
        source = ColumnDataSource(source.reset_index() if hasattr(source, "reset_index") and not set(columns) <= set(source.columns) else dict(source))
    missing = [name for name in columns if source.data and name not in source.data]
    if missing:
        raise ValueError(f"no column {missing[0]!r} in the source; it has {', '.join(source.data)}")
    return source


def _count(renderer) -> int:
    """The samples this renderer draws: rows with both values, and only those its view lets through."""
    data, glyph, rule = renderer.data_source.data, renderer.glyph, renderer.view.filter
    columns = [list(data[name]) for name in (glyph.x, glyph.y) if isinstance(name, str) and name in data]
    if not columns:  # the grey sign of a split whose colours mean classes
        return max((len(values) for values in data.values()), default=0)
    rows = set(range(min(map(len, columns))))
    if getattr(rule, "indices", None) is not None:
        rows &= set(rule.indices)
    elif getattr(rule, "booleans", None) is not None:
        rows &= {i for i, on in enumerate(rule.booleans) if on}
    elif getattr(rule, "column_name", None):
        rows &= {i for i, group in enumerate(data.get(rule.column_name, [])) if group == rule.group}
    return sum(all(values[i] is not None and values[i] == values[i] for values in columns) for i in rows)


def _refit(plot) -> None:
    """Size the dots by how many there are, put a line over a cloud of dots and few dots over a line, and bring the legend up to date."""
    dots = [r for r in plot.renderers if r.name in DATA]
    total = sum(_count(r) for r in dots if r.visible)
    size, alpha, rim = next(look[1:] for look in DOTS if total <= look[0])
    for r in dots:
        if "own size" not in r.tags:
            r.glyph.size = size + (5 if r.glyph.marker == "diamond" else 0)
        if "own look" not in r.tags:
            r.glyph.update(fill_alpha=alpha, line_color="white" if rim else None)
    lines = [r for r in plot.renderers if r.name == "model"]
    for r in lines:
        r.level = "glyph" if total <= 100 else "guide"
    behind = [r for r in lines if dots and total <= 100 and plot.renderers.index(r) > plot.renderers.index(dots[0])]
    if behind:
        rest = [r for r in plot.renderers if r not in behind]
        plot.renderers = rest[:rest.index(dots[0])] + behind + rest[rest.index(dots[0]):]
    for legend in plot.legend:
        for item in list(legend.items):
            kind, _, text = str(item.name or "").partition(":")
            if kind not in ("data", "model", "class"):
                continue
            there = [r for r in item.renderers if r in plot.renderers]
            if not there:  # the plot was cleared and drawn again
                legend.items.remove(item)
                continue
            if len(there) != len(item.renderers):
                item.renderers = there
            if kind != "class":  # nothing is drawn yet: the entry comes with the data
                counts = {id(r.data_source): _count(r) for r in there}
                item.visible = any(counts.values())
                if kind == "data":
                    item.label = {"value": f"{text} ({sum(counts.values())})"}
            else:  # shown with the look of its first dot, in whichever source has one
                field, _, factor = text.partition(":")
                named = [(r, [str(v) for v in r.data_source.data.get(field, [])]) for r in dots if getattr(r.glyph.fill_color, "field", None) == field]
                owner, rows = next(((r, rows) for r, rows in named if factor in rows), (there[0], []))
                item.renderers, item.visible, item.index = [owner], factor in rows, rows.index(factor) if factor in rows else None
    _wrap(plot)


def _wrap(plot, room: int | None = None) -> None:
    """As many legend entries in a row as fit: a long legend ran out of the plot and lost its last entries."""
    for legend in plot.legend:
        if legend.orientation == "horizontal" and legend in plot.above:
            texts = [str(getattr(item.label, "value", "") or "") for item in legend.items if item.visible]
            widths = [44 + 6.8 * len(text) for text in texts]
            try:
                space = room or plot.inner_width or 640
            except ValueError:  # not on a screen yet
                space = 640
            columns = max((n for n in range(1, len(widths) + 1) if sum(max(widths[c::n]) for c in range(n)) <= space), default=1)
            legend.update(ncols=columns, spacing=16 if columns >= len(widths) else 6)


def _above(plot) -> None:
    """The legend goes above the plot, also when the tab gave it a corner: the points under it change with every setting."""
    for legend in [part for part in plot.center if isinstance(part, Legend)]:
        plot.center.remove(legend)
        legend.update(orientation="horizontal", location="left", border_line_color=None, padding=0, margin=4)
        plot.add_layout(legend, "above")
    for legend in [part for part in plot.above if isinstance(part, Legend)]:  # put there by the tab itself, upright: it took a third of the plot
        if "orientation" not in legend.properties_with_values(include_defaults=False):
            legend.update(orientation="horizontal", border_line_color=None, padding=0, margin=4)
    if "legend wraps" not in plot.tags:
        plot.tags = [*plot.tags, "legend wraps"]
        plot.on_change("inner_width", lambda attr, old, new: _wrap(plot, new))
    _wrap(plot)


def _in_legend(plot, name: str, label: str, renderer) -> LegendItem:
    """One entry for each kind of dot, class or line. Classes have a legend of their own: hiding one would hide every dot."""
    own = name.startswith("class:")
    _above(plot)
    legend = next((one for one in plot.legend if (one.name == "classes") == own), None)
    if legend is None:
        legend = Legend(name="classes" if own else None, orientation="horizontal", location="left", border_line_color=None, padding=0, margin=4,
                        click_policy="none" if own else "hide")
        plot.add_layout(legend, "above")
    item = next((i for i in legend.items if i.name == name), None)
    if item is None:
        item = LegendItem(label=label, renderers=[renderer], name=name)
        legend.items.append(item)
    elif renderer not in item.renderers and not own:
        item.renderers.append(renderer)
    return item


def _hover(plot, renderer, label: str, x: str, y: str) -> None:
    """Say what the nearest dot is, in one box. A tool added to a plot that is on the screen makes its toolbar and legend vanish
    (Bokeh 3.8), so a series drawn again joins the tool it had."""
    tips, formats = [("", label)], {}
    for axes, name in ((plot.below, x), (plot.left, y)):
        said = next((a.axis_label for a in axes if getattr(a, "axis_label", None)), None) or name
        if name == y and len(y) > 1 and y.lower() not in str(said).lower():
            said = f"{said} {y}"  # which of several variables on one axis
        dates, words = (any(isinstance(axis, kind) for axis in axes) for kind in (DatetimeAxis, CategoricalAxis))
        tips.append((said, "@{%s}" % name + ("" if words else "{%F %T}" if dates else "{%.4g}")))
        formats.update({} if words else {"@{%s}" % name: "datetime" if dates else "printf"})
    known = next((tool for tool in plot.tools if isinstance(tool, HoverTool) and tool.tooltips == tips), None)
    if known is not None:
        known.renderers = [r for r in known.renderers if r in plot.renderers] + [renderer]
    elif plot.document is None:
        plot.add_tools(HoverTool(renderers=[renderer], visible=False, limit=1, tooltips=tips, formatters=formats,
                                 attachment={"train": "left", "validation": "right", "test": "right", "model": "above"}.get(renderer.name, "horizontal")))


def draw_points(plot, source, x: str, y: str, role: str = "data", label: str | None = None, **look):
    """Every sample as a dot, never joined, in the colour of what it is for: "train", "validation", "test", or "data" when there is no split.

    Size and opacity follow the number of dots and change with the source; the legend counts them; hovering a dot says what it is.
    Call it once, when the tab is built (an empty source is fine); afterwards set `source.data`.
    To colour by class: `color=factor_cmap("label", PALETTE, factors)`; the legend names the classes, and triangles tell the data kept back."""
    (role, said), classes = _role(role), getattr(look.get("color"), "transform", None)
    name, marker = DATA[role]
    name = label or look.get("legend_label") or said or name
    source = _source(source, x, y)
    if classes is not None and role in ("validation", "test"):
        marker = "triangle"
    look = {key: value for key, value in look.items() if not key.startswith("legend_")}
    renderer = plot.scatter(x, y, source=source, **{"color": COLORS[role], "marker": marker, **look})
    renderer.name = role
    renderer.tags = [tag for tag, keys in (("own size", {"size"}), ("own look", {"alpha", "fill_alpha", "line_color"})) if keys & set(look)]
    shown = renderer
    for factor in getattr(classes, "factors", None) or []:
        _in_legend(plot, f"class:{look['color'].field}:{factor}", str(factor), renderer)
    if classes is not None:  # colour means the class, so the entry of the split shows its shape in grey
        shown = plot.scatter(value(float("nan")), value(float("nan")), source=source, color="#4b5563", marker=marker, size=9)
        shown.on_change("visible", lambda attr, old, new: renderer.update(visible=new))
    _in_legend(plot, f"data:{name}", name, shown)
    _hover(plot, renderer, name, x, y)
    source.on_change("data", lambda attr, old, new: _refit(plot))
    _refit(plot)
    return renderer


def draw_model(plot, source, x: str, y: str, label: str = "Model", variable: int = 0, **look):
    """What was computed (fitted, simulated or exact), as a thick line in a colour no data has. `variable`: 0, 1, 2... when a plot shows
    several. Call it once, when the tab is built; afterwards set `source.data`."""
    label = look.pop("legend_label", None) or label
    look = {{"color": "line_color", "width": "line_width"}.get(key, key): value for key, value in look.items()}
    renderer = plot.line(x, y, source=_source(source, x, y), **{"line_color": MODEL_COLORS[variable % len(MODEL_COLORS)], "line_width": 3.2, **look})
    renderer.name = "model"
    item = _in_legend(plot, f"model:{label}", label, renderer)
    renderer.data_source.on_change("data", lambda attr, old, new: _refit(plot) if bool(_count(renderer)) != item.visible else None)
    _hover(plot, renderer, label, x, y)
    _refit(plot)
    return renderer


def _flat(items) -> list:
    return [part for item in items for part in (_flat(item) if isinstance(item, (list, tuple)) else [item]) if part is not None]


def _beside(main) -> list:
    """`[p, [q, r]]` is p with q and r stacked beside it, unless they are plots over time, which each take the whole width."""
    every = _flat(main)
    if len(main) < 2 or any(isinstance(part, str) or _series(part) for part in every):
        return every
    return [column(*_flat(part), sizing_mode="stretch_both") if isinstance(part, (list, tuple)) and len(_flat(part)) > 1 else part
            for part in ([part[0] if isinstance(part, (list, tuple)) and len(part) == 1 else part for part in main])]


def layer_switches(**layers) -> CheckboxButtonGroup:
    """Buttons that show and hide parts of a plot: `layer_switches(x1=[...], x2=[...], Data=[...], Model=[...])`, each the
    renderers that draw_points and draw_model returned. One that is in several lists shows only while all of them are on."""
    names = list(layers)
    switches = CheckboxButtonGroup(labels=[name.replace("_", " ") for name in names], active=list(range(len(names))), align="center")

    def show(attr, old, new):
        groups = [_flat([layers[name]]) for name in names]
        for renderer in {id(r): r for group in groups for r in group}.values():
            renderer.visible = all(i in switches.active for i, group in enumerate(groups) if renderer in group)

    switches.on_change("active", show)
    return switches


def facts(values: dict) -> dict:
    """The data of a facts_table: counts as counts, other numbers with four digits."""
    def text(v):
        whole = isinstance(v, int) or hasattr(v, "dtype") and v.dtype.kind in "iu"
        return str(v) if isinstance(v, (str, bool)) or v is None else f"{int(v):,}" if whole else f"{float(v):.4g}"
    return {"name": list(values), "value": [text(v) for v in values.values()]}


def facts_table(values: dict, name: str = "", value: str = "Value") -> DataTable:
    """Named results in two columns: `scores = facts_table({"training errors": 9, "accuracy": 0.918})`, later `scores.source.data = facts({...})`."""
    source = ColumnDataSource(facts(values))

    def named(attr, old, new):  # columns of other names, such as "measure" and "result", showed rows without a name
        if not {"name", "value"} <= set(new) and len(new) >= 2:
            names, results = list(new.values())[:2]
            source.data = facts(dict(zip(map(str, names), results)))
        elif table.height == tall(old):  # it grows with its rows, up to ten; a height that was set stays
            table.height = tall(new)

    tall = lambda data: 30 + 26 * min(max(len(data.get("name", [])), 1), max(len(values), 10))
    table = DataTable(source=source, index_position=None, height=tall(source.data), sizing_mode="stretch_width",
                      columns=[TableColumn(field="name", title=name), TableColumn(field="value", title=value)])
    source.on_change("data", named)
    return table


# -- the tab as one control panel beside its plots --------------------------------

def control_panel(*groups) -> LayoutDOM:
    """All controls of a tab in one framed panel, grouped in the order they are used: `("1 Data", [select, slider])`, then
    `("2 Model", [...])`, `("3 Run", [button, status])`."""
    inner, parts = CONTROL_WIDTH - 36, []

    def add(part):
        if isinstance(part, str):  # a heading
            parts.append(Div(text=part.upper(), width=inner, styles={
                "font-size": "12px", "font-weight": "700", "letter-spacing": "0.06em", "color": "#2c3e50", "border-bottom": "1px solid #d9e0e7",
                "padding": "0 0 4px", "margin-top": "0" if not parts else "8px"}))
        elif isinstance(part, dict):
            add(list(part.items()))
        elif isinstance(part, (list, tuple)):
            for child in part:
                add(child)
        elif part is not None:
            part.width = inner + (10 if isinstance(part, Row) else 0)  # the margins of the buttons in it
            if isinstance(part, DataTable) and part.height == 400:
                part.height = 160
            if isinstance(part, AbstractSlider):  # Bokeh keeps the title on one line, and a long one ran out of the panel
                part.stylesheets = [*part.stylesheets, ".bk-slider-title { white-space: normal; }"]
            if isinstance(part, (RadioButtonGroup, CheckboxButtonGroup)):
                part.stylesheets = [*part.stylesheets, ":host .bk-btn-group { flex-wrap: wrap; }"]
            for child in part.children if isinstance(part, Row) else []:  # buttons side by side share the width
                child.sizing_mode = "stretch_width"
            for child in part.children if isinstance(part, Column) else []:
                child.width = inner
            parts.append(part)

    add(list(groups))
    parts += _reminder(parts)
    return column(*parts, width=CONTROL_WIDTH, sizing_mode="stretch_height", stylesheets=[":host { flex: none; box-sizing: border-box; }"], styles={
        "background": "#f5f8fb", "border": "1px solid #dbe3ea", "border-radius": "10px", "padding": "12px 12px 14px"})


def _reminder(parts) -> list:
    """A line that says when what is on the page is older than the settings: a control that nothing listens to only counts once the button is pressed.
    It is left out where every control acts at once."""
    inside = [part for one in parts for part in ([one] if not getattr(one, "children", None) else one.children)]
    buttons = [part for part in inside if isinstance(part, Button)]
    main = next((b for b in buttons if b.button_type in ("primary", "success")), buttons[0] if len(buttons) == 1 else None)
    if main is None:
        return []
    note = Div(text="", visible=False, width=CONTROL_WIDTH - 36, styles={"font-size": "13px", "color": "#9a5b00"})

    def watch(part, name):
        def changed(attr, old, new):
            alone = len(part._callbacks.get(name, [])) == 1 and not part._callbacks.get(f"{name}_throttled") and not part.js_property_callbacks
            if old != new and alone:  # the module does nothing with it yet
                note.update(text=f"You changed a setting. Press \\u201c{main.label}\\u201d to use it.", visible=True)
        part.on_change(name, changed)

    for part in inside:
        name = next((name for name in ("value", "active") if name in part.properties()), None)
        if name and not isinstance(part, (Button, Toggle)):
            watch(part, name)
    main.on_click(lambda: note.update(visible=False))
    return [note]


ALONG = re.compile(r"\\b(time|date|day|days|hours?|minutes?|seconds?|months?|years?|epochs?|iterations?|steps?|t)\\b", re.I)


PREDICTED, MEASURED = re.compile(r"predict|fitted", re.I), re.compile(r"measured|actual|observed|\\btrue\\b", re.I)


def _parity(part) -> None:
    """Predicted against measured is read against the line y = x, where a perfect prediction lies: added where the plot is only dots."""
    if not isinstance(part, Plot):
        return
    labels = [" ".join(str(getattr(axis, "axis_label", None) or "") for axis in side) for side in (part.below, part.left)]
    if not any(PREDICTED.search(a) and MEASURED.search(b) and not re.search("predict|fitted|residual|error", b, re.I) for a, b in (labels, labels[::-1])):
        return
    if any(isinstance(axis, CategoricalAxis) for axis in [*part.below, *part.left]) or not all(isinstance(getattr(r, "glyph", None), Scatter) for r in part.renderers):
        return  # a table of classes, or a plot with a line of its own
    if not part.renderers or any(isinstance(item, Slope) for item in part.center):
        return
    part.add_layout(Slope(gradient=1, y_intercept=0, line_color="#2c3e50", line_dash="dashed", line_width=2))


def _series(part) -> bool:
    """A plot of something over time (or over steps): it is read along its length, so it gets the whole width."""
    if not isinstance(part, Plot):
        return False
    axes = [axis for axis in part.below]
    return any(isinstance(axis, DatetimeAxis) or ALONG.search(str(getattr(axis, "axis_label", None) or "")) for axis in axes)


def _shape(plot) -> float | None:
    """Width / height of a picture that must keep its shape: its `aspect_ratio`, or its ranges when `match_aspect` is on."""
    if plot.aspect_ratio not in (None, "auto"):
        return plot.aspect_ratio
    x, y = plot.x_range, plot.y_range
    return abs((x.end - x.start) / (y.end - y.start)) if plot.match_aspect and isinstance(x, Range1d) and isinstance(y, Range1d) else None


def _ready(plot) -> None:
    """The legend above, and a series from edge to edge of its frame."""
    _above(plot)
    if _series(plot) and isinstance(plot.x_range, DataRange1d) and "range_padding" not in plot.x_range.properties_with_values(include_defaults=False):
        plot.x_range.range_padding = 0.015


def _has_plot(part) -> bool:
    return isinstance(part, Plot) or any(True for _ in part.select({"type": Plot}))


def _kids(part) -> list:
    return [child[0] if isinstance(child, tuple) else child for child in getattr(part, "children", None) or []]  # a grid has (plot, row, column)


def _fill(part, tall: str, alone: bool = True, room: str = "100%"):
    """Let a plot, or a column or row with plots in it, take the space it is given. A picture with a shape of its own keeps it."""
    if isinstance(part, Plot):
        _ready(part)
        ratio = _shape(part)
        if ratio:
            part.aspect_ratio, part.styles = ratio, {**part.styles, "width": f"min(calc({ratio:.4g} * {tall}), {room})", "height": "auto",
                                                     "flex": "none", "align-self": "flex-start", **({"margin": "0 auto"} if alone else {})}
        else:
            own = part.height if part.height not in (None, 600) else 0
            part.sizing_mode, part.styles = "stretch_both", {**part.styles, "min-height": f"max({own}px, {tall})"}
    elif _kids(part) and _has_plot(part):
        plots = [child for child in _kids(part) if _has_plot(child)]
        share = tall if isinstance(part, Row) or len(plots) < 2 else f"calc({tall} / {len(plots)} + 60px)"
        for child in _kids(part):
            if child in plots:
                _fill(child, share, len(plots) == 1)
            elif child.sizing_mode is None and child.width is None and child.align != "center":
                child.sizing_mode = "stretch_width"
        part.sizing_mode = "stretch_both"
    elif part.sizing_mode is None:
        part.sizing_mode = "stretch_width"
    return part


def _below(part):
    if isinstance(part, str):
        return Div(text=part, sizing_mode="stretch_width")
    if isinstance(part, (list, tuple, Row)):
        kids = [child for child in (_kids(part) if isinstance(part, Row) else part) if child is not None]
        if any(_series(child) for child in kids) and len(kids) > 1:  # each series over the whole width, the others share a row
            others = [child for child in kids if not _series(child)]
            if len(others) == 1 and isinstance(others[0], Plot) and _shape(others[0]) is None:  # alone, the whole width would press it flat
                others[0].height = max(others[0].height if others[0].height not in (None, 600) else 0, 380)
                others[0].styles = {**others[0].styles, "max-width": "760px", "margin": "0 auto"}
            return column(*[_below(child) for child in kids if _series(child)], *([_below(others)] if others else []), sizing_mode="stretch_width", spacing=12)
        return row(*[_below(child) for child in kids], sizing_mode="stretch_width", spacing=16)
    if isinstance(part, Plot):
        _ready(part)
        if _shape(part) is None:
            part.height = part.height if part.height not in (None, 600) else DIAGNOSTIC_HEIGHT
            part.width, part.sizing_mode = None, "stretch_width"
        else:
            part.align = "center"
    elif _kids(part):
        for child in _kids(part):
            _below(child)
        part.sizing_mode = part.sizing_mode or "stretch_width"
    elif part.sizing_mode is None and part.align != "center":
        part.sizing_mode = "stretch_width"
    return part


def tab_layout(panel, main, *args, below=(), intro: str = "") -> LayoutDOM:
    """A tab that fills the screen of a laptop or a larger one: the control panel at the left, the main plot beside it, and under both,
    over the whole width, what comes next. `main` is a plot, a column (a plot and its switches) or a list: at most two plots stand side by
    side, a list inside it is a stack beside the first plot, and more plots come below. Each further part is a plot, a table, a Div, or a list of plots that share a row. Plots over time are never put side by side: each has the whole width, from edge to
    edge. Texts and tables in `main` stand above and below its plots. A drawing keeps its shape with `aspect_ratio=width / height`."""
    after = [part for part in [*args, *(below if isinstance(below, (list, tuple)) else [below])] if part is not None]
    panel = control_panel(panel) if isinstance(panel, (list, tuple, dict)) else panel
    parts = [part for part in (_beside(main) if isinstance(main, (list, tuple)) else _kids(main) if isinstance(main, Row) else [main]) if part is not None]
    plots = [part for part in parts if not isinstance(part, str) and _has_plot(part)]
    if len(plots) > 2 and not any(isinstance(plot, Plot) and (_shape(plot) or _series(plot)) for plot in plots):  # three in a row beside the panel are too narrow to read
        after, parts, plots = [plots[2:], *after], [part for part in parts if part not in plots[2:]], plots[:2]
    for part in [*plots, *(part for part in _flat(after) if not isinstance(part, str))]:
        for plot in part.select({"type": Plot}):
            _parity(plot)
    texts = [part for part in parts if part not in plots and (isinstance(part, (str, Div)))]
    tables = [part for part in parts if part not in plots and part not in texts]
    tall = f"clamp({MAIN_HEIGHT}px, {'56vh' if after else '100vh - 170px'}, 760px)"
    shapes = [_shape(plot) for plot in plots if isinstance(plot, Plot) and _shape(plot)] if len(plots) > 1 else []
    if shapes:  # a drawing beside a plot takes no more than its share of the width, and both have one height
        tall = f"min({tall}, calc(40vw / {max(shapes):.4g}))"
    stacked = len(plots) > 1 and not shapes and any(_series(plot) for plot in plots)
    if stacked:
        middle = [column(*[_fill(plot, f"max({DIAGNOSTIC_HEIGHT}px, calc({tall} / {len(plots)}))") for plot in plots], sizing_mode="stretch_both", spacing=12)]
    else:
        middle = [_fill(plot, tall, len(plots) == 1, f"calc(100% - {CONTROL_WIDTH + 16}px)" if not texts and not tables else "100%") for plot in plots]
    if texts or tables:
        middle = [column(*[_below(part) for part in texts], *([row(*middle, sizing_mode="stretch_both", spacing=16)] if len(middle) > 1 else middle),
                         *[_below(part) for part in tables], sizing_mode="stretch_both", spacing=8)]
    top = row(panel, *middle, sizing_mode="stretch_width", spacing=16)
    head = [Div(text=intro, sizing_mode="stretch_width", margin=0, styles={"font-size": "15px", "color": "#4f5f6f"})] if intro else []
    return column(*head, top, *[_below(part) for part in after], sizing_mode="stretch_width", spacing=12, styles={"padding-top": "12px"})


def section_label(text: str) -> Div:
    """A small uppercase heading between rows of a tab, e.g. section_label("Residual analysis")."""
    return Div(text=f"<b>{text.upper()}</b>", styles={"color": "#2c3e50", "font-size": "13px", "letter-spacing": "0.06em",
                                                    "margin": "4px 0 -6px"})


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
import traceback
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
    if refreshers and refreshers[0]:  # the first tab is open already, so nobody clicks it: it stayed empty
        try:
            refreshers[0]()
        except Exception:  # as when a tab is clicked: the other tabs still open, and the log names the fault
            traceback.print_exc()
    return tabs
'''

KIT_FILES = {"templates/base.html": BASE_HTML, "static/css/module.css": MODULE_CSS, "module_theme.py": MODULE_THEME, "module_tabs.py": MODULE_TABS}


# Every module_theme.py this kit wrote before the present one (sha256 of the text with LF ends). When MODULE_THEME changes, add
# the hash it had: tests/test_design_kit_versions.py says so and prints it.
EARLIER_THEMES = {
    "5ace20cceba593d1",
    "4200bb6844c25792", "8473830cc270cb38", "1adef48cfd2189a4", "9b78a4c85ee57bb8",
    "5b40862857c945b1", "b9a6f813760420ea", "576af9b7318a2438", "d0ca7f2c54d4be53", "09fb977553ccd97c",
}


def fingerprint(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()[:16]


def shown_text(module: Path, path: str) -> str:
    """A file as the Builder is shown it: an earlier plot style file nobody edited is shown as the present one, which comes with the
    first code that uses it."""
    return (newer_theme(module) if path == "module_theme.py" else None) or (Path(module) / path).read_text(encoding="utf-8", errors="replace")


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
