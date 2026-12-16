"""Loaded only while the platform runs a module's checks (it is put first on PYTHONPATH; it never goes into a module).

A button handler that catches its own exception and shows it in a status Div leaves a test with nothing but
"unexpectedly None": the real error is hidden in the page. This prints every error-looking status text, with the
traceback of the exception being handled at that moment, to stderr, so the test output the Builder repairs from has it.
"""

import re
import sys
import traceback

_ERROR = re.compile(r"&#9888;|⚠|error|failed|exception|traceback|could not|cannot", re.I)
_shown = [0]


def _patch():
    try:
        from bokeh.models import Div
    except Exception:
        return
    original = Div.__setattr__

    def __setattr__(self, name, value):
        if name == "text" and isinstance(value, str) and _shown[0] < 30 and _ERROR.search(value):
            _shown[0] += 1
            plain = re.sub(r"<[^>]+>", "", value).replace("&#9888;", "!").strip()
            print(f"[status shown in the app] {plain[:300]}", file=sys.stderr)
            if sys.exc_info()[0] is not None:
                traceback.print_exc(limit=-4, file=sys.stderr)
        original(self, name, value)

    Div.__setattr__ = __setattr__


_patch()
