"""Screenshots of a running module, for the Designer's visual review after a build.

A headless browser opens the module's preview page, captures the page and each tab of the Bokeh
app, and records what code can tell without a model: browser console errors, and whether the
Bokeh app rendered at all (the first live PINN build embedded it in <head>, so it never appeared).
The capture runs in a subprocess, like the module itself, and never in the platform process.
It uses Playwright with an installed Chrome, Edge or Chromium, or Playwright's own Chromium.
"""

from __future__ import annotations

import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from .environment import LIBRARY_PATH, UTF8_ENV
from .native import refused

TIMEOUT = 420
MAX_TABS = 6

CAPTURE = r"""
import json, os, re, sys, threading, time
from pathlib import Path
CLOSING = 5  # seconds the browser gets to close; the result is out by then
FIRST_REPLY, QUIET, MAX_BUTTONS, PRESSING = 45, 1.5, 8, 200  # after PRESSING seconds no more buttons: the screenshots still have to be made
SKIP = re.compile(r"reset|clear|delete|remove|download|export|upload", re.I)
WIDE, NARROW = 1720, 860
# One call in the page, through Bokeh's shadow roots: asking for thirty boxes one by one took seconds, and waited half a
# minute for each control that had gone in the meantime.
# Every part of the app as Bokeh drew it, for the two below: the model with its place on the screen.
VIEWS = r'''window.foundryViews = () => {
  const views = [], collect = (v) => { if (v && !views.includes(v)) { views.push(v); for (const child of v.child_views || []) collect(child); } };
  try { for (const root of window.Bokeh.index.roots) collect(root); } catch {}
  return views;
}'''
MEASURE = r'''() => {
  const all = [], walk = (root) => root.querySelectorAll('*').forEach((e) => { all.push(e); if (e.shadowRoot) walk(e.shadowRoot); });
  const app = document.querySelector('#module-app') || document.body, box = app.getBoundingClientRect();
  walk(app);
  const seen = (e) => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 && e.checkVisibility({ visibilityProperty: true }); };
  const plots = all.filter((e) => e.tagName === 'CANVAS' && seen(e)).map((e) => e.getBoundingClientRect()).filter((r) => r.height > 40);
  const controls = all.filter((e) => e.matches('.bk-btn, .bk-input, .noUi-target') && seen(e));
  // A control whose right end is hidden: by the edge of a column that hides what does not fit, or under the plot beside it.
  const clipped = (e) => {
    for (let n = e.parentElement || e.getRootNode().host; n && n !== document.body; n = n.parentElement || n.getRootNode().host) {
      if (['hidden', 'clip'].includes(getComputedStyle(n).overflowX) && n.clientWidth > 80 && n.scrollWidth > n.clientWidth + 2) return true;
    }
    const r = e.getBoundingClientRect();
    return plots.some((p) => r.left < p.left && p.left < r.right - 2 && p.top < r.bottom && r.top < p.bottom);
  };
  // A panel that holds only text is no empty side. The sentence above the tab spans it all and says nothing about the plots.
  const said = all.filter((e) => e.matches('.bk-Div') && seen(e) && e.getBoundingClientRect().width < 0.4 * box.width && e.shadowRoot
                                 && [...e.shadowRoot.children].some((x) => x.tagName !== 'STYLE' && x.textContent.trim()));
  const root = all.find((e) => e.matches('.bk-Tabs')), parts = plots.concat([...controls, ...said].map((e) => e.getBoundingClientRect()));
  // A width written in the code, on a box that ends past the right edge. Hidden tabs too: all tabs share one column, and a 960px text in
  // the last tab once pushed the plots of every other tab off the page, which were blamed for it.
  const fixed = (e) => {
    let w = 0;
    for (const s of e.shadowRoot ? e.shadowRoot.querySelectorAll('style') : [])
      for (const m of s.textContent.matchAll(/:host\s*\{[^}]*?[\s;{](min-)?width:\s*(\d+)px/g)) w = Math.max(w, +m[2]);
    return w;
  };
  const names = root ? [...root.shadowRoot.querySelectorAll('.bk-tab')].map((t) => t.innerText.trim()) : [];
  const panels = root ? [...root.shadowRoot.children].filter((e) => !e.matches('style, link, .bk-header')) : [];
  const tabOf = (e) => {
    for (let n = e; n; n = n.parentElement || n.getRootNode().host) if (panels.includes(n)) return names[panels.indexOf(n)] || '';
    return '';
  };
  const wide = all.filter((e) => e.matches('.bk-Figure, .bk-Div, .bk-DataTable, .bk-Column, .bk-Row, .bk-GridBox') && fixed(e)
                                 && e.getBoundingClientRect().right > box.right + 8);
  // A table cuts a long header. A button grows with its text instead, over the one beside it or out of its column.
  const right = (e) => e.getBoundingClientRect().right, held = (e) => { while (e && !e.matches('.bk-Column, .bk-Row')) e = e.parentElement || e.getRootNode().host; return e; };
  const buttons = controls.filter((e) => e.matches('.bk-btn')), over = (e, o) => { const a = e.getBoundingClientRect(), b = o.getBoundingClientRect();
    return e !== o && a.left < b.left && b.left < a.right - 2 && a.top < b.bottom && b.top < a.bottom; };
  const cut = [...buttons.filter((e) => e.getRootNode().host && right(e) > right(e.getRootNode().host) + 2 && (buttons.some((o) => over(e, o)) || (held(e) && right(e) > right(held(e)) + 2))),
    ...all.filter((e) => e.matches('.slick-column-name') && seen(e) && right(e) > right(e.closest('.slick-header-column')) + 2)];
  // Points under a legend that stands inside the plot, series by series: an empty corner is a good place for it.
  const covered = [];
  for (const v of (window.foundryViews ? window.foundryViews() : []).filter((v) => v.model.renderers && v.frame && v.el && seen(v.el))) for (const legend of (v.model.center || []).filter((m) => m.type === 'Legend' && m.visible)) try {
    const box = v.renderer_views.get(legend).el.getBoundingClientRect(), at = v.el.getBoundingClientRect();
    for (const r of box.width ? v.model.renderers : []) {
      if (!r.visible || !r.glyph || !['Line', 'Scatter'].includes(r.glyph.type)) continue;
      const data = r.data_source.data, xs = data[r.glyph.x && r.glyph.x.field] || [], ys = data[r.glyph.y && r.glyph.y.field] || [];
      const sx = v.frame.x_scales.get(r.x_range_name), sy = v.frame.y_scales.get(r.y_range_name);
      let under = 0, there = 0;
      for (let i = 0; i < xs.length; i++) {
        const x = sx.compute(xs[i]) + at.left, y = sy.compute(ys[i]) + at.top;
        if (Number.isFinite(x + y)) { there++; if (x > box.left && x < box.right && y > box.top && y < box.bottom) under++; }
      }
      if (under > 0.02 * there && (there > 2 || r.glyph.type !== 'Line')) {  // the end of a y = x line is no loss
        covered.push(`${(v.model.title && v.model.title.text) || 'untitled'}: ${under} of ${there} points`); break; }
    }
  } catch {}
  // Names along an axis, printed over each other: 30 long names on a category axis were an unreadable smear.
  const crowded = [], pen = document.createElement('canvas').getContext('2d'), css = (v) => typeof v === 'string' ? v : (v && v.value) || '';
  for (const v of (window.foundryViews ? window.foundryViews() : []).filter((v) => v.model.renderers && v.frame && v.el && seen(v.el))) for (const side of ['below', 'above', 'left', 'right']) try {
    const flat = side === 'below' || side === 'above', names = (f) => f.map((name) => Array.isArray(name) ? name[name.length - 1] : name).filter((name) => typeof name === 'string');
    for (const axis of v.model[side].filter((m) => m.type === 'CategoricalAxis' && m.visible && m.major_label_policy.type === 'AllLabels' && ['horizontal', 0].includes(m.major_label_orientation))) {
      const range = v.frame[flat ? 'x_ranges' : 'y_ranges'].get(axis[flat ? 'x_range_name' : 'y_range_name']), shown = names(range.factors), size = css(axis.major_label_text_font_size);
      if (shown.length < 2 || !axis.major_label_text_color || axis.major_label_text_alpha === 0 || !parseFloat(size)) continue;
      pen.font = `${size} ${css(axis.major_label_text_font) || 'helvetica'}`;
      const wide = shown.map((name) => flat ? Math.max(...name.split('\n').map((line) => pen.measureText(line).width)) : pen.measureText('M').width);
      const need = Math.max(...wide.slice(1).map((w, i) => (w + wide[i]) / 2));  // two neighbours: a long name between short ones has their room too
      const room = (flat ? v.frame.bbox.width : v.frame.bbox.height) / shown.length;
      if (need > room) crowded.push(`${(v.model.title && v.model.title.text) || 'untitled'}: ${shown.length} names along ${flat ? 'x' : 'y'}, ${Math.round(room)}px for each`);
    }
  } catch {}
  return {
    crowded: crowded.slice(0, 4), cut_texts: [...new Set(cut.map((e) => e.textContent.trim().slice(0, 50)))].slice(0, 6), covered: covered.slice(0, 4),
    too_wide: [...new Set(wide.map((e) => `${e.className.match(/bk-(\w+)/)[1]} of ${fixed(e)}px in tab ${tabOf(e)}`))].slice(0, 4),
    app_width: Math.round(box.width), root_width: root ? Math.round(root.getBoundingClientRect().width) : null, plots: plots.length,
    widest_plot: Math.round(Math.max(0, ...plots.map((r) => r.width))),
    past_right_edge: plots.filter((r) => r.right > box.right + 8).length,
    cut_controls: controls.filter(clipped).length,
    // Empty space left and right of the tab's content. Controls count too: a tab with nothing else on its left read as
    // 344px of empty space (live A/B-testing module).
    left_gap: parts.length ? Math.round(Math.min(...parts.map((r) => r.left)) - box.left) : null,
    right_gap: parts.length ? Math.round(box.right - Math.max(...parts.map((r) => r.right))) : null };
}'''
# What a tab holds, asked of Bokeh itself: plots without anything in them (the largest one is the tab's main plot), and dots a learner can hardly see.
DATA = r'''(title) => {
  const views = window.foundryViews();
  const docs = (window.Bokeh && window.Bokeh.documents) || [], size = (r) => { const s = r.glyph.size; return typeof s === 'number' ? s : s && s.value; };
  const parts = (m) => [m, ...m.references()], rows = (r) => { try { return r.data_source.get_length() ?? 1; } catch { return 1; } };
  const area = (m) => { const v = views.find((v) => v.model === m), r = v && v.el && v.el.getBoundingClientRect(); return r ? r.width * r.height : 0; };
  // A drawing made only of labels and arrows is not empty. One dot for the truth beside everything that waits for a button is (enzyme kinetics, 2026-12-29).
  const lone = (m) => m.renderers.some((r) => rows(r) === 0) && m.renderers.filter((r) => rows(r) > 0).every((r) => r.glyph.type === 'Scatter' && rows(r) === 1);
  const bare = (m) => m.renderers.length ? m.renderers.every((r) => r.glyph && r.data_source) && (m.renderers.every((r) => rows(r) === 0) || lone(m)) : (m.center || []).every((part) => /Axis$|^Grid$|^Legend$/.test(part.type));
  const roots = docs.flatMap((d) => d.roots());
  for (const from of title ? roots.flatMap(parts).filter((m) => m.type === 'TabPanel' && m.title === title).map((m) => [m]) : [roots]) {
    const figures = [...new Set(from.flatMap(parts))].filter((m) => m.renderers && m.x_range), plots = figures.filter((m) => m.visible !== false);
    const drawn = plots.map((p) => ({ title: (p.title && p.title.text) || 'untitled', dots: p.renderers.filter((r) => r.glyph && r.data_source && r.visible !== false) }));
    const empty = plots.filter(bare), most = Math.max(0, ...plots.map(area));
    // Data beside an equally large plot for the result is a good start.
    const main = plots.filter((m) => area(m) > 0.9 * most), none = main.length && main.every((m) => empty.includes(m));
    return { figures: figures.length, empty: empty.map((m) => drawn[plots.indexOf(m)].title), main_empty: none ? drawn[plots.indexOf(main[0])].title : '',
      small: drawn.flatMap((p) => { const own = p.dots.filter((r) => r.glyph.type === 'Scatter' && rows(r)), all = own.reduce((n, r) => n + rows(r), 0);
        const line = p.dots.some((r) => r.glyph.type === 'Line' && rows(r));  // a few marks on a curve are no data
        return own.filter((r) => size(r) < 6 && all <= 2000 && (!line || rows(r) > 20)).slice(0, 1).map((r) => `${p.title}: ${all} dots of ${size(r)}px`); }) };
  }
  return null;
}'''
from playwright.sync_api import sync_playwright

url, out, titles, browsers = sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3]), json.loads(sys.argv[4])
out.mkdir(parents=True, exist_ok=True)
began = time.monotonic()
done = out / "done.json"  # what is seen after each tab: at the time limit the finished pictures are still used
result = {"shots": [], "console_errors": [], "app_rendered": False, "missing_tabs": []}
with sync_playwright() as p:
    browser = None
    for path in browsers:
        try:
            browser = p.chromium.launch(executable_path=path, headless=True)
            break
        except Exception:
            continue
    browser = browser or p.chromium.launch(headless=True)  # Playwright's own
    # English pages; a native file input's own text still follows the machine's language (on macOS), which no module can change.
    page = browser.new_page(viewport={"width": 1280, "height": 900}, locale="en-US")
    page.on("console", lambda m: result["console_errors"].append(m.text[:300])
            if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
    page.on("response", lambda r: result["console_errors"].append(f"HTTP {r.status} {r.url[:200]}")
            if r.status >= 400 and not r.url.endswith("favicon.ico") else None)
    page.on("pageerror", lambda e: result["console_errors"].append(str(e)[:300]))
    # Times of Bokeh server messages: an action is finished when the server has answered and gone quiet. Listen before
    # the page opens: Bokeh's websocket opens with it, and a listener added later never heard a reply, so every button
    # waited the full FIRST_REPLY (45 s a tab; a live logistic-map capture took 190 s instead of about 20).
    frames = []
    page.on("websocket", lambda ws: ws.on("framereceived", lambda _f: frames.append(time.monotonic())))
    page.add_init_script(VIEWS)
    page.goto(url, wait_until="networkidle", timeout=45000)
    page.wait_for_timeout(2000)
    page.screenshot(path=str(out / "page.jpg"), type="jpeg", quality=70)
    result["shots"].append({"name": "page", "what": "top of the page: header, section navigation, first section", "path": str(out / "page.jpg")})
    app = page.locator("#module-app")
    if app.count() == 0:
        app = page.locator("body")
    try:
        page.wait_for_selector("#module-app [class*='bk-'], body [class*='bk-']", timeout=15000)
    except Exception:
        pass
    result["app_rendered"] = app.locator("[class*='bk-']").count() > 0

    def settle(clicked):  # when it was pressed: a fast answer is there before click() returns, and was then waited for in vain
        while time.monotonic() - clicked < FIRST_REPLY and not any(t > clicked for t in frames):
            page.wait_for_timeout(250)
        while frames and time.monotonic() - frames[-1] < QUIET and time.monotonic() - clicked < FIRST_REPLY + 15:
            page.wait_for_timeout(250)
        page.wait_for_timeout(400)

    for index, title in enumerate(titles):
        # Open every listed tab, the first one too: a feature's plan lists only its new tab, and a capture that
        # assumed it was already open shot (and approved) the module's first tab instead (live pendulum feature).
        if title and app.locator(".bk-tab").count():
            try:
                # Only Bokeh's own tab headers: the same word often appears in the page text above the app.
                header = app.locator(".bk-tab").filter(has_text=re.compile("^" + re.escape(title) + "$"))
                if header.count() == 0:
                    raise LookupError(title)
                header.first.click(timeout=4000)
                page.wait_for_timeout(1200)
            except Exception:
                result["missing_tabs"].append(title)
                continue
        try:  # as it opens, before any button of its own
            opened = page.evaluate(DATA, title) or {}
        except Exception:
            opened = {}
        # Press the tab's actions (Train, Fit, Simulate...) the way a learner would, so plots show results and
        # callbacks run; destructive buttons are left alone.
        pressed = []
        labels = [b.inner_text().strip() for b in app.locator(".bk-btn:visible").all()]
        for label in [label for label in dict.fromkeys(labels) if label and not SKIP.search(label)][:MAX_BUTTONS]:
            if time.monotonic() - began > PRESSING:
                break
            clicked = time.monotonic()
            try:
                app.locator(".bk-btn:visible").filter(has_text=re.compile("^" + re.escape(label) + "$")).first.click(timeout=3000)
                settle(clicked)
                pressed.append(label)
            except Exception:
                pass
        # At the width of the screenshot, on a large screen, and in the platform's own preview beside the chat: a module
        # of fixed widths looked right at 1280 and left a third of a large screen empty (SINDy, 2026-12-27).
        for key, width in (("", 1280), ("wide", WIDE), ("narrow", NARROW)):
            try:
                if key:
                    page.set_viewport_size({"width": width, "height": 900})
                    page.wait_for_timeout(500)
                found = page.evaluate(MEASURE)
                if key:
                    result["layout"][title][key] = found
                else:
                    result.setdefault("layout", {})[title] = found
            except Exception:
                pass
        page.set_viewport_size({"width": 1280, "height": 900})
        page.wait_for_timeout(300)
        try:
            if title in result.get("layout", {}):
                now = page.evaluate(DATA, title) or {}
                result["layout"][title].update(opens_empty=opened.get("main_empty", ""), empty_at_first=opened.get("empty", [])[:6], figures=now.get("figures"),
                                               still_empty=now.get("empty", [])[:6], small_dots=now.get("small", [])[:3])
        except Exception:
            pass
        name = f"tab-{index + 1}.jpg"
        app.screenshot(path=str(out / name), type="jpeg", quality=70)
        after = f", after pressing {', '.join(pressed)}" if pressed else ""
        result["shots"].append({"name": f"tab {title}", "what": f"the app with the '{title}' tab open{after}", "path": str(out / name)})
        result.setdefault("pressed", {})[title] = pressed
        done.with_suffix(".new").write_text(json.dumps(result), encoding="utf-8")
        done.with_suffix(".new").replace(done)
    # The result first: with every screenshot made, closing the browser once took more than five minutes, in three
    # processes at the same time (2026-12-28), and the build waited for it.
    print(json.dumps(result), flush=True)
    last = threading.Timer(CLOSING, os._exit, (0,))
    last.daemon = True
    last.start()
    browser.close()
"""


def installed_browsers() -> list[str]:
    """Chrome, Edge and Chromium on this computer, in the order to try them: the paths their installers use, then PATH."""
    if sys.platform == "darwin":
        names = ("Google Chrome", "Microsoft Edge", "Chromium")
        found = [root / f"{name}.app" / "Contents" / "MacOS" / name for name in names for root in (Path("/Applications"), Path.home() / "Applications")]
    elif sys.platform == "win32":
        roots = [Path(os.environ[name]) for name in ("PROGRAMFILES", "PROGRAMFILES(X86)", "LOCALAPPDATA") if os.environ.get(name)]
        found = [root / path for path in ("Google/Chrome/Application/chrome.exe", "Microsoft/Edge/Application/msedge.exe", "Chromium/Application/chrome.exe")
                 for root in roots]
    else:
        names = ("google-chrome", "google-chrome-stable", "microsoft-edge", "microsoft-edge-stable", "chromium", "chromium-browser")
        found = [Path("/opt/google/chrome/chrome")] + [Path(path) for path in map(shutil.which, names) if path]
    return list(dict.fromkeys(str(path) for path in found if path.is_file()))


def _playwright_cache() -> Path:
    """Where `playwright install chromium` puts its browser on this system."""
    chosen = os.environ.get("PLAYWRIGHT_BROWSERS_PATH")
    if chosen and chosen != "0":
        return Path(chosen)
    if chosen == "0":  # inside the package
        from importlib.util import find_spec
        return Path(find_spec("playwright").origin).parent / "driver" / "package" / ".local-browsers"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "ms-playwright"
    if sys.platform == "win32":
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / "ms-playwright"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "ms-playwright"


def available() -> bool:
    """Playwright importable and a browser to drive (an installed one, or Playwright's Chromium)."""
    if os.environ.get("MODULE_FOUNDRY_VISUAL", "on").lower() in ("off", "0", "false"):
        return False
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    if "playwright" in refused():
        return False
    return bool(installed_browsers()) or any(_playwright_cache().glob("chromium*-*"))


def server_errors(log_text: str, limit: int = 4) -> list[str]:
    """Python errors the Bokeh server logged while the browser used the app (a callback that raised).

    Each is the last frame in the module's own code (not Bokeh or the standard library) and the exception,
    which is what the Builder needs to fix it."""
    found: list[str] = []
    lines = log_text.splitlines()
    for index, line in enumerate(lines):
        if not line.startswith("Traceback (most recent call last)"):
            continue
        frames, exception = [], ""
        for follow in lines[index + 1:]:
            if follow.startswith((" ", "\t")):
                text = follow.strip()
                if text.startswith("File ") and not LIBRARY_PATH.search(text):
                    frames.append(text)
                continue
            exception = follow.strip()
            break
        if not exception:
            continue
        text = (frames[-1] + ": " if frames else "") + exception
        if text not in found:
            found.append(text[:400])
        if len(found) >= limit:
            break
    return found


# The last one is Bokeh's own script, which its server has for as long as it runs: a server that went away while the page opened.
LOST = re.compile(r"net::ERR_(?:CONNECTION_\w+|EMPTY_RESPONSE|SOCKET_NOT_CONNECTED|NETWORK_\w+)|failed to load \S+/static/js/bokeh")


def lost_server(result: dict) -> bool:
    """The module's server went away while the browser used it: that says nothing about the module's code. Another address that does not
    answer (a library the page loads from the web) is the module's."""
    return any(LOST.search(str(e)) and re.search(r"//(?:127\.0\.0\.1|localhost)\b", str(e)) for e in [result.get("error", ""), *result.get("console_errors", [])])


def _whole(stream) -> str:
    stream.seek(0)
    return stream.read().decode("utf-8", errors="replace")


def _with_not_seen(result: dict, tab_titles: list[str]) -> dict:
    left = [title for title in tab_titles if title not in result.get("pressed", {}) and title not in result["missing_tabs"]]
    return {**result, **({"not_seen": left} if left else {})}


def capture(url: str, out_dir: Path, tab_titles: list[str]) -> dict:
    """Screenshots of the page and each tab, after pressing each tab's action buttons.

    Returns {"shots", "console_errors", "app_rendered", "missing_tabs", "pressed", "layout"} or {"error"}; `layout`
    per tab: app_width, root_width (the Tabs), plots, widest_plot, past_right_edge, cut_controls, left_gap, right_gap (pixels
    and counts), cut_texts, covered (points under a legend), crowded (names over each other), and the same again under `wide` (a
    large screen) and `narrow` (the preview beside the chat); once: opens_empty (the main plot), empty_at_first, still_empty (after
    the buttons) and small_dots, by title, and the number of figures.
    `not_seen`: the tabs nobody opened, because there are more than MAX_TABS, or the time was over or the browser fell over before."""
    titles, done = list(tab_titles[:MAX_TABS]) or [""], Path(out_dir) / "done.json"
    done.unlink(missing_ok=True)
    # Into files, not pipes: a browser that does not close keeps a pipe open, and reading it to its end would wait for that
    # browser, even after the time limit.
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        try:
            code = subprocess.run([sys.executable, "-c", CAPTURE, url, str(out_dir), json.dumps(titles), json.dumps(installed_browsers())],
                                  stdin=subprocess.DEVNULL, stdout=out, stderr=err, timeout=TIMEOUT, env={**os.environ, **UTF8_ENV}).returncode
            said, wrong = (_whole(stream) for stream in (out, err))
            result = {"error": (wrong or said).strip()[-600:] or f"the screenshot tool stopped with code {code}"} if code != 0 else None
        except subprocess.TimeoutExpired:
            result = {"error": f"the screenshots took longer than {TIMEOUT}s"}
    if result:  # over time, or it fell over in a later tab: the pictures from before that are good
        return _with_not_seen(json.loads(done.read_text(encoding="utf-8")), tab_titles) if done.is_file() and not lost_server(result) else result
    try:
        return _with_not_seen(json.loads(said.strip().splitlines()[-1]), tab_titles)
    except (ValueError, IndexError):
        return {"error": "the screenshot tool returned no result"}


def image_blocks(shots: list[dict]) -> list[dict]:
    """Claude message content: a caption and the image for each screenshot."""
    blocks = []
    for shot in shots:
        data = base64.b64encode(Path(shot["path"]).read_bytes()).decode()
        blocks.append({"type": "text", "text": f"Screenshot '{shot['name']}': {shot['what']}."})
        blocks.append({"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": data}})
    return blocks


SQUEEZED = 0.3  # the widest plot of a tab under this share of the app's width: the layout does not stretch
OFF_CENTER = 0.2  # left and right space differing by more than this share of the width: content pushed to one side


WIDTHS = {"wide": " on a large screen", "narrow": " in a narrow window"}


NOT_TEXT = re.compile(r"\\\(.*?\\\)|\\\[.*?\\\]|\$\$.*?\$\$|\$[^$\n]+\$|\\begin\{(\w+\*?)\}.*?\\end\{\1\}|{#.*?#}|<!--.*?-->"
                      r"|<(script|style|code|pre)\b.*?</\2>", re.S)
TEX = re.compile(r"[^\s<>]*\\[a-zA-Z]{2,}[^\s<>]*")


def raw_formulas(module: Path) -> list[dict]:
    """LaTeX a learner would read as typed, because it stands outside the marks MathJax looks for. The heading of a live pendulum
    module said "How accurate is T = 2\\pi\\sqrt{L/g} at large swings?" and neither the tests nor the Designer saw it (2026-12-28)."""
    found = []
    for path in sorted((Path(module) / "templates").rglob("*.html")):
        if path.name == "base.html":
            continue
        shown = [m.group(0)[:60] for m in TEX.finditer(NOT_TEXT.sub(" ", path.read_text(encoding="utf-8", errors="replace")))]
        if shown:
            where = path.relative_to(module).as_posix()
            found.append({"where": where, "problem": f"The page shows LaTeX as typed: {', '.join(dict.fromkeys(shown[:3]))}.",
                          "fix": f"{where}: put the whole formula between \\( and \\), also inside a heading, a card or an answer."})
    return found


def layout_problems(measured: dict, leave: tuple = ()) -> list[dict]:
    """Layout faults the browser measured (visual.capture's `layout`): plots squeezed into a sliver of the page or pushed
    past its right edge, an empty side, controls cut off. A Designer may miss them; code does not. Each kind of
    fault is reported once per tab, with the first width that has it; those in `leave` are left out."""
    found = []
    for title, m in measured.items():
        if not isinstance(m, dict):
            continue
        kinds = {}
        for key in ("", *WIDTHS):
            for kind, problem in _layout_at(title, m.get(key) or {} if key else m, key):
                kinds.setdefault(kind, problem)
        where = f"tab {title}" if title else "Bokeh app"
        if m.get("opens_empty"):
            kinds["empty"] = {"where": where, "problem": f"The tab opens with its main plot empty ('{m['opens_empty']}'): the learner sees no data until a button is pressed.",
                              "fix": "Draw the data (or the default result) when the tab opens: fill the sources in `refresh`, which the app calls when a tab opens; the button "
                                     "adds the model. A tab that needs another tab's result draws the newest run, or the data alone while there is none."}
        if m.get("small_dots"):
            kinds["dots"] = {"where": where, "problem": f"The data points are too small to see well ({'; '.join(m['small_dots'])}).",
                             "fix": "Draw them with draw_points of module_theme, which sizes them by their number, or give them size=8."}
        found += [problem for kind, problem in kinds.items() if kind not in leave]
    return found


NO_FIGURE = re.compile(r"table|readout|text|equation|formula|score|summary|number|card", re.I)  # planned among the plots, and no figure of Bokeh


def layout_questions(measured: dict, ui: dict | None = None, asked: str = "") -> list[str]:
    """What the browser measured and only somebody who sees the pictures can judge. `asked`: what the load check asks about already."""
    found, planned = [], {tab.get("title"): [p for p in tab.get("plots", []) if not NO_FIGURE.search(str(p.get("kind", "")))] for tab in (ui or {}).get("tabs", [])}
    for title, m in measured.items():
        if not isinstance(m, dict):
            continue
        plots = planned.get(title, [])
        if m.get("figures") is not None and m["figures"] < len(plots):
            found.append(f"tab {title}: {len(plots)} plots are planned and it has {m['figures']}. Planned: "
                         + "; ".join(str(p.get("question_answered") or p.get("id")) for p in plots) + ". Which one is missing, or does one plot answer two of them?")
        where, still = f"tab {title}" if title else "Bokeh app", m.get("still_empty") or []
        first = [name for name in m.get("empty_at_first") or [] if name != m.get("opens_empty") and name not in still]
        still = [name for name in still if name not in asked]
        if still:
            found.append(f"{where}: still without data after the buttons: {', '.join(still)}. Does it wait for something the learner does, and does the page say what?")
        if first:
            found.append(f"{where}: empty until a button is pressed: {', '.join(first)}. Is it clear which button?")
    return found


def _layout_at(title: str, m: dict, key: str) -> list[tuple[str, dict]]:
    found, at = [], WIDTHS.get(key, "")
    if m.get("cut_texts") and key != "narrow":
        found.append(("text", {"where": f"tab {title}" if title else "Bokeh app", "problem": f"These button texts or table headers do not fit{at}: {'; '.join(m['cut_texts'])}.",
                      "fix": "Shorten the text, or give it room: a button the whole width of the control panel, a table column a `width` that fits its title "
                             "(or fewer columns)."}))
    if m.get("crowded") and key != "narrow":
        found.append(("names", {"where": f"tab {title}" if title else "Bokeh app", "problem": f"The names along an axis are printed over each other{at} ({'; '.join(m['crowded'])}).",
                      "fix": "Turn them (`p.xaxis.major_label_orientation = 0.9`), shorten them, put long names on the y axis, or give a plot with many names on the y axis more height."}))
    if m.get("plots"):
        app, widest = m.get("app_width") or 0, m.get("widest_plot") or 0
        where = f"tab {title}" if title else "Bokeh app"
        if app and widest < SQUEEZED * app and key != "narrow":  # two small plots side by side are fine there
            root = f" (the app's tabs are {m['root_width']}px wide)" if m.get("root_width") else ""
            found.append(("squeezed", {"where": where, "problem": f"The plots are squeezed{at}: the widest is {widest}px of the {app}px the app has{root}.",
                          "fix": "Give every container from the root down to the figures sizing_mode=\"stretch_width\": "
                                 "Tabs(..., sizing_mode=\"stretch_width\"), the tab's row and its plot column, and each figure; "
                                 "only the controls column keeps width=CONTROL_WIDTH (tab_layout and control_panel of module_theme do all this)."}))
        left, right = m.get("left_gap"), m.get("right_gap")
        if app and left is not None and right is not None and abs(left - right) > OFF_CENTER * app:
            side = "left" if left < right else "right"
            found.append(("side", {"where": where, "problem": f"The content sits against the {side} edge{at}: {left}px of space on the left, {right}px on the right.",
                          "fix": "Center it and use the page width: the root Tabs, the tab's row and its plot column get "
                                 "sizing_mode=\"stretch_width\" so the plots fill the space beside the controls column. A picture that must keep its shape "
                                 "(a board, a map) keeps its size and gets align=\"center\"."}))
        if m.get("past_right_edge"):
            wide = m.get("too_wide") or []
            own = [w for w in wide if w.endswith(f"in tab {title}")] or wide
            culprit = f" Too wide: {'; '.join(own)}." if own else ""
            found.append(("edge", {"where": where, "problem": f"{m['past_right_edge']} plot(s) run past the right edge of the app{at}.",
                          "fix": "Fixed widths add up to more than the page: give plots sizing_mode=\"stretch_width\" instead of width=..., "
                                 "or put diagnostics in a column instead of a row." + culprit}))
        if m.get("covered") and key != "narrow":
            found.append(("legend", {"where": where, "problem": f"The legend covers what it explains{at} ({'; '.join(m['covered'])}).",
                          "fix": "Put it above the plot: draw with draw_points and draw_model inside tab_layout of module_theme, which do so, or "
                                 "`p.add_layout(p.legend[0], \"above\")` with orientation=\"horizontal\"."}))
        if m.get("cut_controls"):
            found.append(("cut", {"where": where, "problem": f"{m['cut_controls']} control(s) lose their right end{at}: the column is narrower than its widgets with their margins.",
                          "fix": "Put the controls in control_panel of module_theme, which sizes them. A module without it: width=CONTROL_WIDTH + 20 for widgets "
                                 "of width=CONTROL_WIDTH, without overflow hidden and without its own sizing_mode."}))
    return found
