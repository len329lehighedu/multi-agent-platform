"""What a learner sees of a module's plots and tables, read from the Bokeh document while layout.APP_LOAD_CHECK walks through its tabs.

`look` is called with a tab as it opens and after each of its buttons and notes what is wrong; `faults` and `questions` say it at the
end. Each kind is one line with all its places: an agent repairs from it, and pays for every round. A fault is a fact. What may be
meant that way is a question for the Designer, who sees the picture. Runs in the module's own process, like the other check hooks.
"""

from __future__ import annotations  # the module may run on an older Python

import re
from numbers import Real

import numpy as np
from bokeh.colors import named
from bokeh.core.property.vectorization import Field, Unspecified, Value
from bokeh.models import (AnnularWedge, Axis, Button, CategoricalAxis, Circle, DataRange1d, DataTable, Div, Dropdown, FileInput, FixedTicker, GlyphRenderer, GraphRenderer,
                          Grid, HBar, Image, ImageRGBA, ImageURL, LayoutDOM, Legend, Line, LogScale, MercatorAxis, MultiChoice, MultiSelect, Plot, Range1d, Rect, Scatter,
                          TextInput, Toggle, VBar, Wedge)
from sitecustomize import ASKS

SHOWN = 12  # places named of one kind
SAME_COLOUR = 12  # CIELAB distance under which two colours read as one
ON_PURPOSE = re.compile(r"\bzoom|\bclose-up\b", re.I)  # in a title; a text beside the plot may only say that the wheel zooms
SAYS_SO = re.compile(r"\bzoomed\b|\bzooms in\b|\bclose-up\b", re.I)
WAITS = re.compile(r"\b(guess|missing)\b", re.I)  # beside ASKS: "Your guess is still missing."
EDGES = re.compile(r"\b(plus|minus|upper|lower|high|low|top|bottom|max\w*|min\w*)\b|[+\u2212\u00b1-]", re.I)  # what tells the two edges of one band apart
CSS_COLOUR = re.compile(r"#[0-9a-f]{3,8}$|(rgb|hsl)a?\(", re.I)


def _age(part) -> tuple:
    return len(part.id), part.id


def in_order(layout, kind) -> list:
    """The parts of a kind in the order the module made them: `select` gives them in another order every time, and "Keep this run" before "Run" keeps nothing."""
    return sorted(layout.select({"type": kind}), key=_age)


def _title(plot) -> str:
    return str(getattr(plot.title, "text", "") or "")[:60]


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
            column = list(source.data.get(spec.field, []))[:200]  # none for a colour given by its name; (r, g, b) is one too
            if column and all(isinstance(value, str) and not CSS_COLOUR.match(value) and value.lower() not in named.__all__ for value in column):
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
    """(everything but the colour that tells a series apart, its size, its colour, the colour of its outline)"""
    glyph = renderer.glyph
    filled = getattr(glyph, "fill_color", None) is not None and getattr(glyph, "fill_alpha", 1) != 0
    side = "fill" if filled else "line"
    colour = _on_white(getattr(glyph, f"{side}_color", None), getattr(glyph, f"{side}_alpha", 1))
    dash = getattr(glyph, "line_dash", None) if isinstance(glyph, Line) else None
    size = glyph.line_width if isinstance(glyph, Line) else getattr(glyph, "size", None)
    edge = _on_white(glyph.line_color, getattr(glyph, "line_alpha", 1)) if filled and getattr(glyph, "line_color", None) is not None else colour
    return None if colour is None or edge is None else ((type(glyph).__name__, filled, str(dash), str(getattr(glyph, "marker", "")), str(getattr(glyph, "hatch_pattern", ""))),
                                                        size if isinstance(size, (int, float)) else None, colour, edge)


def _alike(a, b) -> bool:
    (kind, size, *colours), (other_kind, other_size, *other_colours) = a, b
    apart = size and other_size and max(size, other_size) >= 2 * min(size, other_size)  # the selected line and the thin ones behind it
    return kind == other_kind and not apart and all(float(np.linalg.norm(one - other)) < SAME_COLOUR for one, other in zip(colours, other_colours))


def _bounds(axis) -> tuple[float, float] | None:
    """What a range is held to: a Range1d, or one that follows the data but for `p.y_range.start = 0`."""
    if type(axis) not in (Range1d, DataRange1d):
        return None
    start, end = (value if isinstance(value, Real) and np.isfinite(value) else None for value in (axis.start, axis.end))
    if start is None and end is None or type(axis) is Range1d and None in (start, end):  # dates
        return None
    if None in (start, end) and axis.flipped:
        start, end = end, start
    low, high = -np.inf if start is None else start, np.inf if end is None else end
    return min(low, high), max(low, high)


def _names_nothing(axis) -> bool:
    """An axis without numbers, such as that of a drawing, needs no title."""
    return (axis.major_label_text_color is None or axis.major_label_text_alpha == 0 or str(axis.major_label_text_font_size).startswith("0")
            or isinstance(axis.ticker, FixedTicker) and not len(axis.ticker.ticks) or bool(axis.major_label_overrides))


def _sides(plot):
    """(side, axis, its range) of every axis that is shown"""
    for side, axes in (("x", [*plot.below, *plot.above]), ("y", [*plot.left, *plot.right])):
        for axis in axes:
            if isinstance(axis, Axis) and axis.visible:
                yield side, axis, getattr(plot, f"extra_{side}_ranges").get(getattr(axis, f"{side}_range_name"), getattr(plot, f"{side}_range"))


def _titled(axis) -> bool:
    return bool(str(axis.axis_label or "").strip())


def _once(places) -> list[str]:
    return list(dict.fromkeys(list(places)))  # a plot that is made anew at every press is one place


def _listed(places) -> str:
    return "; ".join(places[:SHOWN]) + (f"; and {len(places) - SHOWN} more" if len(places) > SHOWN else "")


class Look:
    def __init__(self, files):
        self.files = files  # {title of a tab: the file it is written in}
        self.names = {}  # id of a plot: its title, or its number in the tab
        self.parts, self.shown = {}, set()  # id: (tab, name, "plot" or "table"); those that showed something at least once
        self.flat, self.moves = {}, set()
        self.pressed, self.waits = set(), {}  # tabs whose buttons were all pressed; tab: why something in it may wait for the learner
        self.told = {}  # tab: what the page answered that tells the learner to do something else
        self.walked = False  # every button of every tab was pressed: before that, an empty plot may only not have had its turn
        self.held, self.moved = {}, set()  # id of a plot: its ranges as the app opened; the plots whose range a control moves
        self.untitled, self.outside, self.alike, self.cut = {}, {}, {}, {}

    def _in(self, tab, name, more="") -> str:
        return " ".join(f"'{name}' in the tab '{tab}'{f' ({self.files[tab]})' if tab in self.files else ''}{more}".split())

    # -- while the load check walks --------------------------------------------

    def look(self, tab, layout, pressed=False) -> None:
        """Note what the plots and tables of a tab show now; `pressed`: after one of its buttons."""
        plots = self.fill(tab, layout)
        titled = {of.id for plot in plots for _side, axis, of in _sides(plot) if _titled(axis)}  # a plot above another may leave the shared title to it
        for plot in plots:
            drawn = [r for r in plot.renderers if isinstance(r, GlyphRenderer) and r.visible and hasattr(r.data_source, "data")]
            try:
                if plot.id in self.shown:  # an empty one may get its titles with its data
                    self._axes(tab, plot, drawn, titled)
                drawn = [r for r in drawn if any(len(column) for column in r.data_source.data.values())]
                self._ranges(tab, plot, drawn, layout)
                self._colours(tab, plot, drawn)
                if pressed:
                    self._flat(tab, plot, drawn)
            except Exception:  # an unusual plot: left alone
                continue

    def fill(self, tab, layout) -> list:
        """Only what is empty: a plot that showed something once, whatever was set or pressed, is not. Returns the plots that are shown."""
        every = sorted(layout.references(), key=_age)  # once: walking through a tab's models takes a hundredth of a second
        hidden = {part.id for box in every if isinstance(box, LayoutDOM) and not box.visible for part in box.select({"type": LayoutDOM})}
        plots, tables = ([part for part in every if isinstance(part, kind) and part.visible and part.id not in hidden] for kind in (Plot, DataTable))
        self.names.update({plot.id: _title(plot) or f"untitled plot {at}" for at, plot in enumerate(plots, 1)})
        for plot in plots:
            if plot.id not in self.shown:
                self.parts[plot.id] = (tab, self.names[plot.id], "plot")
                if _shows(plot):
                    self.shown.add(plot.id)
        for table in tables:
            if table.id not in self.shown:
                self.parts[table.id] = (tab, ", ".join(str(c.title or c.field) for c in table.columns)[:60], "table")
                if any(len(column) for column in table.source.data.values()):
                    self.shown.add(table.id)
        here = {part.id for part in (*plots, *tables)}
        for gone in [id_ for id_, (where, *_rest) in list(self.parts.items()) if where == tab and id_ not in here]:
            self.parts.pop(gone)  # an empty plot that the result replaced, or that was hidden
        return plots

    def ranges(self, doc) -> None:
        """Called as the app opens and with every other setting of a control: a window the learner moves is not a range that hides points."""
        if not self.held:
            self.held = {plot: (_bounds(plot.x_range), _bounds(plot.y_range)) for plot in doc.select({"type": Plot})}
        self.moved |= {plot.id for plot, was in self.held.items() if was != (_bounds(plot.x_range), _bounds(plot.y_range))}

    def all_pressed(self, tab, layout, texts, later) -> None:
        """Every button of the tab was pressed. What is empty may still wait for the learner: `texts` are the answers in the page,
        `later`: a thread or a timer still works on the result."""
        self.pressed.add(tab)
        if asked := next((text for text in texts if ASKS.search(text) or WAITS.search(text)), None):
            self.told[tab] = f"the learner, who reads: \"{asked[:120]}\""
        if later:
            why = "a result that is still being computed"
        elif any(w.disabled for w in layout.select({"type": Button})):
            why = "a button that is not enabled yet"
        elif any(not w.value for kind in (TextInput, MultiChoice, MultiSelect) for w in layout.select({"type": kind})) or any(w._callbacks for w in layout.select({"type": FileInput})):
            why = "a choice, a text or a file from the learner"
        elif any(not w.active for w in layout.select({"type": Toggle})) or list(layout.select({"type": Dropdown})):
            why = "a switch or a menu that the checks do not use"
        elif any(p._event_callbacks for p in layout.select({"type": Plot})) or any(
                source is not None and source.selected._callbacks for source in (*(getattr(r, "data_source", None) for r in layout.select({"type": GlyphRenderer})),
                                                                                 *(t.source for t in layout.select({"type": DataTable})))):
            why = "a click on a plot or on a row"
        else:
            return
        self.waits[tab] = why

    def _axes(self, tab, plot, drawn, titled) -> None:
        if any(isinstance(r, GraphRenderer) for r in plot.renderers) or any(isinstance(r.glyph, (Image, ImageRGBA, ImageURL, Rect, Wedge, AnnularWedge)) for r in drawn):
            return  # a picture, a board, a pie
        sides = [side for side, axis, of in _sides(plot)
                 if not _titled(axis) and of.id not in titled and not isinstance(axis, (CategoricalAxis, MercatorAxis)) and not _names_nothing(axis)]
        if sides:
            self.untitled[plot.id] = self._in(tab, self.names[plot.id], f": {' and '.join(dict.fromkeys(sides))}")
        else:  # it was given one when the result came
            self.untitled.pop(plot.id, None)

    def _ranges(self, tab, plot, drawn, layout) -> None:
        for renderer in drawn:
            if not isinstance(renderer.glyph, (Line, Scatter, Circle, VBar, HBar)) or not renderer.data_source.data:
                continue
            bars = isinstance(renderer.glyph, (VBar, HBar))
            ends = (("y", "top"),) if isinstance(renderer.glyph, VBar) else (("x", "right"),) if bars else (("x", "x"), ("y", "y"))
            for side, spec in ends:
                held = _bounds(getattr(plot, f"extra_{side}_ranges").get(getattr(renderer, f"{side}_range_name"), getattr(plot, f"{side}_range")))
                values = None if held is None else _values(renderer, _spec(renderer.glyph, spec))
                if values is None or not np.isfinite(values).any():
                    continue
                (low, high), values = held, values[np.isfinite(values)]
                room = 1e-6 * (max(high if np.isfinite(high) else values.max(), values.max()) - min(low if np.isfinite(low) else values.min(), values.min()))
                out = int(((values < low - room) | (values > high + room)).sum())
                if not out:
                    continue
                if ON_PURPOSE.search(_title(plot)) or any(SAYS_SO.search(d.text) for d in layout.select({"type": Div})):
                    continue
                shown = " ".join(f"{word} {end:.4g}" for word, end in (("from", low), ("to", high)) if np.isfinite(end))
                what = f": {out} of {len(values)} {'bars' if bars else 'points'}, {side} from {values.min():.4g} to {values.max():.4g} on an axis {shown}"
                if not isinstance(renderer.glyph, Line) and plot.id not in self.moved:
                    self.outside.setdefault((plot.id, side), self._in(tab, self.names[plot.id], what))
                else:  # a curve that runs away is often cut on purpose, and a window is the learner's to move
                    self.cut.setdefault((plot.id, side), self._in(tab, self.names[plot.id], what))

    def _colours(self, tab, plot, drawn) -> None:
        names = {r.id: str(getattr(item.label, "value", None) or "").split(" (")[0] for legend in plot.legend for item in legend.items if item.visible for r in item.renderers}
        looks = [(names[r.id], look) for r in drawn if names.get(r.id) and (look := _look(r))]
        for i, (name, look) in enumerate(looks):
            for other, other_look in looks[i + 1:]:
                if EDGES.sub("", name).split() != EDGES.sub("", other).split() and _alike(look, other_look):
                    self.alike.setdefault((plot.id, *sorted((name, other))), f"'{name}' and '{other}' in {self._in(tab, self.names[plot.id])}")

    def _flat(self, tab, plot, drawn) -> None:
        if not drawn or not all(isinstance(r.glyph, (Line, Scatter)) for r in drawn):
            return
        series = [values[np.isfinite(values)] for r in drawn if (values := _values(r, _spec(r.glyph, "y"))) is not None]
        series = [values for values in series if len(values) > 5]
        if series and all(np.ptp(values) <= 1e-9 * max(1.0, np.abs(values).max()) for values in series):
            self.flat[plot.id] = self._in(tab, self.names[plot.id])
        elif series:
            self.moves.add(plot.id)

    def empty_in(self, tab) -> bool:
        return any(where == tab and id_ not in self.shown for id_, (where, _name, _kind) in list(self.parts.items()))

    # -- at the end --------------------------------------------------------------

    def _empty(self, kind, waits) -> list[str]:
        """A plot may wait for a guess; a table with nothing in it, and a text that asks for another setting, is a default that shows nothing."""
        why = {**self.waits, **self.told} if kind == "plot" else self.waits
        if not self.walked:
            why = {**{tab: "a button that the checks had no time to press" for tab in self.pressed}, **why}
        return [self._in(tab, name, f", which waits for {why[tab]}" if waits else "") for id_, (tab, name, what) in list(self.parts.items())
                if what == kind and id_ not in self.shown and tab in self.pressed and (tab in why) == waits]

    def faults(self) -> list[tuple[str, list[str]]]:
        """Facts about Bokeh or about the default settings: for each kind what to do, with its places, and each place as a sentence of its own."""
        kinds = (
            (self._empty("plot", False), "Only axes, no data: {}", "These plots show only their axes after every button of their tab was pressed with the default settings: {}. "
             "Give each a default that has a result, or draw the data alone; on a log axis nothing at 0 or below is drawn, and a colour column holds CSS colours."),
            (self._empty("table", False), "A table without rows: {}", "These tables show only their headers after every button of their tab was pressed with the default settings: {}. "
             "Choose defaults that give at least one row, or leave the table out while it has none (`visible=False`)."),
            (self.outside.values(), "Data points outside the plot: {}", "A fixed axis range hides data: {}. Let the range follow the data (no `x_range`, `y_range`, `start` or `end`), or make it wide enough."),
            (self.alike.values(), "Two series that look the same: {}", "Two series of one plot look the same: {}. Give each a colour of its own, or another dash or marker."),
            (self.untitled.values(), "No axis title: {}", "These axes have no title: {}. Name the quantity and its unit: `figure(x_axis_label=\"time (s)\", y_axis_label=\"height (m)\")`."))
        return [("- " + text.format(_listed(places)), [short.format(place) for place in places[:SHOWN]]) for found, short, text in kinds if (places := _once(found))]

    def questions(self) -> list[str]:
        flat = [place for id_, place in list(self.flat.items()) if id_ not in self.moves]
        kinds = ((self._empty("plot", True) + self._empty("table", True), "Still empty after the buttons of their tab: {}. Does the learner see what to do there?"),
                 (flat, "Every line is flat with the default settings: {}. Is that the lesson, or do the defaults show nothing?"),
                 (self.cut.values(), "A fixed axis range leaves something out: {}. Does the learner still see what matters?"))
        return [text.format(_listed(places)) for found, text in kinds if (places := _once(found))]
