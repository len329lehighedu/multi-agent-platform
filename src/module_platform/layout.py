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
            urllib.request.urlopen(bokeh_url.rsplit("/", 1)[0] + "/static/js/bokeh.min.js", timeout=5)  # never the app: each look would build it again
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
    socket.getfqdn = lambda name="": name or "localhost"  # Python looks up the computer's name before it listens: half a minute on some Macs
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
# The start script asked the app itself, with one second for the answer and 120 tries, and Bokeh builds the whole app for each: a module that needed seven
# seconds to open stayed blank for minutes (live, 2026-12-29). The line is put right in modules that have it.
ASKS_THE_APP = "            urllib.request.urlopen(bokeh_url, timeout=1)\n"
ASKS_THE_SERVER = next(line for line in FLASK_APP.splitlines(keepends=True) if "/static/js/bokeh.min.js" in line)
RUNS = next(line for line in FLASK_APP.splitlines(keepends=True) if line.startswith("    app.run("))
NO_LOOKUP = next(line for line in FLASK_APP.splitlines(keepends=True) if "socket.getfqdn = " in line)


def scaffold(module: Path) -> list[str]:
    """Write the boilerplate files a module is missing. Returns the paths written; existing files are never replaced (one faulty line of
    an earlier start script is).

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
    elif (module / "flask_app.py").is_file() and ASKS_THE_APP in (text := (module / "flask_app.py").read_bytes().decode("utf-8", "replace").replace("\r\n", "\n")):
        text = text.replace(ASKS_THE_APP, ASKS_THE_SERVER)
        text = text if NO_LOOKUP in text or "import socket\n" not in text else text.replace(RUNS, NO_LOOKUP + RUNS)
        (module / "flask_app.py").write_text(text, encoding="utf-8", newline="\n")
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


OPEN_SECONDS = 60.0  # Bokeh runs the app again for every visitor, and the preview waits this long for it
WORK_SECONDS = 8.0  # of computing before the page is there; the time of the processor or of the clock, whichever is less, so a busy computer blames nobody
OPENS_WITH_FAULTS = 3  # exit code of the check below: the app opens, but the printed controls do not work
CONTROLS_STEP = ("the controls", "the tabs one after another", "the controls after the buttons")
CONTROLS_FAIL = "The app opens, but these controls do not work for a learner who changes them:"
DRAWN_FAIL = "The app opens, but a learner cannot read these plots and tables:"
FAULT_LINE = "[platform fault] "  # each fault once more on a line of its own: to compare with what was there before, and for the person
LOOK_LINE = "[platform look] "  # what code cannot tell from a fault: for the Designer, who sees the pictures

# Runs in a subprocess with the module folder as argv[1] and the entry file as argv[2]. The "[platform step]" lines say what
# it was doing when it did not come back. check_hooks is on PYTHONPATH: it tells which errors a status text hid, and what the plots show.
APP_LOAD_CHECK = """
import os
import re
import sys
import threading
import time
import traceback
from pathlib import Path

module, entry = Path(sys.argv[1]), sys.argv[2]

def step(name):
    print("[platform step] " + name, file=sys.stderr, flush=True)

seen, spent = {}, lambda: (time.monotonic(), time.process_time())

def worked(since):
    return min(now - then for now, then in zip(spent(), since))

def look():  # where in the module's own files the time goes
    while True:
        time.sleep(0.2)
        frame, own = sys._current_frames().get(threading.main_thread().ident), []
        while frame is not None:
            name = frame.f_code.co_filename
            if name.startswith(str(module)) and Path(name).name not in ("module_tabs.py", "flask_app.py", entry):
                own.append(f"{Path(name).relative_to(module).as_posix()}, line {frame.f_lineno}, in {frame.f_code.co_name}")
            frame = frame.f_back
        if own:
            seen[tuple(own[:3])] = seen.get(tuple(own[:3]), 0) + 1

def busiest():
    return " Most of it goes to " + ", called from ".join(max(seen, key=seen.get)) + "." if seen else ""

threading.Thread(target=look, daemon=True).start()
step(entry)
began = spent()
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
took, most, work = time.monotonic() - began[0], float(os.environ.get("FOUNDRY_OPEN_SECONDS", "60")), float(os.environ.get("FOUNDRY_WORK_SECONDS", "8"))
if took > most or worked(began) > work:
    print(f"The module's {entry} takes too long to open: a page must be there within {min(most, work):.0f} s, and Bokeh runs {entry} again for every visitor. It took {took:.0f} s."
          f"{busiest()} A tab's layout function computes nothing: its `refresh` runs when the tab is opened, and draws the data with a small default result (fewer trees, epochs, "
          "settings or a sample of the rows, named in the status line); the full computation runs when its button is pressed and is kept for the next time (a cached function).")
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

# A name where a number belongs passes in Python too: `Label(x="theory")` on an axis of names left two live modules blank.
from bokeh.models import Label, Span
for mark in [m for kind in (Label, Span) for m in doc.select({"type": kind})]:
    for name in ("x", "y") if isinstance(mark, Label) else ("location",):
        if isinstance(getattr(mark, name), (str, tuple)):
            print(f"The module's {entry} failed to load as a Bokeh app: a {type(mark).__name__} has {name}={getattr(mark, name)!r}; BokehJS takes only a "
                  f"number there and the app does not draw. On an axis of names draw it with a glyph: `p.text(x=['name'], y=[value], text=['...'])`.")
            sys.exit(1)

# Bokeh knows more parts that will not draw and only logs them: lines filtered by group (`view=CDSView(...)`) showed one of the three
# reaction orders in a live kinetics module, with all tests passing (2026-12-28).
from bokeh.core.validation.check import check_integrity
problems = [f"- {issue.name}: {issue.text}" + (f" ({str(issue.extra)[:300]})" if issue.extra else "")
            + (" Give each line a source of its own." if issue.name == "CDSVIEW_FILTERS_WITH_CONNECTED" else "")
            for issue in check_integrity(doc.models).error]
if problems:
    print(f"The module's {entry} failed to load as a Bokeh app: Bokeh reports parts that it cannot draw:", *list(dict.fromkeys(problems))[:6], sep=chr(10))
    sys.exit(1)

# Bokeh typesets formulas in titles, axis labels and Divs, not in a legend: a live sorting module showed "\\\\(n^2/2\\\\)" there.
from bokeh.models import Legend
for legend in doc.select({"type": Legend}):
    for item in legend.items:
        label = getattr(item.label, "value", item.label)
        if isinstance(label, str) and any(mark in label for mark in (chr(92) + "(", chr(92) + "[", "$$")):
            print(f"The module's {entry} failed to load as a Bokeh app: the legend shows {label!r} as typed, since Bokeh draws no formulas in a legend. "
                  "Write that label in plain characters, such as n\u00b2/2 or n log\u2082 n; titles, axis labels and Divs may keep their formulas.")
            sys.exit(1)

# A line is drawn between neighbours. Where every second value is 0 on a log axis (or missing), no two are left side by side
# and nothing is drawn, with the name still in the legend: a live Fourier module showed one of its three curves.
import numpy as np
from bokeh.models import Line, LogScale
for plot in doc.select({"type": Plot}):
    for renderer in plot.renderers:
        glyph = getattr(renderer, "glyph", None)
        if not isinstance(glyph, Line) or not renderer.visible or not isinstance(renderer.data_source, ColumnDataSource):
            continue
        source, names = renderer.data_source, [getattr(v, "field", v) for v in (glyph.x, glyph.y)]
        if any(r is not renderer and getattr(r, "data_source", None) is source and getattr(getattr(r, "glyph", None), "y", None) == glyph.y for r in plot.renderers):
            continue  # markers show the points themselves
        try:
            shown = True
            for name, scale in zip(names, (plot.x_scale, plot.y_scale)):
                values = np.asarray(source.data[name], dtype=float)
                shown = shown & np.isfinite(values) & ((values > 0) | (not isinstance(scale, LogScale)))
            alone = shown.ndim == 1 and shown.sum() > 2 and not (shown[1:] & shown[:-1]).any()
        except Exception:  # names, dates, another shape: not this fault
            continue
        if alone:
            title = getattr(plot.title, "text", "") or "untitled"
            print(f"The module's {entry} failed to load as a Bokeh app: the line '{names[1]}' in the plot '{title}' draws nothing. A line joins neighbouring points, and "
                  f"every one of its {int(shown.sum())} points that can be shown stands between values that cannot (0 on a log axis, or missing). Give this line only "
                  f"the points that can be shown, in a source of its own.")
            sys.exit(1)

# A bar starts at 0, which a log axis does not have: the labels were there and the bars were not (a live SINDy module, 2026-12-28).
from bokeh.models import HBar, VBar
for plot in doc.select({"type": Plot}):
    for renderer in plot.renderers:
        glyph = getattr(renderer, "glyph", None)
        start = glyph.bottom if isinstance(glyph, VBar) else glyph.left if isinstance(glyph, HBar) else None
        if isinstance(start, (int, float)) and start <= 0 and isinstance(plot.y_scale if isinstance(glyph, VBar) else plot.x_scale, LogScale):
            title, side = getattr(plot.title, "text", "") or "untitled", "bottom" if isinstance(glyph, VBar) else "left"
            print(f"The module's {entry} failed to load as a Bokeh app: the bars in the plot '{title}' are not drawn, because they start at 0 and a log axis has no 0. "
                  f"Use a linear axis, or give the bars a {side} above 0, below the smallest value.")
            sys.exit(1)

if (module / "flask_app.py").is_file():
    os.environ.setdefault("BOKEH_URL", "http://127.0.0.1:5006/" + Path(entry).stem)
    sys.path.insert(0, str(module))
    try:
        step("flask_app.py")
        import flask_app
        client = flask_app.app.test_client()
        flask_app.app.testing = True
        pages = ["/"] + ["/fragment/" + p.stem for p in sorted((module / "templates" / "fragment").glob("*.html"))]
        for page in pages:
            step("the page " + page)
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

# Tests often leave the sliders and selects out, and the browser check only presses buttons: a control whose callback raises
# then does nothing, and nobody is told. Each is set to one other valid value and back, as the browser would, for a few
# seconds at most. No button is pressed and nothing is uploaded.
step("the controls")
from bokeh.models import (Checkbox, CheckboxButtonGroup, CheckboxGroup, RadioButtonGroup, RadioGroup, RangeSlider, Select, Slider, Spinner, Switch, Widget)

SECONDS, faults, trying = 5, [], []

def slow():
    if trying and worked(trying[1]) > work / 2:
        faults.append(f"- {trying[0]}: the page stands still for more than {worked(trying[1]):.0f} s at every change.{busiest()} Let it only set the value, with a status "
                      "line that says so, and compute when a button is pressed; or draw from results that are there already.")
    trying.clear()

def leave():  # a slow callback, or a thread that one started, is not waited for
    slow()
    unseen = drawn.faults()
    if faults:
        print("CONTROLS_FAIL", *faults, sep=chr(10))
    if unseen:
        print("DRAWN_FAIL", *[text for text, _places in unseen], sep=chr(10))
    for line in [*(fault[2:] for fault in faults), *(line for _text, places in unseen for line in places)]:
        print("FAULT_LINE" + line)
    for question in drawn.questions():
        print("LOOK_LINE" + question)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(3 if faults or unseen else 0)

def at_most(seconds):
    watch = threading.Timer(seconds, leave)
    watch.daemon = True
    watch.start()
    return watch

watch = at_most(2 * SECONDS)
told = set()

def place(frames):  # the last line of the module's own in a traceback
    own = [f for f in frames if not any(part in f.filename for part in ("site-packages", "/lib/python", os.sep + "Lib" + os.sep, "<", "check_hooks"))]
    if not own:
        return ""
    path = Path(own[-1].filename)
    name = path.relative_to(module).as_posix() if path.is_relative_to(module) else "/".join(path.parts[-2:])
    return f"{name}, line {own[-1].lineno}, in {own[-1].name}: {own[-1].line}"

def tell(what, error, again=False):
    where = place(traceback.extract_tb(error.__traceback__))
    if where and (again or (where, type(error).__name__) not in told) and len(faults) < 6:
        told.add((where, type(error).__name__))
        faults.append(f"- {what}: {type(error).__name__}: {str(error)[:300]} ({where})")

def hidden_mistakes(what):  # a callback that catches its own KeyError and writes "Training failed" passed every check
    for kind, message, frames, text in hook.caught:
        where = place(frames)
        if len(faults) >= 6 or (where, kind or text[:60]) in told or not (where or not kind):
            continue
        told.add((where, kind or text[:60]))
        if not kind:  # written after the `except` block had ended: only its words are left
            faults.append(f"- {what}: the app only writes {text[:200]!r}. That is Python's message for a mistake in the code: find where it is caught and repair its cause.")
            continue
        faults.append(f"- {what}: {kind}: {message[:200]} ({where}), which the app catches, and it only writes {text[:120]!r}. Repair its cause. If it is a case the learner "
                      "can bring about, test for it with an `if` before, and write what to do.")
    hook.caught.clear()

def other(w):
    if isinstance(w, (Slider, Spinner)):
        low = w.start if isinstance(w, Slider) else w.low
        high = w.end if isinstance(w, Slider) else w.high
        up, down = round(w.value + w.step, 10), round(w.value - w.step, 10)
        return up if high is None or up <= high else down if low is None or down >= low else None
    if isinstance(w, RangeSlider):
        low, high = w.value
        less, more = round(high - w.step, 10), round(high + w.step, 10)
        return (low, less) if less >= low else (low, more) if more <= w.end else None
    if isinstance(w, Select):
        groups = w.options.values() if isinstance(w.options, dict) else [w.options]
        values = [o if isinstance(o, str) else o[0] for group in groups for o in group]
        return next((v for v in values if v != w.value), None)
    if isinstance(w, (RadioGroup, RadioButtonGroup)):
        return next((i for i in range(len(w.labels)) if i != w.active), None)
    if isinstance(w, (CheckboxGroup, CheckboxButtonGroup)):
        return sorted({*w.active} ^ {0}) if w.labels else None
    return not w.active

def set_to(w, name, value):
    w.set_from_json(name, value)  # the way a change arrives from the browser
    if isinstance(w, (Slider, RangeSlider)):
        w.set_from_json("value_throttled", value)  # the learner lets go of the handle

kinds = (Checkbox, CheckboxButtonGroup, CheckboxGroup, RadioButtonGroup, RadioGroup, RangeSlider, Select, Slider, Spinner, Switch)
hidden = {w.id for box in doc.select({"visible": False}) for w in box.select({"type": Widget})}

def try_controls(seconds, after=""):
    started, every = time.monotonic(), []
    drawn.ranges(doc)
    for w in [w for kind in kinds for w in in_order(doc, kind)]:
        name = "active" if hasattr(w, "active") else "value"
        try:
            every.append((w, name, getattr(w, name)))
        except Exception:  # it has no value yet
            pass
    for w, name, old in every:
        if time.monotonic() - started > seconds or len(faults) >= 4:
            break
        if w.disabled or w.id in hidden or not (w._callbacks.get(name) or w._callbacks.get("value_throttled")):
            continue
        try:
            value = None if old is None and isinstance(w, (Slider, Spinner, RangeSlider)) else other(w)
        except Exception:  # an unusual widget: left alone
            continue
        if value is None:
            continue
        label = getattr(w, "title", "") or getattr(w, "label", "") or getattr(w, "name", "") or ", ".join(map(str, getattr(w, "labels", [])[:3])) or "without a title"
        what = f"{type(w).__name__} '{label}' set to {value!r}{after}"
        try:
            seen.clear()
            trying[:] = [what, spent()]
            set_to(w, name, value)
            slow()
            drawn.ranges(doc)
            for panel in panels:  # it may show something with another setting
                if panel.title in drawn.pressed and drawn.empty_in(panel.title):
                    drawn.fill(panel.title, panel.child)
            set_to(w, name, old)
        except Exception as error:
            trying.clear()
            tell(what, error, again=not after)
        for one, its, was in every:  # the app as it was: this one, and a control that followed it, such as the list of columns left for y
            try:
                if getattr(one, its) != was:
                    set_to(one, its, was)
            except Exception:
                pass
        hidden_mistakes(what)

# What the plots and tables of each tab show is noted on the way (foundry_drawn): as the tab opens and after each of its buttons.
import sitecustomize as hook
from foundry_drawn import Look, in_order
from bokeh.events import ButtonClick
from bokeh.models import Button, Tabs
drawn = Look({name: f"tabs/{stem}_tab.py" for stem, name in sys.modules["module_tabs"].find_tabs()} if hasattr(sys.modules.get("module_tabs"), "find_tabs") else {})
tabs = next(iter(sorted(doc.select({"type": Tabs}), key=lambda t: -len(t.tabs))), None)
panels = list(tabs.tabs) if tabs else []  # not their contents: a tab may get new ones when it opens
hidden_mistakes("Opening the app")
try_controls(SECONDS)

# A learner goes from tab to tab: "Predict" opened alone, and crashed for everybody who had trained a model first, with every test passing (live,
# 2026-12-29). Each tab's buttons are pressed once, and after each every other tab is opened, for a few seconds in all.
trying.clear()
watch.cancel()
step("the tabs one after another")
watch = at_most(3 * SECONDS)
opened, pressed, before = set(), False, {*threading.enumerate(), *doc.session_callbacks}
later = lambda: bool({*threading.enumerate(), *doc.session_callbacks} - before)  # which ones, not how many: a stopped timer may still be counted

def go_to(at, after=""):
    title = panels[at].title
    try:
        tabs.set_from_json("active", at)
        if at not in opened:
            drawn.look(title, panels[at].child)
        elif drawn.empty_in(title):
            drawn.fill(title, panels[at].child)
        opened.add(at)
    except Exception as error:
        tell(f"Tab '{title}', opened{after}", error)
    hidden_mistakes(f"Tab '{title}', opened{after}")

undoes = lambda button: bool(re.search("reset|clear|delete|remove", str(button.label), re.I))

def to_press(panel):
    # Reset and Clear first: what the other buttons made is there for the look, and for the controls below.
    yield from sorted(in_order(panel.child, Button), key=lambda button: not undoes(button))
    rest = [button for button in in_order(panel.child, Button) if not undoes(button)]
    if len(rest) > 1 and not stopped and drawn.empty_in(panel.title):  # "Keep this run" may stand before "Run", or be enabled by it
        yield from rest

for at, panel in enumerate(panels):
    title = panel.title
    hook.texts.clear()
    answers, stopped = [], False
    for button in to_press(panel):
        if button.disabled or button.id in hidden or not button._event_callbacks.get("button_click"):
            continue
        what = f"Button '{button.label}' in the tab '{title}'"
        try:
            tabs.set_from_json("active", at)
            button._trigger_event(ButtonClick(button))
        except Exception as error:
            tell(what, error)
            stopped = True
            continue
        pressed = True
        hidden_mistakes(what)
        answers += hook.texts
        drawn.look(title, panel.child, pressed=True)
        came = ""
        for to in [to for to in range(len(panels)) if to != at]:
            go_to(to, f" after '{button.label}' in the tab '{title}'{came}")
            came = f" and the tab '{panels[to].title}'"
        hook.texts.clear()
    if not stopped:
        drawn.all_pressed(title, panel.child, answers, later())

if not pressed:  # the first tab last: it is open already, and nothing happens when it is opened
    for at in [*range(1, len(panels)), 0][:len(panels)]:
        go_to(at)
drawn.walked = True

# A slider that worked while there was no model can stop once there is one: each control again, on the app as the buttons left it.
watch.cancel()
step("the controls after the buttons")
watch = at_most(SECONDS)
if pressed:
    try_controls(SECONDS / 2, ", after the buttons were pressed")
watch.cancel()
leave()
""".replace("CONTROLS_FAIL", CONTROLS_FAIL).replace("DRAWN_FAIL", DRAWN_FAIL).replace("FAULT_LINE", FAULT_LINE).replace("LOOK_LINE", LOOK_LINE)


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
