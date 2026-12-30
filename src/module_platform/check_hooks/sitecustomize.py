"""Loaded only while the platform runs a module's checks (it is put first on PYTHONPATH; it never goes into a module).

A button handler that catches its own exception and shows it in a status Div leaves a test with nothing but
"unexpectedly None": the real error is hidden in the page. This prints a status text set while an exception is being
handled (with its traceback), or one that names an error, to stderr, so the test output the Builder repairs from has it.
Ordinary notes ("a large Km error means ...") are not printed. Bokeh's warning about plot columns of different lengths
names no file, so this adds the line of the module that set them and the test that was running.
The load check (layout.APP_LOAD_CHECK) reads `texts` and `caught`: a mistake in the code that only a status text tells is a fault too.
"""

import ast
import faulthandler
import linecache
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
# A mistake in the code. A ValueError is how a module answers wrong input, so it is none; Bokeh's error for a value that was never set is one.
MISTAKES = (KeyError, IndexError, TypeError, AttributeError, NameError)
# A text that tells the learner what to do: "Train a forest first.", "Choose an order before revealing."
ASKS = re.compile(r"\bfirst\b\s*(?:[.,;:!]|$|and\b|then\b)|(?:^|[.!?]\s+)(?:please\s+)?(?:choose|pick|select|enter|upload|click|press|lock)\s", re.I)
texts: list = []  # every text the app wrote into the page, without its markup
caught: list = []  # (kind, message, its traceback, the text): a mistake that a callback caught
# Python's own words for such a mistake, for a text that is written after the `except` block has ended.
_PYTHON_SAYS = re.compile(r"\b(?:Key|Index|Type|Attribute|Name)Error: |object has no attribute|name '\w+' is not defined|object is not (?:subscriptable|callable|iterable)"
                          r"|unsupported operand type|(?:index|indices) out of range|required positional argument|unexpected keyword argument")


def _meant(error, plain) -> bool:
    """`except KeyError:` answers a case somebody thought of ("There is no model yet."), and so does an error the module raises
    itself; `except Exception` also catches what nobody thought of."""
    last = traceback.extract_tb(error.__traceback__)[-1]
    if (last.line or "").startswith("raise ") and not _LIBRARY.search(last.filename):
        return True
    if len(str(error)) > 3 and str(error)[:60] in plain:  # the learner reads "'model'" or "list index out of range"
        return False
    if ASKS.search(plain):  # "Train a forest first.", however the module found out that there is none
        return True
    frame = sys._getframe(2)
    while frame is not None and frame is not error.__traceback__.tb_frame:
        frame = frame.f_back
    try:
        tree = ast.parse("".join(linecache.getlines(frame.f_code.co_filename)))
        around = [h for h in ast.walk(tree) if isinstance(h, ast.ExceptHandler) and h.lineno <= frame.f_lineno <= h.end_lineno]
        named = ast.unparse(max(around, key=lambda h: h.lineno).type)
    except Exception:  # a bare `except:`, or no source to read
        return False
    return any(kind.__name__ in named for kind in (*MISTAKES, LookupError))


def _patch():
    try:
        from bokeh.core.property.descriptors import UnsetValueError
        from bokeh.models.widgets.markups import Markup  # Div, Paragraph and PreText
    except Exception:
        return
    original = Markup.__setattr__

    def __setattr__(self, name, value):
        error = sys.exc_info()[1]
        handling = error is not None
        if name == "text" and isinstance(value, str):
            plain = re.sub(r"<[^>]+>", "", value).replace("&#9888;", "").strip()
            texts.append(plain)
            if isinstance(error, (*MISTAKES, UnsetValueError)) and not _meant(error, plain):
                caught.append((type(error).__name__, str(error), traceback.extract_tb(error.__traceback__), plain))
            elif not handling and _PYTHON_SAYS.search(plain):
                caught.append(("", "", [], plain))
        if (name == "text" and isinstance(value, str) and value not in _shown and len(_shown) < 30
                and (handling or _ERROR.search(value))):
            _shown.add(value)
            plain = re.sub(r"<[^>]+>", "", value).replace("&#9888;", "!").strip()
            print(f"\n[platform check hook] the app showed this error in a status text: {plain[:300]}", file=sys.stderr)
            if handling:
                traceback.print_exc(limit=-4, file=sys.stderr)
        original(self, name, value)

    Markup.__setattr__ = __setattr__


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
