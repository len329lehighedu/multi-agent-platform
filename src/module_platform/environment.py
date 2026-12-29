"""What generated modules may import: the packages installed in the interpreter that runs the module."""

from __future__ import annotations

import json
import os
import platform
import re
import subprocess
import sys
from functools import lru_cache
from importlib import metadata

from .native import refused

# How the platform runs and reads its child processes. On Windows both sides default to the machine's code page (cp1252), so
# an "é" or a "≤" in a test's output raised UnicodeDecodeError here, or UnicodeEncodeError inside the module.
UTF8_ENV = {"PYTHONUTF8": "1"}
UTF8_TEXT = {"encoding": "utf-8", "errors": "replace"}

SECRETS = ("CLAUDE_API_KEY", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "OPENAI_API_KEY")


def module_env(**extra: str) -> dict[str, str]:
    """The environment a module's own code runs in: plain output, UTF-8, and none of the platform's keys."""
    return {**{k: v for k, v in os.environ.items() if k not in (*SECRETS, "FORCE_COLOR", "CLICOLOR_FORCE")}, **UTF8_ENV,
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHON_COLORS": "0", "NO_COLOR": "1", **extra}


# In a traceback: installed packages and the standard library (on Windows C:\...\Lib\...), not the module's own code.
LIBRARY_PATH = re.compile(r"site-packages|/lib/python|\\Lib\\")

# Only packages a module may choose from; the platform's other dependencies (SDKs) are not offered.
# Flask serves the module's page (flask_app.py), so its version belongs in the module's requirements.
SCIENCE_PACKAGES = ("numpy", "scipy", "pandas", "scikit-learn", "bokeh", "flask", "torch", "jax", "matplotlib")
_PROBE = """
import json, platform, sys
from importlib import metadata
found = {}
for name in sys.argv[1:]:
    try:
        found[name] = metadata.version(name)
    except metadata.PackageNotFoundError:
        pass
print(json.dumps({"python": platform.python_version(), "packages": found}))
"""


def available_packages() -> dict[str, str]:
    found = {}
    for name in SCIENCE_PACKAGES:
        try:
            found[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            continue
    for name in refused():  # installed, but a module that imports it cannot start here
        found.pop(name, None)
    return found


@lru_cache(maxsize=16)
def _other_interpreter(python: str, extra: tuple[str, ...]) -> tuple[str, dict]:
    names = list(dict.fromkeys(SCIENCE_PACKAGES + extra))
    try:
        done = subprocess.run([python, "-c", _PROBE, *names], capture_output=True, timeout=30, env={**os.environ, **UTF8_ENV}, **UTF8_TEXT)
        data = json.loads(done.stdout)
        return data["python"], data["packages"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return platform.python_version(), available_packages()


def environment_note(python: str | None = None, extra: tuple[str, ...] = ()) -> str:
    """`python` is the module's interpreter when it is not the platform's; `extra` adds the module's own requirements."""
    if python and python != sys.executable:
        version, packages = _other_interpreter(python, tuple(extra))
    else:
        version, packages = platform.python_version(), available_packages()
    listed = ", ".join(f"{name} {v}" for name, v in packages.items())
    return (f"Module environment: Python {version}, CPU only. Installed packages (import only these and the "
            f"standard library; pin these exact versions): {listed}. Tests and the live preview run in this same environment, "
            "and tests time out after 180 seconds.\n\n")


def module_environment_note(module) -> str:
    """The note for one module folder: its own interpreter and requirements when it has them."""
    from pathlib import Path

    from .layout import python_for

    if module is None or not Path(module).is_dir():
        return environment_note()
    requirements = Path(module) / "requirements.txt"
    extra = []
    if requirements.is_file():
        for line in requirements.read_text(encoding="utf-8", errors="replace").splitlines():
            name = re.split(r"[<>=!~\[;\s]", line.strip(), maxsplit=1)[0]
            if name and not name.startswith(("#", "-")):
                extra.append(name)
    return environment_note(python_for(Path(module)), tuple(extra))
