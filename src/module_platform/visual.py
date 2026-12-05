"""Screenshots of a running module, for the Designer's visual review after a build.

A headless browser opens the module's preview page, captures the page and each tab of the Bokeh
app, and records what code can tell without a model: browser console errors, and whether the
Bokeh app rendered at all (the first live PINN build embedded it in <head>, so it never appeared).
The capture runs in a subprocess, like the module itself, and never in the platform process.
It uses Playwright with the installed Google Chrome, or Playwright's own Chromium.
"""

from __future__ import annotations

import base64
import json
import os
import subprocess
import sys
from pathlib import Path

TIMEOUT = 120
MAX_TABS = 6
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")

CAPTURE = r"""
import json, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

url, out, titles = sys.argv[1], Path(sys.argv[2]), json.loads(sys.argv[3])
out.mkdir(parents=True, exist_ok=True)
result = {"shots": [], "console_errors": [], "app_rendered": False, "missing_tabs": []}
with sync_playwright() as p:
    try:
        browser = p.chromium.launch(channel="chrome", headless=True)
    except Exception:
        browser = p.chromium.launch(headless=True)
    page = browser.new_page(viewport={"width": 1280, "height": 900})
    page.on("console", lambda m: result["console_errors"].append(m.text[:300])
            if m.type == "error" and not m.text.startswith("Failed to load resource") else None)
    page.on("response", lambda r: result["console_errors"].append(f"HTTP {r.status} {r.url[:200]}")
            if r.status >= 400 and not r.url.endswith("favicon.ico") else None)
    page.on("pageerror", lambda e: result["console_errors"].append(str(e)[:300]))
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
    for index, title in enumerate(titles):
        if index:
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
        name = f"tab-{index + 1}.jpg"
        app.screenshot(path=str(out / name), type="jpeg", quality=70)
        result["shots"].append({"name": f"tab {title}", "what": f"the app with the '{title}' tab open", "path": str(out / name)})
    browser.close()
print(json.dumps(result))
"""


def available() -> bool:
    """Playwright importable and a browser to drive (Google Chrome, or Playwright's Chromium)."""
    if os.environ.get("MODULE_FOUNDRY_VISUAL", "on").lower() in ("off", "0", "false"):
        return False
    try:
        import playwright  # noqa: F401
    except ImportError:
        return False
    cache = Path.home() / "Library" / "Caches" / "ms-playwright"
    return CHROME.exists() or any(cache.glob("chromium-*"))


def capture(url: str, out_dir: Path, tab_titles: list[str]) -> dict:
    """Screenshots of the page and each tab. Returns {"shots", "console_errors", "app_rendered", "missing_tabs"} or {"error"}."""
    titles = list(tab_titles[:MAX_TABS]) or [""]
    try:
        done = subprocess.run([sys.executable, "-c", CAPTURE, url, str(out_dir), json.dumps(titles)],
                              capture_output=True, text=True, timeout=TIMEOUT)
    except subprocess.TimeoutExpired:
        return {"error": f"the screenshots took longer than {TIMEOUT}s"}
    if done.returncode != 0:
        return {"error": (done.stderr or done.stdout).strip()[-600:]}
    try:
        return json.loads(done.stdout.strip().splitlines()[-1])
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
