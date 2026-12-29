"""Packages this computer refuses to load.

Windows 11 can block a program file it does not know (Smart App Control, or a rule of a school or company), and some Python
packages carry such files. A package is then installed and still cannot be imported. The first friend with such a computer
saw every run stop with "DLL load failed while importing jiter: An Application Control policy has blocked this file."
(2026-12-27). What the platform can do without is replaced (`use_plain_jiter`); the rest is named before a run is paid for.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import types
from functools import lru_cache

# The parts a module or the platform uses, for the packages with program files and no way round them.
PARTS = {"numpy": ("numpy", "numpy.linalg", "numpy.random", "numpy.fft"),
         "scipy": ("scipy.linalg", "scipy.integrate", "scipy.optimize", "scipy.interpolate", "scipy.signal", "scipy.stats"),
         "pandas": ("pandas",), "scikit-learn": ("sklearn.linear_model", "sklearn.preprocessing", "sklearn.cluster"),
         "bokeh": ("bokeh.plotting", "bokeh.server.server"), "anthropic": ("pydantic_core",), "playwright": ("greenlet",)}
REFUSED = re.compile(r"DLL load failed while importing (\w+)")
_PROBE = """
import importlib, json, sys
found = {}
for package, parts in json.loads(sys.argv[1]).items():
    for part in parts:
        try:
            importlib.import_module(part)
        except ModuleNotFoundError:
            continue
        except ImportError as error:
            told = []
            while error is not None and len(told) < 9:
                told.append(str(error))
                error = error.__cause__ or error.__context__
            found[package] = next((line.strip() for text in told for line in text.splitlines() if "DLL load failed" in line), told[0][:200])
            break
print(json.dumps(found))
"""


def look(parts: dict = PARTS) -> dict[str, str]:
    """{package: what the computer said} for each package that is installed and cannot be loaded. In a process of its own."""
    try:
        done = subprocess.run([sys.executable, "-c", _PROBE, json.dumps(parts)], capture_output=True, timeout=120,
                              env={**os.environ, "PYTHONUTF8": "1"}, encoding="utf-8", errors="replace")
        return json.loads(done.stdout.strip().splitlines()[-1])
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return {}


@lru_cache(maxsize=1)
def refused() -> dict[str, str]:
    """`look`, once per start and only on Windows: elsewhere an installed package loads."""
    return look() if sys.platform == "win32" else {}


def _read_json(data, /, *, partial_mode=False, **_):
    try:
        return json.loads(data)
    except ValueError:
        if not partial_mode:
            raise
        return {}


def use_plain_jiter() -> None:
    """Call before importing a vendor's SDK. Both import `jiter`, a fast JSON reader that also reads JSON as it arrives, for
    tool calls. Where it cannot be loaded, a stand-in made of plain Python takes its name; it reads complete JSON, and gives
    an empty object for a piece of one: the SDK asks again with every piece, and the last one is complete."""
    try:
        import jiter  # noqa: F401
    except ImportError:
        for name in [n for n in sys.modules if n == "jiter" or n.startswith("jiter.")]:
            del sys.modules[name]
        plain = types.ModuleType("jiter", "Stand-in for a file this computer refused to load; see module_platform.native.")
        plain.from_json = _read_json
        sys.modules["jiter"] = plain


if __name__ == "__main__":  # run.py asks from outside the environment
    print(json.dumps(look()))
