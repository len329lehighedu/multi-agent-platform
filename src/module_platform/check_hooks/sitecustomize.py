"""Loaded only while the platform runs a module's checks (it is put first on PYTHONPATH; it never goes into a module).

A button handler that catches its own exception and shows it in a status Div leaves a test with nothing but
"unexpectedly None": the real error is hidden in the page. This prints a status text set while an exception is being
handled (with its traceback), or one that names an error, to stderr, so the test output the Builder repairs from has it.
Ordinary notes ("a large Km error means ...") are not printed. Bokeh's warning about plot columns of different lengths
names no file, so this adds the line of the module that set them and the test that was running.
"""

import faulthandler
import os
import re
import sys
import traceback
import warnings

faulthandler.enable()  # a crash inside a compiled library says in which line of the module it happened
# Shortly before the platform's time limit, print where every thread is, so a suite that times out says which line
# the time went to (an ODE refit inside a bootstrap loop), not only which test was running.
if os.environ.get("FOUNDRY_STACK_AFTER", "").isdigit():
    faulthandler.dump_traceback_later(int(os.environ["FOUNDRY_STACK_AFTER"]), file=sys.stderr)

_ERROR = re.compile("&#9888;|⚠|[Tt]raceback|[Ee]xception|\\b\\w+Error\\b")
_shown: set = set()


def _patch():
    try:
        from bokeh.models import Div
    except Exception:
        return
    original = Div.__setattr__

    def __setattr__(self, name, value):
        handling = sys.exc_info()[0] is not None
        if (name == "text" and isinstance(value, str) and value not in _shown and len(_shown) < 30
                and (handling or _ERROR.search(value))):
            _shown.add(value)
            plain = re.sub(r"<[^>]+>", "", value).replace("&#9888;", "!").strip()
            print(f"\n[platform check hook] the app showed this error in a status text: {plain[:300]}", file=sys.stderr)
            if handling:
                traceback.print_exc(limit=-4, file=sys.stderr)
        original(self, name, value)

    Div.__setattr__ = __setattr__


_LIBRARY = re.compile(r"site-packages|/lib/python|\\Lib\\|check_hooks|^<")
_show_warning = warnings.showwarning


def _showwarning(message, category, filename, lineno, file=None, line=None):
    _show_warning(message, category, filename, lineno, file, line)
    text = str(message)
    if "columns must be of the same length" in text:
        own = [f for f in traceback.extract_stack() if not _LIBRARY.search(f.filename)]
        test = getattr(sys.modules.get("foundry_run_tests"), "now", None)
        place = "/".join(own[-1].filename.replace("\\", "/").split("/")[-2:]) if own else ""
        print("[platform uneven columns] " + text.split("Current lengths:")[-1].strip()
              + (f", set at {place}:{own[-1].lineno} in {own[-1].name}: `{own[-1].line}`" if own else "")
              + (f", while {test['name']} ({test['where']}) ran" if test else ""), file=sys.stderr)


warnings.showwarning = _showwarning
_patch()
