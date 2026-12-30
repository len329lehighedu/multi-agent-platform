"""What a learner sees of a module's plots and tables, read from the Bokeh document while layout.APP_LOAD_CHECK walks through its tabs.

`look` is called with a tab as it opens and after each of its buttons and notes what is wrong; `faults` and `questions` say it at the
end. Each kind is one line with all its places: an agent repairs from it, and pays for every round. A fault is a fact. What may be
meant that way is a question for the Designer, who sees the picture. Runs in the module's own process, like the other check hooks.
"""

from __future__ import annotations  # the module may run on an older Python

import re
from numbers import Real
from types import SimpleNamespace

import numpy as np
from bokeh.colors import named
from bokeh.core.property.vectorization import Field, Unspecified, Value
from bokeh.models import (AllIndices, AnnularWedge, Axis, Band, Button, CategoricalAxis, CategoricalColorMapper, CategoricalScale, Circle, DataRange1d, DataTable, Div, Dropdown, FileInput, FixedTicker, GlyphRenderer, GraphRenderer,
                          Grid, HBar, Image, ImageRGBA, ImageURL, LayoutDOM, Legend, Line, LinearColorMapper, LogScale, MercatorAxis, MultiChoice, MultiLine, MultiSelect, Paragraph, Plot, PreText,
                          Range1d, Rect, Scatter, Step, StringFormatter, TextInput, Toggle, VBar, Wedge, Whisker)
from sitecustomize import ASKS

SHOWN = 12  # places named of one kind
SAME_COLOUR = 12  # CIELAB distance under which two colours read as one
ON_PURPOSE = re.compile(r"\bzoom|\bclose-up\b", re.I)  # in a title; a text beside the plot may only say that the wheel zooms
SAYS_SO = re.compile(r"\bzoomed\b|\bzooms in\b|\bclose-up\b", re.I)
WAITS = re.compile(r"\b(guess|missing)\b", re.I)  # beside ASKS: "Your guess is still missing."
EDGES = re.compile(r"\b(plus|minus|upper|lower|high|low|top|bottom|max\w*|min\w*)\b|[+\u2212\u00b1-]", re.I)  # what tells the two edges of one band apart
CSS_COLOUR = re.compile(r"#[0-9a-f]{3,8}$|(rgb|hsl)a?\(", re.I)
TYPESET = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$|<(script|style|code|pre)\b.*?</\1>|<[^>]+>", re.S)  # what Bokeh sets in a Div, and what is no text
HELD_BACK = re.compile(r"\b(test|held|unseen|new|future)\b", re.I)  # dots a fitted line need not reach
TEX = re.compile(r"\\(?:(?:[dt]?frac|sqrt|sum|prod|int|partial|nabla|infty|cdot|times|approx|leq?|geq?|neq|pm|sim|propto|hat|vec|tilde|overline|"
                 r"alpha|beta|gamma|delta|(?:var)?epsilon|eta|(?:var)?theta|kappa|lambda|mu|xi|pi|rho|sigma|tau|(?:var)?phi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Sigma|Phi|Psi|Omega)"
                 r"(?![A-Za-z])|(?:text|math|bar|dot|ddot|begin)[a-z]*\{)[^\s<>]*")  # by name: a path (data\raw) and a search pattern (\bcat) have backslashes too
FOLLOWS = re.compile(r"\b(fit\w*|model\w*|predict\w*|simulat\w*|regress\w*|estimat\w*|approximat\w*|trend|learned)\b", re.I)  # a line that should pass through the dots
LIMIT = re.compile(r"upper|lower|limit|bound|threshold|[+\u00b1]", re.I)  # and one that should not
LATER = re.compile(r"forecast|future|extrapolat|beyond", re.I)
GROUPS = re.compile(r"(^|_)(label|class|group|kind|type|species|category|cluster|target|split|set)(es|s)?($|_)", re.I)  # a column that says what a point is
KEPT = re.compile(r"\b(pinned|kept|saved|previous|earlier)\b", re.I)  # equal to the new run until something is changed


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


def _marks(plot, renderer) -> tuple[np.ndarray, np.ndarray]:
    """For each row: has it a place, and can that place be shown (0 has none on a log axis)?"""
    glyph, source = renderer.glyph, renderer.data_source
    rows = max((len(column) for column in source.data.values()), default=1)
    there, can = np.ones(rows, dtype=bool), np.ones(rows, dtype=bool)
    for scale, names in zip(_scales(plot, renderer), (("x", "left", "right", "x0", "x1"), ("y", "top", "bottom", "y1", "y2", "y0"))):
        for name in names:
            spec = _spec(glyph, name)
            values = None if spec is None else _values(renderer, spec) if isinstance(spec, Field) else np.full(rows, spec) if isinstance(spec, (int, float)) else None
            if values is not None and len(values) == rows:
                there &= np.isfinite(values)
                can &= (values > 0) | (not isinstance(scale, LogScale))
    return there, there & can


def _quoted(names) -> str:
    return ", ".join(repr(name) for name in sorted(names)[:4])


def _miscoloured(renderer) -> str:
    """Why marks of a renderer do not get the colour they should have: not drawn, or grey. `1` in the data and `+1` in the colours left a whole
    class of a live module grey (2026-12-29); a category that is only absent, or one left grey while all the others are there, is quiet."""
    for name in ("fill_color", "line_color"):
        spec = _spec(renderer.glyph, name)
        column = list(renderer.data_source.data.get(spec.field, []))[:200] if isinstance(spec, Field) else []  # none for a colour given by its name; (r, g, b) is one too
        if column and spec.transform is Unspecified and all(isinstance(value, str) and not CSS_COLOUR.match(value) and value.lower() not in named.__all__ for value in column):
            return f"its colour column '{spec.field}' holds words that are no colours, such as {column[0]!r}"
        if column and isinstance(spec.transform, CategoricalColorMapper) and all(isinstance(value, Real) for value in column) and all(isinstance(f, str) for f in spec.transform.factors):
            return f"all of it is grey: the column '{spec.field}' holds numbers and the named categories are texts: make the column texts too"
        if column and isinstance(spec.transform, CategoricalColorMapper) and (strange := {str(value) for value in column} - set(factors := list(map(str, spec.transform.factors)))) and set(factors) - {str(value) for value in column}:
            return (f"those with {_quoted(strange)} in the column '{spec.field}' are grey: the named categories are {_quoted(factors)}, and {_quoted(set(factors) - {str(value) for value in column})} "
                    "is in no row: write both the same way")
    return ""


def _saturated(renderer) -> str:
    """Numbers beyond both ends of a colour scale all get its last colour: a live confusion matrix with a scale from 0 to 1 showed 16 and 1778 people alike (2026-12-29)."""
    for name in ("fill_color", "line_color"):
        spec = _spec(renderer.glyph, name)
        scale = spec.transform if isinstance(spec, Field) else None
        values = _values(renderer, spec) if type(scale) is LinearColorMapper and isinstance(scale.low, Real) and isinstance(scale.high, Real) else None
        if values is not None and len(kinds := np.unique(values[np.isfinite(values)])) > 2 and max((kinds > scale.high).sum(), (kinds < scale.low).sum()) > len(kinds) / 2:
            return f"most values of its colour column '{spec.field}' ({kinds.min():.4g} to {kinds.max():.4g}) lie outside the colour scale ({scale.low:.4g} to {scale.high:.4g}) and get one colour: take low and high from the data"
    return ""


def _nested(renderer) -> str:
    """Bokeh draws nothing, and says nothing, for a line whose places are lists. A live module had a boundary and two margins that nobody could see (2026-12-29)."""
    several = isinstance(renderer.glyph, MultiLine)
    if not several and not isinstance(renderer.glyph, (Line, Step, Scatter, Circle)):
        return ""
    for name in ("xs", "ys") if several else ("x", "y"):
        spec = _spec(renderer.glyph, name)
        cells = list(renderer.data_source.data.get(spec.field, []))[:200] if isinstance(spec, Field) else []
        lists = [isinstance(cell, (list, tuple, np.ndarray)) and all(isinstance(value, Real) for value in cell) for cell in cells]  # ("2025", "May") is one place on an axis of names
        if cells and any(lists) and not several:
            return f"its column '{spec.field}' holds lists, and it takes one number for each point: draw separate pieces with `multi_line`"
        if cells and several and not any(lists):
            return f"its column '{spec.field}' holds numbers, and `multi_line` takes a list for each line: use `line` for one line"
    return ""


def _draws(plot, renderer) -> bool:
    """At least one mark of this renderer can be seen: it has a row, a place on both axes and a colour."""
    if not hasattr(getattr(renderer, "data_source", None), "data"):
        return True  # a map, a network, a file the browser reads
    return bool(_marks(plot, renderer)[1].any()) and "no colours" not in _miscoloured(renderer) and not _nested(renderer)


def _lost(plot, renderer, drawn) -> str:
    """Why a series that has values shows none of them. One of missing values only is a result that is not there yet."""
    if nested := _nested(renderer):
        return nested
    there, can = _marks(plot, renderer)
    if there.any() and not can.any():
        return "it is, or starts, at 0 or below, which has no place on a log axis: give it values above 0, or the plot a linear axis"
    if isinstance(renderer.glyph, Line) and can.sum() > 2 and not (can[1:] & can[:-1]).any() and not any(r is not renderer and r.data_source is renderer.data_source for r in drawn):
        return "every point stands between values that cannot be shown, and a line joins neighbours only: give it the points that can be shown"
    return _miscoloured(renderer) or _saturated(renderer)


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


def _curve(renderer) -> tuple[np.ndarray, np.ndarray] | None:
    """The points of a line or of dots that have both numbers."""
    x, y = (_values(renderer, _spec(renderer.glyph, name)) for name in ("x", "y"))
    if x is None or y is None or len(x) != len(y):
        return None
    there = np.isfinite(x) & np.isfinite(y)
    return x[there], y[there]


def _compared(plot, drawn, names):
    """(kind, what) for what a learner compares in one plot and may not be able to: only somebody who sees the picture can say whether it is meant."""
    curves = [(r, names.get(r.id) or str(getattr(r.glyph, "y", "")), c) for r in drawn if isinstance(r.glyph, (Line, Step, Scatter)) and (c := _curve(r)) and len(c[0]) > 2]
    lines, dots = ([c for c in curves if isinstance(c[0].glyph, kinds)][:30] for kinds in ((Line, Step), Scatter))  # each is compared with each
    for at, (r, name, (x, y)) in enumerate(lines):
        for upper, other_name, (u, v) in lines[at + 1:]:
            if (np.array_equal(x, u) and np.abs(y - v).max() <= .003 * (np.ptp([y, v]) or 1) and r.y_range_name == upper.y_range_name
                    and not KEPT.search(name + ' ' + other_name) and not upper.glyph.line_dash and r.glyph.line_width < 2 * upper.glyph.line_width):  # a dashed or thinner one leaves the lower to be seen
                yield "hidden", f"'{name}' and '{other_name}'"
        beside = [(u, v) for points, _name, (u, v) in dots if len(u) > 5 and points.y_range_name == r.y_range_name]
        x, y = (x[::-1], y[::-1]) if x[0] > x[-1] else (x, y)
        if not beside or (np.diff(x) < 0).any() or not np.ptp(x):  # an orbit, a loop or an upright line has no height for each x
            continue
        shared = [(u >= x[0]) & (u <= x[-1]) for u, _v in beside]
        if not any(inside.any() for inside in shared) and not LATER.search(name):
            yield "apart", f"'{name}'"
        far = [np.sqrt(np.mean((v[i] - np.interp(u[i], x, y)) ** 2)) / np.std(v[i]) for (u, v), i in zip(beside, shared) if i.sum() > 5 and np.ptp(v[i]) > 0]  # marks along an axis are no data
        if far and min(far) > 1.2 and FOLLOWS.search(name.replace("_", " ")) and not LIMIT.search(name):
            yield "misses", f"'{name}'"
    if dots and lines and not isinstance(plot.x_scale, CategoricalScale):
        place = np.log10 if isinstance(plot.x_scale, LogScale) else np.asarray
        ends = lambda curves: [f(place(x[x > 0] if place is np.log10 else x)) for f in (np.min, np.max) for x in [np.concatenate([c[2][0] for c in curves])]]
        (low, high), (left, right) = ends(dots), ends([*dots, *lines])
        fixed = _bounds(plot.x_range)
        if (high - low) < .15 * (right - left) and (fixed is None or not np.isfinite(fixed).all()):
            yield "crowded", f"'{dots[0][1]}' beside '{lines[0][1]}'"
        fits = [c for c in lines if FOLLOWS.search(c[1].replace("_", " ")) and not LIMIT.search(c[1]) and (np.diff(c[2][0]) >= 0).all()]
        for _r, name, (x, _y) in dots if fits else []:
            beyond = ((x < min(c[2][0][0] for c in fits)) | (x > max(c[2][0][-1] for c in fits))).mean()
            if .2 < beyond < 1 and not HELD_BACK.search(name):
                yield "ends", f"'{fits[0][1]}' and {beyond:.0%} of '{name}'"
    for r, name, _dots in dots:
        if isinstance(getattr(r.view, "filter", None), AllIndices) and not any(isinstance(spec := _spec(r.glyph, look), Field) and spec.field in r.data_source.data for look in ("fill_color", "line_color", "marker", "size", "fill_alpha")):
            for column, cells in r.data_source.data.items():
                if GROUPS.search(str(column)) and 2 <= len(kinds := {str(cell) for cell in list(cells)[:5000]}) <= 8 and len(cells) >= 3 * len(kinds):
                    yield "groups", f"'{name}' has {len(kinds)} kinds in its column '{column}'"
    words = lambda name: set(name.lower().split())
    for r, name, _line in lines:
        for points, other_name, _dots in dots:
            if (names.get(r.id) and names.get(points.id) and not words(name) & words(other_name)  # "Hare data" and "Hare model" belong together
                    and (a := _look(r)) and (b := _look(points)) and np.linalg.norm(a[2] - b[2]) < SAME_COLOUR):
                yield "one colour", f"'{name}' and '{other_name}'"
    if isinstance(plot.y_scale, LogScale):
        return
    low, high = _bounds(plot.y_range) or (-np.inf, np.inf)  # what a fixed range cuts off flattens nothing
    seen = [(r, name, y[(y >= low) & (y <= high)]) for r, name, (_x, y) in curves if r.y_range_name == "default"]
    seen = [(r, name, y) for r, name, y in seen if len(y) > 5 and np.ptp(y) > 1e-9 * max(1, np.abs(y).max())]  # a level line has no size
    sizes = [(np.abs(y).max(), np.ptp(y), name) for _r, name, y in seen]
    if sizes and (large := max(sizes, key=lambda size: size[1]))[1] > 50 * min(sizes)[0]:  # 1000 with small changes, a total energy, stands where it should
        yield "squeezed", f"'{min(sizes)[2]}' beside '{large[2]}'"
    for r, name, y in seen:  # a peak in a line is what the plot is about
        low, high = np.percentile(y, [2, 98])
        if isinstance(r.glyph, Scatter) and high > low and np.ptp(y) > 30 * (high - low):
            yield "squeezed", f"most values of '{name}' from {low:.3g} to {high:.3g}, a few from {y.min():.3g} to {y.max():.3g}"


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
        self.lost, self.drew, self.cells, self.typed = {}, set(), {}, {}  # series that show nothing, those that did once; tables and texts that read badly
        self.joined = {}  # texts in which one formula runs into the next
        self.compared = {}  # tab: [(kind, place)] as its last button left it

    def _in(self, tab, name, more="") -> str:
        return " ".join(f"'{name}' in the tab '{tab}'{f' ({self.files[tab]})' if tab in self.files else ''}{more}".split())

    # -- while the load check walks --------------------------------------------

    def look(self, tab, layout, pressed=False) -> None:
        """Note what the plots and tables of a tab show now; `pressed`: after one of its buttons."""
        plots, tables, texts = self.fill(tab, layout)
        self.compared[tab] = []
        said = [(text.text, f"a text of the tab '{tab}'") for text in texts]
        for text, place in said:
            parts = str(text).split("$$")  # every second part is a formula of its own
            if any(not part.strip() for part in parts[2:-1:2]) or re.search(r"\\\]\s*\\\[|\\\)\s*\\\(", str(text)):
                self.joined.setdefault(place, f"{' '.join(str(text).split())[:80]} in {place}")
        said += [(axis.axis_label, f"an axis title of {self._in(tab, self.names[plot.id])}") for plot in plots for _side, axis, _of in _sides(plot)]
        for text, place in said:
            if isinstance(text, str) and (typed := TEX.search(TYPESET.sub(" ", text))):
                self.typed.setdefault((place, typed.group()), f"{typed.group()[:60]} in {place}")
        for table in tables:
            try:
                self._cells(tab, table)
            except Exception:  # an unusual table: left alone
                continue
        titled = {of.id for plot in plots for _side, axis, of in _sides(plot) if _titled(axis)}  # a plot above another may leave the shared title to it
        for plot in plots:
            drawn = [r for r in plot.renderers if isinstance(r, GlyphRenderer) and r.visible and hasattr(r.data_source, "data")]
            try:
                if plot.id in self.shown:  # an empty one may get its titles with its data
                    self._axes(tab, plot, drawn, titled)
                drawn = [r for r in drawn if any(len(column) for column in r.data_source.data.values())]
                self._ranges(tab, plot, drawn, layout)
                names = {r.id: str(getattr(item.label, "value", None) or "").split(" (")[0] for legend in plot.legend for item in legend.items if item.visible for r in item.renderers}
                self._colours(tab, plot, drawn, names)
                self._series(tab, plot, drawn, names)
                self.compared[tab] += [(kind, f"{what} in {self._in(tab, self.names[plot.id])}") for kind, what in _compared(plot, drawn, names)]
                if pressed:
                    self._flat(tab, plot, drawn)
            except Exception:  # an unusual plot: left alone
                continue

    def fill(self, tab, layout) -> list:
        """Only what is empty: a plot that showed something once, whatever was set or pressed, is not. Returns the plots, tables and texts that are shown."""
        every = sorted(layout.references(), key=_age)  # once: walking through a tab's models takes a hundredth of a second
        hidden = {part.id for box in every if isinstance(box, LayoutDOM) and not box.visible for part in box.select({"type": LayoutDOM})}
        plots, tables, texts = ([part for part in every if isinstance(part, kind) and part.visible and part.id not in hidden] for kind in (Plot, DataTable, (Div, Paragraph)))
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
        return plots, tables, [text for text in texts if not isinstance(text, PreText)]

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

    def _series(self, tab, plot, drawn, names) -> None:
        """One series that vanished beside others: the plot is not empty, and nobody misses it."""
        for at, r in enumerate(drawn):
            name = names.get(r.id) or str(getattr(r.glyph, "y", "") or type(r.glyph).__name__)
            key = tab, self.names[plot.id], name, "" if r.id in names else at  # several lines without a name all read a column "y"
            if why := _lost(plot, r, drawn):
                self.lost.setdefault(key, f"'{name}' in {self._in(tab, self.names[plot.id])}, because {why}")
            else:
                self.drew.add(key)
        for bar in [part for part in plot.center if isinstance(part, (Whisker, Band)) and part.visible and part.dimension == "height" and isinstance(plot.y_scale, LogScale)]:
            low = _values(SimpleNamespace(data_source=bar.source), _spec(bar, "lower"))
            if low is not None and low.ndim and (low <= 0).any():
                self.lost.setdefault((tab, self.names[plot.id], bar.id), f"{int((low <= 0).sum())} of {len(low)} {'error bars' if isinstance(bar, Whisker) else 'places of a band'} in {self._in(tab, self.names[plot.id])}, because they "
                                     "reach 0 or below on a log axis: end them above 0")

    def _cells(self, tab, table) -> None:
        where = self._in(tab, ", ".join(str(c.title or c.field) for c in table.columns)[:60])
        for column in table.columns:
            title, values = str(column.title or column.field), list(table.source.data.get(column.field, []))[:200]
            typed = next((value for value in (title, *values) if isinstance(value, str) and TEX.search(value)), None)
            if typed:
                self.typed.setdefault((where, title), f"{typed[:60]} in the table {where}, where no formula is set: write it in plain characters")
            if title.strip() == "#" == table.index_header and table.index_position is not None:
                self.cells.setdefault((where, "#"), f"{where}: two columns '#', its own and Bokeh's row numbers (`index_position=None` leaves those out)")
            if type(column.formatter) is not StringFormatter:
                continue
            if any(value is None for value in values) and getattr(column.formatter, "null_format", "(null)") == "(null)":
                self.cells.setdefault((where, title), f"{where}: '(null)' in the column '{title}' (write what a missing value means there)")
            raw = [value for value in (float(value) for value in values if isinstance(value, Real)) if np.isfinite(value) and value % 1 and float(f"{value:.9g}") != value]
            if raw:  # a long whole number is a count or an id
                least = min(raw, key=abs)
                form = 'NumberFormatter(format="0.000")' if abs(least) >= .001 else "ScientificFormatter(precision=3)"
                self.cells.setdefault((where, title), f"{where}: {least!r} in the column '{title}' (`formatter={form}`)")

    def _colours(self, tab, plot, drawn, names) -> None:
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

    def _undrawn(self, waits) -> list[str]:
        """Zeros may stand for a result that only the learner can bring; a wrong colour stays wrong."""
        return [place for key, place in list(self.lost.items())
                if key not in self.drew and key[0] in self.pressed and ("log axis" in place and (key[0] in self.waits or key[0] in self.told)) == waits]

    def faults(self) -> list[tuple[str, list[str]]]:
        """Facts about Bokeh or about the default settings: for each kind what to do, with its places, and each place as a sentence of its own."""
        kinds = (
            (self._empty("plot", False), "Only axes, no data: {}", "These plots show only their axes after every button of their tab was pressed with the default settings: {}. "
             "Give each a default that has a result, or draw the data alone; on a log axis nothing at 0 or below is drawn, and a colour column holds CSS colours."),
            (self._empty("table", False), "A table without rows: {}", "These tables show only their headers after every button of their tab was pressed with the default settings: {}. "
             "Choose defaults that give at least one row, or leave the table out while it has none (`visible=False`)."),
            (self._undrawn(False), "Not drawn as meant: {}", "These parts of a plot have values and are not drawn as meant: {}."),
            (self.cells.values(), "A table that is hard to read: {}", "These tables are hard to read: {}."),
            (self.typed.values(), "A formula shown as typed: {}", "The learner reads these formulas as typed: {}. In a text or an axis title put the whole formula between \\( and \\); a single $ marks nothing there."),
            (self.joined.values(), "Two formulas run together: {}", "In these texts one formula stands right after another, and the learner reads them as one: {}. Give each a paragraph of its own (`<p>$$...$$</p>`) or words between them."),
            (self.outside.values(), "Data points outside the plot: {}", "A fixed axis range hides data: {}. Let the range follow the data (no `x_range`, `y_range`, `start` or `end`), or make it wide enough."),
            (self.alike.values(), "Two series that look the same: {}", "Two series of one plot look the same: {}. Give each a colour of its own, or another dash or marker."),
            (self.untitled.values(), "No axis title: {}", "These axes have no title: {}. Name the quantity and its unit: `figure(x_axis_label=\"time (s)\", y_axis_label=\"height (m)\")`."))
        return [("- " + text.format(_listed(places)), [short.format(place) for place in places[:SHOWN]]) for found, short, text in kinds if (places := _once(found))]

    def questions(self) -> list[str]:
        flat = [place for id_, place in list(self.flat.items()) if id_ not in self.moves]
        compared = lambda kind: [place for places in list(self.compared.values()) for its, place in list(places) if its == kind]
        kinds = ((self._empty("plot", True) + self._empty("table", True), "Still empty after the buttons of their tab: {}. Does the learner see what to do there?"),
                 (self._undrawn(True), "Not drawn after the buttons of their tab: {}. Does it come with something the learner does?"),
                 (flat, "Every line is flat with the default settings: {}. Is that the lesson, or do the defaults show nothing?"),
                 (self.cut.values(), "A fixed axis range leaves something out: {}. Does the learner still see what matters?"),
                 (compared("hidden"), "One line lies on another and hides it: {}. If they are equal on purpose, is the upper one dashed; if not, do the defaults show the difference?"),
                 (compared("apart"), "A line covers none of the x values of the dots beside it: {}. Is it a forecast, or should it be computed for the same times or settings as the data?"),
                 (compared("misses"), "A line is far from the dots beside it: {}. Is it meant to follow them, and is a bad fit the lesson?"),
                 (compared("one colour"), "A line and dots with different names have nearly one colour: {}. Can the learner tell them apart, or do they belong together?"),
                 (compared("crowded"), "The dots fill only a small part of the axis, because a line goes on far beyond them: {}. Can the learner see the dots, or should the line end near them?"),
                 (compared("ends"), "A fitted line ends before the dots do: {}. Should it reach them all, so that the learner can compare?"),
                 (compared("groups"), "Dots of different groups look the same: {}. Does the learner have to tell the groups apart (a colour or marker for each)?"),
                 (compared("squeezed"), "Something much larger flattens the rest of the plot: {}. Can the learner still read what matters?"))
        return [text.format(_listed(places)) for found, text in kinds if (places := _once(found))]
