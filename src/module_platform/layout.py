"""The module layout the platform builds and runs, modelled on the SINDy module.

A module is a folder that runs on its own with `python3 flask_app.py` (see its `command.txt`):

    <Module>/
      <Entry>.py            Bokeh app: build_app() per session, curdoc().add_root(...)
      flask_app.py          Flask page that embeds the Bokeh app (server_document) and starts its server
      templates/index.html  the learner's page; templates/fragment/*.html are its sections
      static/  engine/  tabs/  data/  tests/
      requirements.txt  command.txt  README.md

`flask_app.py` and `command.txt` are boilerplate, so the platform writes them when they are missing
(no model tokens, never wrong) and leaves existing ones alone. Everything else is the Builder's.
"""

from __future__ import annotations

import keyword
import os
import re
import sys
import unicodedata
from pathlib import Path

from .environment import UTF8_ENV, UTF8_TEXT

NOT_ENTRY = {"flask_app.py", "module_theme.py", "module_tabs.py", "app_paths.py", "setup.py", "__init__.py", "conftest.py"}
LEGACY_ENTRY = "main.py"  # earlier platform modules: a Bokeh directory app


# Letters that do not decompose into a base letter and an accent.
_LATIN = str.maketrans({"\u0111": "d", "\u0110": "D", "ø": "o", "Ø": "O", "ł": "l", "Ł": "L", "ß": "ss", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE", "ı": "i"})
_WINDOWS_DEVICE = re.compile(r"(con|prn|aux|nul|com\d|lpt\d)", re.I)  # Windows refuses files and folders with these names


def entry_stem(folder_name: str) -> str:
    """The folder and Bokeh entry file name for a new module: the project's name as a plain ASCII Python identifier
    ("Gas Laws" -> Gas_Laws, "Équations d'état" -> Equations_d_etat, "熱力学" -> module).

    ASCII only, because Bokeh serves an app under its file name and answers 404 for any other letters."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", folder_name.translate(_LATIN)) if not unicodedata.combining(c))
    stem = re.sub(r"\W+", "_", plain, flags=re.ASCII).strip("_") or "module"
    return f"m_{stem}" if stem[0].isdigit() or keyword.iskeyword(stem) or _WINDOWS_DEVICE.fullmatch(stem) else stem


def servable(app_name: str) -> bool:
    """Whether Bokeh can serve an app under this name (see `entry_stem`); an uploaded or linked module may have any name."""
    return re.fullmatch(r"[\w.-]+", app_name, re.ASCII) is not None


def find_entry(module: Path) -> str | None:
    """The Bokeh entry file of a module, relative to its folder, or None.

    Prefers `<folder>.py` (the SINDy convention), then any top-level script that calls `curdoc(`,
    then an earlier platform module's `main.py`."""
    module = Path(module)
    if not module.is_dir():
        return None
    # Real names from the listing: on a case-insensitive disk, Gas_Laws.py "exists" even when the file is gas_laws.py.
    scripts = sorted(p.name for p in module.glob("*.py") if p.name not in NOT_ENTRY and p.name != LEGACY_ENTRY)
    preferred = [name for name in (f"{module.name}.py", f"{entry_stem(module.name)}.py") if name in scripts]
    for name in preferred + scripts:
        if "curdoc(" in (module / name).read_text(encoding="utf-8", errors="replace"):
            return name
    return LEGACY_ENTRY if (module / LEGACY_ENTRY).is_file() else None


def has_page(module: Path) -> bool:
    return (Path(module) / "flask_app.py").is_file() and (Path(module) / "templates" / "index.html").is_file()


FLASK_APP = '''"""Start this module with one command:  python3 flask_app.py

Written by Module Foundry. This page embeds the Bokeh app and serves the page sections. Run directly, it
also starts the Bokeh server for the app on a free port, opens the browser, and stops it on Ctrl+C.
When BOKEH_URL is already set (the platform's preview, or a deployment), it only serves the page.
"""

import atexit
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

from bokeh.embed import server_document
from flask import Flask, abort, render_template

MODULE_DIR = Path(__file__).resolve().parent
ENTRY = "{entry}"
BOKEH_URL = os.environ.get("BOKEH_URL", "http://127.0.0.1:5006/{stem}")

app = Flask(__name__, template_folder=str(MODULE_DIR / "templates"), static_folder=str(MODULE_DIR / "static"))


def fragments() -> list[str]:
    """Section names, from templates/fragment/<name>.html."""
    return sorted(path.stem for path in (MODULE_DIR / "templates" / "fragment").glob("*.html"))


def auto_sections() -> list[tuple[str, str]]:
    """(name, label) of the sections that say where they belong in their first line:
    {# section: order=30 label="Cross-validation" #}. A new section is a new file; index.html never changes."""
    found = []
    for name in fragments():
        text = (MODULE_DIR / "templates" / "fragment" / f"{name}.html").read_text(encoding="utf-8")
        match = re.match(r'\\s*{#\\s*section:\\s*order=(\\d+)\\s+label="([^"]*)"\\s*#}', text)
        if match:
            found.append((int(match.group(1)), name, match.group(2)))
    return [(name, label) for _order, name, label in sorted(found)]


@app.route("/")
def index():
    return render_template("index.html", script=server_document(BOKEH_URL), fragments=fragments(), auto_sections=auto_sections())


@app.route("/fragment/<name>")
def fragment(name: str):
    if name not in fragments():
        abort(404)
    return render_template(f"fragment/{name}.html")


def _port(preferred: int) -> int:
    """The preferred port when it is free, else any free one."""
    for candidate in (preferred, 0):
        with socket.socket() as sock:
            try:
                sock.bind(("127.0.0.1", candidate))
                return sock.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("no free port")


def _start_bokeh(page_port: int) -> str:
    port = _port(5006)
    command = [sys.executable, "-m", "bokeh", "serve", ENTRY, "--address", "127.0.0.1", "--port", str(port),
               "--allow-websocket-origin", f"127.0.0.1:{page_port}", "--allow-websocket-origin", f"localhost:{page_port}"]
    # UTF-8 on every system, as in the platform's checks: Windows would read the module's data files in its own code page.
    process = subprocess.Popen(command, cwd=MODULE_DIR, env={**os.environ, "PYTHONUTF8": "1"})
    atexit.register(process.terminate)
    return f"http://127.0.0.1:{port}/{Path(ENTRY).stem}"


def _open_when_ready(url: str, bokeh_url: str) -> None:
    for _ in range(120):
        try:
            urllib.request.urlopen(bokeh_url, timeout=1)
            break
        except OSError:
            time.sleep(0.5)
    print(f"Module running at {url}  (Ctrl+C to stop)")
    webbrowser.open(url)


if __name__ == "__main__":
    # Closing the terminal or a kill must stop the Bokeh server too: exit normally so atexit runs.
    for name in ("SIGTERM", "SIGHUP"):
        if hasattr(signal, name):
            signal.signal(getattr(signal, name), lambda *_: sys.exit(0))
    port = int(os.environ["PORT"]) if os.environ.get("PORT") else _port(8080)
    if not os.environ.get("BOKEH_URL"):
        BOKEH_URL = _start_bokeh(port)
        threading.Thread(target=_open_when_ready, args=(f"http://127.0.0.1:{port}", BOKEH_URL), daemon=True).start()
    # Local only by default; set HOST=0.0.0.0 when deploying behind a proxy.
    app.run(host=os.environ.get("HOST", "127.0.0.1"), port=port, debug=False, use_reloader=False)
'''

# The lines before the start command are the same for every module. 3.12: modules pin the platform's own package versions.
_COMMANDS_INSTALL = '''How to run this module
======================

You need Python 3.12, 3.13 or 3.14. Type the commands in this folder.

1. Install the packages (once):

   macOS, Linux:   python3 -m pip install -r requirements.txt
   Windows:        python -m pip install -r requirements.txt

   If pip refuses ("externally managed"), make an environment first: python3 -m venv .venv
   then use .venv/bin/python instead of python3 in every command here.

'''

COMMANDS = _COMMANDS_INSTALL + '''2. Start it:

   macOS, Linux:   python3 flask_app.py
   Windows:        python flask_app.py

   This starts the Bokeh server and the page together and opens your browser.
   Ctrl+C stops both.
'''

COMMANDS_OWN_PAGE = _COMMANDS_INSTALL + '''2. Start the Bokeh app and the page, each in its own terminal (on Windows type python instead of python3):

   python3 -m bokeh serve {entry} --port 5006 --allow-websocket-origin=127.0.0.1:8080 --allow-websocket-origin=localhost:8080
   python3 flask_app.py

3. Open http://127.0.0.1:8080
'''

COMMANDS_BOKEH_ONLY = _COMMANDS_INSTALL + '''2. Start it (opens your browser; Ctrl+C stops it):

   macOS, Linux:   python3 -m bokeh serve --show {entry}
   Windows:        python -m bokeh serve --show {entry}
'''

# The platform's flask_app.py starts the Bokeh server itself; older or hand-written ones do not.
SELF_START_MARK = "def _start_bokeh("


def scaffold(module: Path) -> list[str]:
    """Write the boilerplate files a module is missing. Returns the paths written; existing files are never replaced.

    A module with a page gets `flask_app.py` (which also starts the Bokeh server) and `command.txt`;
    a module without one gets only `command.txt`, so it is never given files it cannot use."""
    from . import design_kit

    module = Path(module)
    written = design_kit.scaffold(module)  # base.html, module.css, module_theme.py when the module refers to them
    entry = find_entry(module)
    if not entry:
        return written
    page = (module / "templates" / "index.html").is_file() and entry != LEGACY_ENTRY
    if page and not (module / "flask_app.py").exists():
        (module / "flask_app.py").write_text(FLASK_APP.replace("{entry}", entry).replace("{stem}", Path(entry).stem), encoding="utf-8", newline="\n")
        written.append("flask_app.py")
    if not (module / "command.txt").exists():
        if not page:
            text = COMMANDS_BOKEH_ONLY.replace("{entry}", "." if entry == LEGACY_ENTRY else entry)
        elif SELF_START_MARK in (module / "flask_app.py").read_text(encoding="utf-8", errors="replace"):
            text = COMMANDS
        else:
            text = COMMANDS_OWN_PAGE.replace("{entry}", entry)
        (module / "command.txt").write_text(text, encoding="utf-8", newline="\n")
        written.append("command.txt")
    return written


# Runs in a subprocess with the module folder as argv[1] and the entry file as argv[2].
APP_LOAD_CHECK = """
import os
import sys
import traceback
from pathlib import Path

module, entry = Path(sys.argv[1]), sys.argv[2]
from bokeh.application import Application
if entry == "main.py":
    from bokeh.application.handlers.directory import DirectoryHandler
    handler = DirectoryHandler(filename=str(module))
else:
    from bokeh.application.handlers.script import ScriptHandler
    handler = ScriptHandler(filename=str(module / entry))
doc = Application(handler).create_document()
if handler.failed:
    print(f"The module's {entry} failed to load as a Bokeh app: " + str(handler.error))
    print((handler.error_detail or "")[-1500:])
    sys.exit(1)

# A colour read from a column of numbers (`color="density"`) passes every test, then BokehJS throws "invalid color
# array" and the whole app stays blank, naming neither the plot nor the column (a live MCMC module shipped that way).
from numbers import Number
from bokeh.core.property.vectorization import Field, Unspecified
from bokeh.models import ColumnDataSource, GlyphRenderer, Plot
for renderer in doc.select({"type": GlyphRenderer}):
    glyph, source = renderer.glyph, renderer.data_source
    if not isinstance(source, ColumnDataSource):
        continue
    for name, value in sorted(glyph.properties_with_values(include_defaults=True).items()):
        if not name.endswith("color") or not isinstance(value, Field) or value.transform is not Unspecified:
            continue
        first = next((x for x in list(source.data.get(value.field, []))[:50] if x is not None), None)
        if isinstance(first, Number) and not isinstance(first, bool):
            plot = next((p for p in doc.select({"type": Plot}) if renderer in p.renderers), None)
            title = getattr(getattr(plot, "title", None), "text", "") or "untitled"
            print(f"The module's {entry} failed to load as a Bokeh app: the {type(glyph).__name__} in the plot '{title}' takes its "
                  f"{name} from column '{value.field}', which holds numbers ({first!r}); BokehJS then reports 'invalid color array' "
                  f"and the app does not draw. A colour column needs CSS colour strings; to colour by a number use "
                  f"`color=linear_cmap('{value.field}', palette, low, high)` from bokeh.transform.")
            sys.exit(1)

if (module / "flask_app.py").is_file():
    os.environ.setdefault("BOKEH_URL", "http://127.0.0.1:5006/" + Path(entry).stem)
    sys.path.insert(0, str(module))
    try:
        import flask_app
        client = flask_app.app.test_client()
        flask_app.app.testing = True
        pages = ["/"] + ["/fragment/" + p.stem for p in sorted((module / "templates" / "fragment").glob("*.html"))]
        for page in pages:
            response = client.get(page)
            if response.status_code != 200:
                print(f"The Flask page {page} failed to render: HTTP {response.status_code}")
                sys.exit(1)
        page = client.get("/").get_data(as_text=True)
        embed = page.find("autoload.js")
        if embed < 0:
            print("The Flask page / failed to render: it does not embed the Bokeh app (pass `script` into index.html as {{ script | safe }})")
            sys.exit(1)
        body = page.lower().find("<body")
        if body < 0 or embed < body:
            print("The Flask page / failed to render: {{ script | safe }} is outside <body>, so the Bokeh app never appears. "
                  "Put it inside <body>, in the element where the app should show (never in <head>).")
            sys.exit(1)
    except SystemExit:
        raise
    except Exception:
        print("The Flask page failed to render:")
        print(traceback.format_exc()[-1500:])
        sys.exit(1)
"""


# -- which Python runs a module ------------------------------------------------

IMPORT_NAMES = {"scikit-learn": "sklearn", "pyyaml": "yaml", "pillow": "PIL", "beautifulsoup4": "bs4", "opencv-python": "cv2"}
SERVER_ONLY = {"gunicorn", "uvicorn", "waitress"}  # deployment servers, never imported by the module
_chosen: dict[tuple, str] = {}


def requirement_imports(module: Path) -> list[str]:
    """Import names of the packages listed in the module's requirements.txt."""
    path = Path(module) / "requirements.txt"
    if not path.is_file():
        return []
    names = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        name = re.split(r"[<>=!~\[;\s]", line.strip(), maxsplit=1)[0].lower()
        if name and not name.startswith(("#", "-")) and name not in SERVER_ONLY:
            names.append(IMPORT_NAMES.get(name, name.replace("-", "_")))
    return names


def _importable(python: str, names: list[str]) -> int:
    import subprocess
    probe = "import importlib.util, sys; print(sum(importlib.util.find_spec(n) is not None for n in sys.argv[1:]))"
    try:
        done = subprocess.run([python, "-c", probe, *names], capture_output=True, timeout=20, env={**os.environ, **UTF8_ENV}, **UTF8_TEXT)
        return int(done.stdout.strip() or -1) if done.returncode == 0 else -1
    except (OSError, ValueError, subprocess.SubprocessError):
        return -1


def python_for(module: Path) -> str:
    """The interpreter that runs this module's tests and preview, as a developer would run it.

    A virtual environment in the module folder (or its parent repository) wins. Otherwise the platform's
    interpreter, unless the module's requirements import only from another Python on PATH (an existing
    module such as SINDy that needs a package the platform does not have)."""
    import shutil
    module = Path(module)
    for base in (module, module.parent):
        for name in (".venv", "venv"):
            candidate = base / name / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
            if candidate.is_file():
                return str(candidate)
    names = requirement_imports(module)
    if not names:
        return sys.executable
    requirements = module / "requirements.txt"
    key = (str(module), requirements.stat().st_mtime)
    if key not in _chosen:
        # Compare paths as given: a virtual environment's python links to the same binary but has other packages.
        other = shutil.which("python" if sys.platform == "win32" else "python3")
        candidates = [sys.executable] + ([other] if other and other != sys.executable else [])
        scores = [(_importable(python, names), -index, python) for index, python in enumerate(candidates)]
        _chosen[key] = max(scores)[2]
    return _chosen[key]
