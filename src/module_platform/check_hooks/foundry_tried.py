"""What a module's controls do, tried while layout.APP_LOAD_CHECK walks through its tabs: how each kind of control is set, every choice of a
short list followed by the buttons (a run with three states could never be simulated, and only pressing "Simulate" told), and the module's
own data file given to its upload fields. Only an error is told. Runs in the module's own process, like the other check hooks.
"""

from __future__ import annotations  # the module may run on an older Python

import base64
import re
import time
from pathlib import Path

from bokeh.events import ButtonClick
from bokeh.models import Button, Checkbox, CheckboxButtonGroup, CheckboxGroup, FileInput, RadioButtonGroup, RadioGroup, RangeSlider, Select, Slider, Spinner, Switch, Widget
from foundry_drawn import in_order
import sitecustomize as hook

LISTS = (Select, RadioButtonGroup, RadioGroup)
KINDS = (Checkbox, CheckboxButtonGroup, CheckboxGroup, RadioButtonGroup, RadioGroup, RangeSlider, Select, Slider, Spinner, Switch)
CHOICES = 8  # a longer list is one of columns or elements, not of cases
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


class Tried:
    def __init__(self, doc, tabs, places, hidden, tell, mistakes):
        self.doc, self.tabs, self.places, self.hidden = doc, tabs, places, hidden  # places: the tabs, then what is on the page beside them
        self.tell, self.mistakes = tell, mistakes  # an error; what a status text hides
        self.after = ""  # what was done last, for the message

    def _go(self, at) -> None:
        if at < len(self.places) - 1:
            self.tabs.set_from_json("active", at)

    def _in(self, at) -> str:
        return f" in the tab '{self.places[at].title}'" if at < len(self.places) - 1 else ""

    def _act(self, at, everywhere=True):
        """Press the buttons of a place, then open the other tabs, as a learner would; `everywhere`: and press theirs."""
        self.after = ""
        self._go(at)
        for to in [at, *(to for to in range(len(self.places)) if to != at)]:
            if to != at and self._in(to):
                self.after = f", then the tab '{self.places[to].title}' opened"
                self._go(to)
                yield
            for button in in_order(self.places[to].child, Button) if to == at or everywhere else ():
                if not button.disabled and button.id not in self.hidden and button._event_callbacks.get("button_click") and not undoes(button):
                    self.after = f", then '{button.label}'{self._in(to) if to != at else ''} pressed"
                    button._trigger_event(ButtonClick(button))
                    yield
        self._go(at)

    def each(self, seconds) -> None:
        """Every control once more, each choice of a short list, and after it the buttons beside it; then all again with the buttons of the other tabs."""
        began, every = time.monotonic(), controls(self.doc)
        inside = [{w.id for w in place.child.select({"type": Widget})} for place in self.places]
        usable = sorted((one for one in every if not one[0].disabled and one[0].id not in self.hidden), key=lambda one: not isinstance(one[0], LISTS))
        for everywhere in (False, True):
            for w, name, _was in usable:
                try:
                    at = next(at for at, ids in enumerate(inside) if w.id in ids)
                    values = others(w) if isinstance(w, LISTS) else [other(w)]
                except Exception:  # an unusual widget, or one that is gone: left alone
                    continue
                for value in values if len(values) < CHOICES else values[:1]:
                    if time.monotonic() - began > seconds:
                        return
                    if value is None:
                        continue
                    what, self.after = f"{type(w).__name__} '{label(w)}' set to {value!r}", ""
                    try:
                        set_to(w, name, value)
                        self.mistakes(what)
                        for _ in self._act(at, everywhere):
                            self.mistakes(what + self.after)
                    except Exception as error:
                        self.tell(what + self.after, error)
                    put_back(every)
                    self.mistakes(what + " and back")

    def upload(self, module) -> None:
        """The module's own data file as the learner's upload, then the buttons of that tab and the other tabs. Last, because it cannot be taken back."""
        files = [path for path in sorted((Path(module) / "data").rglob("*")) if path.suffix.lower() in (".csv", ".tsv", ".txt", ".json")
                 and path.stat().st_size < UPLOAD_BYTES and not path.stem.lower().startswith("readme")]
        for at, place in enumerate(self.places):
            for w in in_order(place.child, FileInput):
                accepts = (w.accept if isinstance(w.accept, str) else ",".join(w.accept)).lower() or ".csv"  # ".csv" or "text/csv"
                fitting = [path for path in files if path.suffix.lower()[1:] in accepts]
                if len(fitting) != 1 or w.disabled or w.id in self.hidden:  # of several, one may be meant for something else
                    continue
                file, self.after = fitting[0], ""
                what = f"The module's own {file.relative_to(module).as_posix()} uploaded with '{label(w)}'{self._in(at)} (a browser sends `value` first, then `filename`)"
                try:
                    self._go(at)
                    for name, value in (("value", base64.b64encode(file.read_bytes()).decode()), ("filename", file.name), ("mime_type", "text/csv")):
                        w.set_from_json(name, [value] if w.multiple else value)
                    hook.caught[:] = [one for one in hook.caught if one[0] != "KeyError"]  # "This file has no column 'price'." is an answer
                    self.mistakes(what)
                    for _ in self._act(at):
                        self.mistakes(what + self.after)
                except Exception as error:
                    self.tell(what + self.after, error)
