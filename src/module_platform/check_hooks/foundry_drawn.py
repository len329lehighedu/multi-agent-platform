"""What a learner sees of a module's plots and tables, read from the Bokeh document while layout.APP_LOAD_CHECK walks through its tabs.

`look` is called with a tab as it opens and after each of its buttons and notes what is wrong; `faults` and `questions` say it at the
end. Each kind is one line with all its places: an agent repairs from it, and pays for every round. A fault is a fact. What may be
meant that way is a question for the Designer, who sees the picture. Runs in the module's own process, like the other check hooks.
"""

from __future__ import annotations  # the module may run on an older Python

import re

import numpy as np
from bokeh.colors import named
from bokeh.core.property.vectorization import Field, Unspecified, Value
from bokeh.models import (Axis, Button, CategoricalAxis, DataTable, Div, FileInput, GlyphRenderer, GraphRenderer, Grid, Image, ImageRGBA, ImageURL, LayoutDOM, Legend, Line,
                          LogScale, MercatorAxis, Plot, Range1d, Rect, Scatter, TextInput, Wedge, AnnularWedge)
from sitecustomize import ASKS

SHOWN = 12  # places named of one kind
SAME_COLOUR = 12  # CIELAB distance under which two colours read as one
ON_PURPOSE = re.compile(r"\b(zoom\w*|close-up)\b", re.I)
EDGES = re.compile(r"\b(plus|minus|upper|lower|high|low|top|bottom|max\w*|min\w*)\b|[+\u2212\u00b1-]", re.I)  # what tells the two edges of one band apart
CSS_COLOUR = re.compile(r"#[0-9a-f]{3,8}$|(rgb|hsl)a?\(", re.I)


def _name(plot) -> str:
    return (str(getattr(plot.title, "text", "") or "") or "untitled")[:60]


def _values(renderer, spec) -> np.ndarray | None:
    """The numbers a glyph reads for one of its properties; None for names, dates and lists of lists."""
    values = renderer.data_source.data.get(spec.field) if isinstance(spec, Field) else spec
    if getattr(getattr(values, "dtype", None), "kind", "") in ("M", "m"):  # numpy counts days or nanoseconds, an axis milliseconds
        return None
    try:
        values = np.asarray(values, dtype=float)
    except Exception:
        return None
    return values if values.ndim == 1 else None


def _spec(glyph, name):
    """`glyph.x` as a Field, a Value or a number: Bokeh gives the bare name of a column for most fields."""
    value = getattr(glyph, name, None)
    return Field(value) if isinstance(value, str) else value.value if isinstance(value, Value) else value


def _scales(plot, renderer):
    return plot.extra_x_scales.get(renderer.x_range_name, plot.x_scale), plot.extra_y_scales.get(renderer.y_range_name, plot.y_scale)


def _draws(plot, renderer) -> bool:
    """At least one mark of this renderer can be seen: it has a row, a place on both axes (0 has none on a log axis) and a colour."""
    source = getattr(renderer, "data_source", None)
    if source is None or not hasattr(source, "data"):
        return True  # a map, a network, a file the browser reads
    glyph, rows = renderer.glyph, max((len(column) for column in source.data.values()), default=1)
    can = np.ones(rows, dtype=bool)
    for scale, names in zip(_scales(plot, renderer), (("x", "left", "right"), ("y", "top", "bottom", "y1", "y2"))):
        for name in names:
            spec = _spec(glyph, name)
            values = None if spec is None else _values(renderer, spec) if isinstance(spec, Field) else np.full(rows, spec) if isinstance(spec, (int, float)) else None
            if values is not None and len(values) == rows:
                can &= np.isfinite(values) & ((values > 0) | (not isinstance(scale, LogScale)))
    for name in ("fill_color", "line_color"):
        spec = _spec(glyph, name)
        if isinstance(spec, Field) and spec.transform is Unspecified:
            column = [str(value) for value in list(source.data.get(spec.field, []))[:200]]  # none for a colour given by its name
            if column and not any(CSS_COLOUR.match(value) or value.lower() in named.__all__ for value in column):
                return False
    return bool(can.any())


def _shows(plot) -> bool:
    """Anything but axes. A drawing made only of labels and arrows counts."""
    try:
        return any(_draws(plot, r) for r in plot.renderers if r.visible) if plot.renderers else any(not isinstance(part, (Axis, Grid, Legend)) for part in plot.center)
    except Exception:  # an unusual plot: left alone
        return True


def _on_white(colour, alpha) -> np.ndarray | None:
    """A colour as it reads on the plot, in CIELAB."""
    if not isinstance(colour, str):
        return None
    try:
        rgb = getattr(named, colour.lower()) if colour.lower() in named.__all__ else None
        code = rgb.to_hex()[1:] if rgb is not None else colour.lstrip("#")
        code = "".join(digit * 2 for digit in code) if len(code) == 3 else code
        part = np.array([int(code[i:i + 2], 16) / 255 for i in (0, 2, 4)])
    except Exception:
        return None
    alpha = alpha if isinstance(alpha, (int, float)) else 1.0
    part = part * alpha + 1 - alpha
    part = np.where(part > .04045, ((part + .055) / 1.055) ** 2.4, part / 12.92)
    xyz = np.array([[.4124, .3576, .1805], [.2126, .7152, .0722], [.0193, .1192, .9505]]) @ part / np.array([.9505, 1, 1.089])
    f = np.where(xyz > .008856, np.cbrt(xyz), 7.787 * xyz + 16 / 116)
    return np.array([116 * f[1] - 16, 500 * (f[0] - f[1]), 200 * (f[1] - f[2])])


def _look(renderer) -> tuple | None:
    """(everything but the colour that tells a series apart, its size, its colour)"""
    glyph = renderer.glyph
    filled = getattr(glyph, "fill_color", None) is not None and getattr(glyph, "fill_alpha", 1) != 0
    side = "fill" if filled else "line"
    colour = _on_white(getattr(glyph, f"{side}_color", None), getattr(glyph, f"{side}_alpha", 1))
    dash = getattr(glyph, "line_dash", None) if isinstance(glyph, Line) else None
    size = glyph.line_width if isinstance(glyph, Line) else getattr(glyph, "size", None)
    return None if colour is None else ((type(glyph).__name__, filled, str(dash), str(getattr(glyph, "marker", "")), str(getattr(glyph, "hatch_pattern", ""))),
                                        size if isinstance(size, (int, float)) else None, colour)


def _alike(a, b) -> bool:
    (kind, size, colour), (other_kind, other_size, other_colour) = a, b
    apart = size and other_size and max(size, other_size) >= 2 * min(size, other_size)  # the selected line and the thin ones behind it
    return kind == other_kind and not apart and float(np.linalg.norm(colour - other_colour)) < SAME_COLOUR


def _listed(places) -> str:
    places = list(places)
    return "; ".join(places[:SHOWN]) + (f"; and {len(places) - SHOWN} more" if len(places) > SHOWN else "")


class Look:
    def __init__(self, files):
        self.files = files  # {title of a tab: the file it is written in}
        self.parts, self.shown = {}, set()  # id: (tab, name, "plot" or "table"); those that showed something at least once
        self.flat, self.moves = {}, set()
        self.pressed, self.waits = set(), {}  # tabs whose buttons were all pressed; tab: why something in it may wait for the learner
        self.told = {}  # tab: what the page answered that tells the learner to do something else
        self.untitled, self.outside, self.alike, self.cut = {}, {}, {}, {}

    def _in(self, tab, name, more="") -> str:
        return " ".join(f"'{name}' in the tab '{tab}'{f' ({self.files[tab]})' if tab in self.files else ''}{more}".split())

    # -- while the load check walks --------------------------------------------

    def look(self, tab, layout, pressed=False) -> None:
        """Note what the plots and tables of a tab show now; `pressed`: after one of its buttons."""
        self.fill(tab, layout)
        hidden = self._hidden(layout)
        for plot in layout.select({"type": Plot}):
            if not plot.visible or plot.id in hidden:
                continue
            drawn = [r for r in plot.renderers if isinstance(r, GlyphRenderer) and r.visible and hasattr(r.data_source, "data")]
            try:
                if plot.id in self.shown:  # an empty one may get its titles with its data
                    self._axes(tab, plot, drawn)
                drawn = [r for r in drawn if any(len(column) for column in r.data_source.data.values())]
                self._ranges(tab, plot, drawn, layout)
                self._colours(tab, plot, drawn)
                if pressed:
                    self._flat(tab, plot, drawn)
            except Exception:  # an unusual plot: left alone
                continue

    def fill(self, tab, layout) -> None:
        """Only what is empty: a plot that showed something once, whatever was set or pressed, is not."""
        hidden = self._hidden(layout)
        for plot in layout.select({"type": Plot}):
            if plot.visible and plot.id not in hidden and plot.id not in self.shown:
                self.parts[plot.id] = (tab, _name(plot), "plot")
                if _shows(plot):
                    self.shown.add(plot.id)
        for table in layout.select({"type": DataTable}):
            if table.visible and table.id not in hidden and table.id not in self.shown:
                self.parts[table.id] = (tab, ", ".join(str(c.title or c.field) for c in table.columns)[:60], "table")
                if any(len(column) for column in table.source.data.values()):
                    self.shown.add(table.id)

    def all_pressed(self, tab, layout, texts, later) -> None:
        """Every button of the tab was pressed. What is empty may still wait for the learner: `texts` are the answers in the page,
        `later`: a thread or a timer still works on the result."""
        self.pressed.add(tab)
        if asked := next((text for text in texts if ASKS.search(text)), None):
            self.told[tab] = f"the learner, who reads: \"{asked[:120]}\""
        if later:
            why = "a result that is still being computed"
        elif any(w.disabled for w in layout.select({"type": Button})):
            why = "a button that is not enabled yet"
        elif any(not w.value for w in layout.select({"type": TextInput})) or any(w._callbacks for w in layout.select({"type": FileInput})):
            why = "a text or a file from the learner"
        elif any(p._event_callbacks or any(getattr(getattr(r, "data_source", None), "selected", None) and r.data_source.selected._callbacks for r in p.renderers)
                 for p in layout.select({"type": Plot})):
            why = "a click on a plot"
        else:
            return
        self.waits[tab] = why

    @staticmethod
    def _hidden(layout) -> set:
        return {part.id for box in layout.select({"visible": False}) if isinstance(box, LayoutDOM) for part in box.select({"type": LayoutDOM})}

    def _axes(self, tab, plot, drawn) -> None:
        if any(isinstance(r, GraphRenderer) for r in plot.renderers) or any(isinstance(r.glyph, (Image, ImageRGBA, ImageURL, Rect, Wedge, AnnularWedge)) for r in drawn):
            return  # a picture, a board, a pie
        sides = [side for side, axes in (("x", [*plot.below, *plot.above]), ("y", [*plot.left, *plot.right])) for axis in axes
                 if isinstance(axis, Axis) and axis.visible and not axis.axis_label and not isinstance(axis, (CategoricalAxis, MercatorAxis))
                 and not axis.major_label_overrides and axis.major_label_text_color is not None and not str(axis.major_label_text_font_size).startswith("0")]
        if sides:
            self.untitled[plot.id] = self._in(tab, _name(plot), f": {' and '.join(dict.fromkeys(sides))}")
        else:  # it was given one when the result came
            self.untitled.pop(plot.id, None)

    def _ranges(self, tab, plot, drawn, layout) -> None:
        for renderer in drawn:
            if not isinstance(renderer.glyph, (Line, Scatter)) or not renderer.data_source.data:
                continue
            for side, spec, axis in (("x", "x", plot.extra_x_ranges.get(renderer.x_range_name, plot.x_range)), ("y", "y", plot.extra_y_ranges.get(renderer.y_range_name, plot.y_range))):
                values = _values(renderer, _spec(renderer.glyph, spec))
                if type(axis) is not Range1d or values is None or not isinstance(axis.start, (int, float)) or not isinstance(axis.end, (int, float)):
                    continue
                low, high = sorted((axis.start, axis.end))
                values, room = values[np.isfinite(values)], 1e-6 * (high - low)
                out = int(((values < low - room) | (values > high + room)).sum())
                if not out:
                    continue
                said = [_name(plot), *(d.text for d in layout.select({"type": Div}))]
                what = f": {out} of {len(values)} points, {side} from {values.min():.4g} to {values.max():.4g} on an axis from {low:.4g} to {high:.4g}"
                if isinstance(renderer.glyph, Scatter) and not any(ON_PURPOSE.search(text) for text in said):
                    self.outside.setdefault((plot.id, side), self._in(tab, _name(plot), what))
                elif isinstance(renderer.glyph, Line):  # a curve that runs away is often cut on purpose
                    self.cut.setdefault((plot.id, side), self._in(tab, _name(plot), what))

    def _colours(self, tab, plot, drawn) -> None:
        names = {r.id: str(getattr(item.label, "value", None) or "").split(" (")[0] for legend in plot.legend for item in legend.items if item.visible for r in item.renderers}
        looks = [(names[r.id], look) for r in drawn if names.get(r.id) and (look := _look(r))]
        for i, (name, look) in enumerate(looks):
            for other, other_look in looks[i + 1:]:
                if EDGES.sub("", name).split() != EDGES.sub("", other).split() and _alike(look, other_look):
                    self.alike.setdefault((plot.id, *sorted((name, other))), f"'{name}' and '{other}' in {self._in(tab, _name(plot))}")

    def _flat(self, tab, plot, drawn) -> None:
        if not drawn or not all(isinstance(r.glyph, (Line, Scatter)) for r in drawn):
            return
        series = [values[np.isfinite(values)] for r in drawn if (values := _values(r, _spec(r.glyph, "y"))) is not None]
        series = [values for values in series if len(values) > 5]
        if series and all(np.ptp(values) <= 1e-9 * max(1.0, np.abs(values).max()) for values in series):
            self.flat[plot.id] = self._in(tab, _name(plot))
        elif series:
            self.moves.add(plot.id)

    def empty_in(self, tab) -> bool:
        return any(where == tab and id_ not in self.shown for id_, (where, _name, _kind) in list(self.parts.items()))

    # -- at the end --------------------------------------------------------------

    def _empty(self, kind, waits) -> list[str]:
        """A plot may wait for a guess; a table with nothing in it, and a text that asks for another setting, is a default that shows nothing."""
        why = {**self.waits, **self.told} if kind == "plot" else self.waits
        return [self._in(tab, name, f", which waits for {why[tab]}" if waits else "") for id_, (tab, name, what) in list(self.parts.items())
                if what == kind and id_ not in self.shown and tab in self.pressed and (tab in why) == waits]

    def faults(self) -> list[tuple[str, list[str]]]:
        """Facts about Bokeh or about the default settings: for each kind what to do, with its places, and each place as a sentence of its own."""
        kinds = (
            (self._empty("plot", False), "Only axes, no data: {}", "These plots show only their axes after every button of their tab was pressed with the default settings: {}. "
             "Give each a default that has a result, or draw the data alone; on a log axis nothing at 0 or below is drawn, and a colour column holds CSS colours."),
            (self._empty("table", False), "A table without rows: {}", "These tables show only their headers after every button of their tab was pressed with the default settings: {}. "
             "Choose defaults that give at least one row, or leave the table out while it has none (`visible=False`)."),
            (self.outside.values(), "Data points outside the plot: {}", "A fixed axis range hides data points: {}. Leave out x_range or y_range so that it follows the data, or make it wide enough."),
            (self.alike.values(), "Two series that look the same: {}", "Two series of one plot look the same: {}. Give each a colour of its own, or another dash or marker."),
            (self.untitled.values(), "No axis title: {}", "These axes have no title: {}. Name the quantity and its unit: `figure(x_axis_label=\"time (s)\", y_axis_label=\"height (m)\")`."))
        return [("- " + text.format(_listed(places)), [short.format(place) for place in list(places)[:SHOWN]]) for places, short, text in kinds if places]

    def questions(self) -> list[str]:
        flat = [place for id_, place in self.flat.items() if id_ not in self.moves]
        kinds = ((self._empty("plot", True) + self._empty("table", True), "Still empty after the buttons of their tab: {}. Does the learner see what to do there?"),
                 (flat, "Every line is flat with the default settings: {}. Is that the lesson, or do the defaults show nothing?"),
                 (self.cut.values(), "A fixed axis range cuts a line: {}. Does the learner still see what matters?"))
        return [text.format(_listed(places)) for places, text in kinds if places]
