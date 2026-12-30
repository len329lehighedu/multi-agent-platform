"""What a module's controls do, tried while layout.APP_LOAD_CHECK walks through its tabs: how each kind of control is set, every choice of a
list followed by the buttons of its tab (a run with three states could never be simulated, and only pressing "Simulate" told), and the
module's own data file given to its upload fields.

An error is a fault. A control that changes nothing on the page is a question: it may act at another time, or on another case.
Runs in the module's own process, like the other check hooks.
"""

from __future__ import annotations  # the module may run on an older Python

import base64
import re
import time
from pathlib import Path

import numpy as np
from bokeh.events import ButtonClick
from bokeh.model import Model
from bokeh.models import (Annotation, Axis, Button, Checkbox, CheckboxButtonGroup, CheckboxGroup, ColumnDataSource, FileInput, Glyph, LegendItem, Plot, RadioButtonGroup,
                          RadioGroup, Range1d, RangeSlider, Renderer, Select, Slider, Spinner, Switch, Widget)
from bokeh.models.widgets.markups import Markup
from foundry_drawn import in_order

LISTS = (Select, RadioButtonGroup, RadioGroup)
KINDS = (Checkbox, CheckboxButtonGroup, CheckboxGroup, RadioButtonGroup, RadioGroup, RangeSlider, Select, Slider, Spinner, Switch)
CHOICES = 8  # a longer list is one of columns or elements, not of cases
SEEN = (ColumnDataSource, Markup, Renderer, Glyph, Annotation, Axis, Range1d, LegendItem, Widget, Plot)  # what a learner can see change
SECONDS_IN_TEXT = re.compile(r"\d+(\.\d+)?\s*(ms|s|seconds?)\b")
GUESS = re.compile(r"\b(guess|predict|prediction|answer)\b", re.I)  # compared with the result later
UPLOAD_BYTES = 2_000_000


def other(w):
    """One other valid value of a control, None when it has none."""
    if isinstance(w, (Slider, Spinner)):
        low = w.start if isinstance(w, Slider) else w.low
        high = w.end if isinstance(w, Slider) else w.high
        up, down = round(w.value + w.step, 10), round(w.value - w.step, 10)
        return up if high is None or up <= high else down if low is None or down >= low else None
    if isinstance(w, RangeSlider):
        low, high = w.value
        less, more = round(high - w.step, 10), round(high + w.step, 10)
        return (low, less) if less >= low else (low, more) if more <= w.end else None
    if isinstance(w, LISTS):
        return next(iter(others(w)), None)
    if isinstance(w, (CheckboxGroup, CheckboxButtonGroup)):
        return sorted({*w.active} ^ {0}) if w.labels else None
    return not w.active


def entries(w) -> list:
    if not isinstance(w, Select):
        return list(range(len(w.labels)))
    groups = w.options.values() if isinstance(w.options, dict) else [w.options]
    return [o if isinstance(o, str) else o[0] for group in groups for o in group]


def others(w) -> list:
    return [value for value in entries(w) if value != (w.value if isinstance(w, Select) else w.active)]


def set_to(w, name, value) -> None:
    w.set_from_json(name, value)  # the way a change arrives from the browser
    if isinstance(w, (Slider, RangeSlider)):
        w.set_from_json("value_throttled", value)  # the learner lets go of the handle


def label(w) -> str:
    return getattr(w, "title", "") or getattr(w, "label", "") or getattr(w, "name", "") or ", ".join(map(str, getattr(w, "labels", [])[:3])) or "without a title"


def controls(doc) -> list:
    """(control, the property that holds its value, the value) of each control that has one."""
    every = []
    for w in [w for kind in KINDS for w in in_order(doc, kind)]:
        name = "active" if hasattr(w, "active") else "value"
        try:
            every.append((w, name, getattr(w, name)))
        except Exception:  # it has no value yet
            pass
    return every


def put_back(every) -> None:
    """The app as it was: the control that was tried, and one that followed it, such as the list of columns left for y."""
    for w, name, was in every:
        try:
            if getattr(w, name) != was:
                set_to(w, name, was)
        except Exception:
            pass


def undoes(button) -> bool:
    return bool(re.search("reset|clear|delete|remove", str(button.label), re.I))


def _plain(value):
    """A value of a model as something that can be compared; another model counts by itself."""
    if isinstance(value, Model):
        return ""
    if isinstance(value, dict):
        return tuple((str(key), _plain(value[key])) for key in value)
    if isinstance(value, (list, tuple)):
        return tuple(map(_plain, value)) if value and isinstance(value[0], (Model, list, tuple, np.ndarray)) else repr(value)
    if hasattr(value, "__array__"):
        value = np.asarray(value)
        return repr(value.tolist()) if value.dtype == object else value.tobytes()
    return repr(value)


def _shown(doc, texts=True) -> list:
    """(id, fingerprint) of all a learner can see, in every tab."""
    return [(m.id, hash((type(m).__name__, SECONDS_IN_TEXT.sub("", m.text) if isinstance(m, Markup) else _plain(m.properties_with_values(include_defaults=False)))))
            for m in doc.models if isinstance(m, SEEN) and (texts or not isinstance(m, Markup))]


def _same(one, two, but=None) -> bool:
    """Without the ids, because a plot may be made anew; `but`: the control that was changed."""
    first, second = (sorted(mark for id_, mark in shown if but is None or id_ != but.id) for shown in (one, two))
    return first == second


class Tried:
    def __init__(self, doc, tabs, panels, hidden, tell, mistakes, working):
        self.doc, self.tabs, self.panels, self.hidden = doc, tabs, panels, hidden
        self.tell, self.mistakes, self.working = tell, mistakes, working  # an error; what a status text hides; the threads and timers there are now
        self.at_first = {w.id: entries(w) for w in doc.select({"type": Select})}
        self.after = ""  # what was done last, for the message
        self.settled = {}  # tab: what the page shows after its buttons with the default settings, None when that differs from one time to the next
        self.idle, self.stale = [], []

    def _act(self, at):
        """Press the buttons of a tab, then open the others, as a learner would."""
        self.after, self.since = "", self.working()
        if self.tabs:
            self.tabs.set_from_json("active", at)
        for button in in_order(self.panels[at].child, Button):
            if not button.disabled and button.id not in self.hidden and button._event_callbacks.get("button_click") and not undoes(button):
                self.after = f", then '{button.label}' pressed"
                button._trigger_event(ButtonClick(button))
                yield
        for to in [to for to in range(len(self.panels)) if to != at]:
            self.after = f", then the tab '{self.panels[to].title}' opened"
            self.tabs.set_from_json("active", to)
            yield
        if self.tabs:
            self.tabs.set_from_json("active", at)

    def _later(self) -> bool:
        """Whether a result is still to come after the last press, so that nothing can be compared."""
        return bool(self.working() - self.since)

    def _settled(self, at, slow):
        """Pressed twice: where a result counts the runs or is random, no difference can be blamed on a control."""
        if at not in self.settled:
            self.settled[at], shown, began = None, [], time.monotonic()
            try:
                for _ in range(2):
                    list(self._act(at))
                    shown.append(_shown(self.doc))
                    if time.monotonic() - began > slow or self._later():
                        return None
                self.settled[at] = shown[0] if _same(*shown) else None
            except Exception:  # told before, when the buttons were pressed
                pass
        return self.settled[at]

    def _where(self, w, at) -> str:
        return f"'{label(w)}'" + (f" in the tab '{self.panels[at].title}'" if self.tabs else "")

    def each(self, seconds, waits) -> None:
        """Every control once more, each choice of a short list, and after it the buttons of its tab. `waits`: tabs that first ask the learner for something."""
        began, every = time.monotonic(), controls(self.doc)
        inside = [{w.id for w in panel.child.select({"type": Widget})} for panel in self.panels]
        for w, name, old in sorted(every, key=lambda one: not isinstance(one[0], LISTS)):
            at = next((at for at, ids in enumerate(inside) if w.id in ids), None)
            if at is None or w.disabled or w.id in self.hidden:
                continue
            try:
                values = others(w) if isinstance(w, LISTS) else [other(w)]
            except Exception:  # an unusual widget: left alone
                continue
            values = values if len(values) < CHOICES else values[:1]
            settled = self._settled(at, seconds / 4)
            acts = settled is None or not values or None in values or self.panels[at].title in waits or bool(GUESS.search(label(w)))
            for value in [value for value in values if value is not None]:
                if time.monotonic() - began > seconds:
                    return
                what = f"{type(w).__name__} '{label(w)}' set to {value!r}"
                self.after = ""
                try:
                    before = None if acts else _shown(self.doc, texts=False)  # a status text may only say "press Run"
                    set_to(w, name, value)
                    acts = acts or not _same(before, _shown(self.doc, texts=False), but=w)
                    self.mistakes(what)
                    for _ in self._act(at):
                        self.mistakes(what + self.after)
                    acts = acts or self._later() or not _same(settled, _shown(self.doc), but=w)
                except Exception as error:
                    acts = True
                    self.tell(what + self.after, error)
                put_back(every)
            if not acts and self._idle(w, name, at, [one for one in every if one[0].id in inside[at] - self.hidden and not one[0].disabled], began + seconds):
                self.idle.append(self._where(w, at))

    def _idle(self, w, name, at, beside, until) -> bool:
        """Also at its far end, and with another setting of each control beside it: a frequency changes nothing at time 0."""
        old = getattr(w, name)
        far = (w.end if old != w.end else w.start) if isinstance(w, Slider) else other(w)
        for one, its, _was in beside:
            for value in others(one)[:CHOICES] if isinstance(one, LISTS) else [other(one)]:
                try:
                    shown = []
                    if one is not w and value is not None:
                        set_to(one, its, value)
                    for setting in (old, far):
                        set_to(w, name, setting)
                        list(self._act(at))
                        shown.append(_shown(self.doc))
                    if self._later() or time.monotonic() > until or not _same(*shown, but=w):
                        return False
                except Exception:  # told before, or a pair of settings that is not meant
                    return False
                finally:
                    put_back(beside)
        return True

    def runs(self) -> None:
        """A list that grew while the buttons were pressed holds results: another one must change a plot, its title or a table."""
        for at, panel in enumerate(self.panels):
            try:
                if self.tabs:
                    self.tabs.set_from_json("active", at)
            except Exception:  # told before, when the tabs were opened one after another
                continue
            for w in in_order(panel.child, Select):
                if entries(w) == self.at_first.get(w.id) or len(others(w)) < 2 or not w._callbacks.get("value") or w.id in self.hidden or not list(panel.child.select({"type": Plot})):
                    continue
                old, shown = w.value, _shown(self.doc, texts=False)
                try:
                    for value in others(w)[:CHOICES]:
                        set_to(w, "value", value)
                        if not _same(shown, _shown(self.doc, texts=False), but=w):
                            break
                    else:
                        self.stale.append(self._where(w, at))
                    set_to(w, "value", old)
                except Exception as error:
                    self.tell(f"Select '{label(w)}' set to {value!r}, after the buttons were pressed", error)
                self.mistakes(f"Select '{label(w)}' set to another entry, after the buttons were pressed")

    def upload(self, module) -> None:
        """The module's own data file as the learner's upload, then the buttons of that tab and the other tabs. Last, because it cannot be taken back."""
        files = [path for path in sorted((Path(module) / "data").rglob("*")) if path.suffix.lower() in (".csv", ".tsv", ".txt", ".json")
                 and path.stat().st_size < UPLOAD_BYTES and not path.stem.lower().startswith("readme")]
        for at, panel in enumerate(self.panels):
            for w in in_order(panel.child, FileInput):
                accepts = w.accept if isinstance(w.accept, str) else ",".join(w.accept)
                file = next((path for path in files if path.suffix.lower() == ".csv" and not accepts or path.suffix.lower() in accepts.lower()), None)
                if file is None or w.disabled or w.id in self.hidden:
                    continue
                self.after, what = "", f"The module's own {file.relative_to(module).as_posix()} uploaded with {self._where(w, at)}"
                try:
                    if self.tabs:
                        self.tabs.set_from_json("active", at)
                    for name, value in (("filename", file.name), ("mime_type", "text/csv"), ("value", base64.b64encode(file.read_bytes()).decode())):
                        w.set_from_json(name, [value] if w.multiple else value)
                    self.mistakes(what)
                    for _ in self._act(at):
                        self.mistakes(what + self.after)
                except Exception as error:
                    self.tell(what + self.after, error)

    def questions(self) -> list[str]:
        kinds = ((self.idle, "These controls changed nothing on the page, also after the buttons of their tab were pressed and the other tabs opened: {}. Does the learner "
                             "see when each one acts, or is it not connected?"),
                 (self.stale, "Another entry of these lists of results changed no plot, plot title or table: {}. Does the plot show the chosen result, and name it?"))
        return [text.format("; ".join(places[:CHOICES])) for places, text in kinds if places]
