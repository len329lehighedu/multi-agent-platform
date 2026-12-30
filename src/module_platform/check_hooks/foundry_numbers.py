"""Writes down the numbers a module's plots draw with its default settings: after opening each tab, and after pressing its first button.

Used only while the platform compares a module before and after a fix for its look (see check_results.drawn_numbers); it
never goes into one. Arguments: the module's folder, its entry file, the file to write.

One JSON object: {"tab, when it was read": [{"title": of a plot, "series": [[name, {"x": [numbers, sorted], ...}], ...]}, ...]}.
"""

import json
import os
import re
import sys
import threading
import time
from pathlib import Path

SECONDS = 10  # of pressing buttons
KEPT = 1000  # numbers of one column
PLACES = ("x", "y", "x0", "y0", "x1", "y1", "cx", "cy", "xs", "ys", "left", "right", "top", "bottom", "lower", "upper", "base", "width", "height", "start_angle",
          "end_angle", "radius", "image", "dw", "dh")
NOT_PRESSED = re.compile(r"reset|clear|delete|remove|download|export|save|upload|undo", re.I)


def numbers(values):
    import numpy as np
    try:
        if len(values) and not np.isscalar(values[0]):  # lines or images: one after another
            values = np.concatenate([np.ravel(np.asarray(v, dtype=float)) for v in values])
        found = np.sort(np.ravel(np.asarray(values, dtype=float)))
    except (TypeError, ValueError, OverflowError):
        return None  # names or dates
    found = found[np.isfinite(found)]
    if len(found) > KEPT:
        found = found[np.linspace(0, len(found) - 1, KEPT).astype(int)]
    return [float(v) for v in found]


def columns(model, source):
    from bokeh.core.property.vectorization import Field, Value
    found = {}
    for name in PLACES:
        if name not in model.properties():
            continue
        value = getattr(model, name)
        if isinstance(value, dict):
            value = Field(value["field"]) if "field" in value else Value(value.get("value"))
        if isinstance(value, Value):
            value = value.value
        if isinstance(value, Field):
            value = getattr(source, "data", {}).get(value.field)
        elif isinstance(value, str) and source is not None:
            value = getattr(source, "data", {}).get(value)
        elif isinstance(value, (int, float)) and not isinstance(value, bool) and name not in ("width", "height", "radius"):  # a size of the look
            value = [value]
        else:
            continue
        values = numbers(value) if value is not None else None
        if values is not None:
            found[name] = values
    return found


def plots_of(box):
    from bokeh.models import BoxAnnotation, GlyphRenderer, Legend, Plot, Slope, Span
    found = []
    for plot in box.select({"type": Plot}):
        labels = {r.id: str(getattr(item.label, "value", None) or getattr(item.label, "field", None) or item.label)
                  for legend in plot.select({"type": Legend}) for item in legend.items for r in item.renderers}
        series = []
        for part in [*plot.renderers, *(p for side in ("center", "above", "below", "left", "right") for p in getattr(plot, side))]:
            if isinstance(part, GlyphRenderer) and hasattr(part.glyph, "text"):
                continue  # words in the plot: a fix may move them out of the way
            if isinstance(part, GlyphRenderer):
                series.append([labels.get(part.id) or part.name or type(part.glyph).__name__, columns(part.glyph, part.data_source)])
            elif isinstance(part, Span):
                series.append([part.name or f"{part.dimension} line", {"location": numbers([part.location])}])
            elif isinstance(part, Slope):
                series.append([part.name or "Slope", {k: numbers([v]) for k, v in (("gradient", part.gradient), ("y_intercept", part.y_intercept)) if v is not None}])
            elif isinstance(part, BoxAnnotation):
                series.append([part.name or "BoxAnnotation", {k: numbers([getattr(part, k)]) for k in ("left", "right", "top", "bottom") if isinstance(getattr(part, k), (int, float))}])
            elif getattr(part, "source", None) is not None and hasattr(part, "lower"):  # a band or whiskers
                series.append([part.name or type(part).__name__, columns(part, part.source)])
        found.append({"title": getattr(plot.title, "text", "") or "", "series": [[name, {k: v for k, v in data.items() if v is not None}] for name, data in series]})
    return found


def main():
    module, entry, target = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
    from bokeh.application import Application
    from bokeh.application.handlers.directory import DirectoryHandler
    from bokeh.application.handlers.script import ScriptHandler
    from bokeh.events import ButtonClick
    from bokeh.models import Button, Tabs
    handler = DirectoryHandler(filename=str(module)) if entry == "main.py" else ScriptHandler(filename=str(module / entry))
    doc = Application(handler).create_document()
    if handler.failed:
        sys.exit(1)
    found = {}

    def leave():  # what was read so far: a button that computes for long is not waited for
        target.write_text(json.dumps(found), encoding="utf-8")
        os._exit(0)

    watch = threading.Timer(SECONDS, leave)
    watch.daemon = True
    watch.start()
    tabs = max(doc.select({"type": Tabs}), key=lambda t: len(t.tabs), default=None)
    panels = [(panel.title, panel.child) for panel in tabs.tabs] if tabs else [("the app", root) for root in doc.roots]
    for at, (title, box) in enumerate(panels):
        try:
            if tabs:
                tabs.set_from_json("active", at)
            found = {**found, f"{title}, as it opens": plots_of(box)}  # a new one each time: the watch may be writing the last
        except Exception:  # such a fault is another check's to report
            continue
    began = time.monotonic()
    for at, (title, box) in enumerate(panels):
        button = next((b for b in box.select({"type": Button}) if not b.disabled and b._event_callbacks.get("button_click") and not NOT_PRESSED.search(b.label)), None)
        if button is None or time.monotonic() - began > SECONDS / 2:
            continue
        try:
            if tabs:
                tabs.set_from_json("active", at)
            button._trigger_event(ButtonClick(button))
            read = plots_of(box)
        except Exception:
            continue
        found = {**found, f"{title}, after '{button.label}'": read}
    leave()
