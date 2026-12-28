"""A newcomer's first hour, in a real browser: start the platform, make a module from one sentence, look at it, run the download.

GitHub runs this on Windows, macOS and Linux (`.github/workflows/tests.yml`), because the platform is written on one Mac and a
friend's Windows computer was the first to show that this is not enough. It uses the recorded demo: no key and no paid calls.

    python run.py --port 8169        in one terminal, with MODULE_FOUNDRY_DATA set to an empty folder
    .venv/bin/python scripts/walk_through.py http://127.0.0.1:8169 <folder for the pictures>
"""

import io
import os
import platform
import re
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

from playwright.sync_api import Error as PlaywrightError, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from module_platform import visual  # noqa: E402

BUILD_MINUTES = 12


def main(base: str, out: Path) -> None:
    out.mkdir(parents=True, exist_ok=True)
    errors, started = [], time.time()
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=next(iter(visual.installed_browsers()), None), headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 900}, locale="en-US")
        page.on("pageerror", lambda error: errors.append(str(error)))

        def picture(name):
            page.screenshot(path=str(out / f"{name}.png"))
            print(f"{time.time() - started:5.0f} s  {name}", flush=True)

        def press_when_there(selector, minutes, name):
            """Wait for a button, or stop with what the screen says when the run stopped instead."""
            until = time.time() + minutes * 60
            while not page.locator(selector).is_visible():
                failure = page.locator("#failure-card")
                if time.time() > until or (failure.count() and failure.is_visible()):
                    picture("stopped")
                    raise SystemExit(f"before {name}: {page.locator('#chat').inner_text()[-1500:]}")
                page.wait_for_timeout(500)
            picture(name)
            page.locator(selector).click()

        page.goto(base)
        page.locator("#computer").wait_for(timeout=60_000)  # the platform has looked at this computer
        print("this computer:", page.locator("#computer-count").inner_text(), flush=True)
        if page.locator("#computer-dialog").is_visible():  # it opens by itself when something is missing
            picture("0-this-computer")
            page.locator("#computer-close").click()
        page.get_by_role("button", name="New module").first.click()
        page.locator("#project-name").fill(f"Falling Bodies {os.getpid()}")
        page.get_by_role("button", name="Create", exact=True).click()
        page.locator("#prompt").fill("How fast do things fall? For first-year students.")
        picture("1-request")
        page.get_by_role("button", name="Send").click()
        press_when_there("#brief-confirm", 2, "2-brief")
        press_when_there("#approve", 3, "3-plan")
        frame = page.frame_locator("#module-frame")
        try:
            frame.locator(".bk-Tabs, .bk-Figure").first.wait_for(timeout=BUILD_MINUTES * 60_000)
        except PlaywrightError:
            picture("stopped")
            raise SystemExit(f"no module on the screen: {page.locator('#chat').inner_text()[-1500:]}\n{page.locator('#panel-module').inner_text()[-800:]}")
        page.wait_for_timeout(1500)
        picture("4-module")
        preview = page.locator("#module-frame").get_attribute("src")
        project = dict(parse_qsl(urlsplit(page.url).query))["project"]
        browser.close()
    if errors:
        raise SystemExit(f"errors in the browser: {errors}")
    looked = visual.capture(preview, out / "agents-look", [])  # the platform's own look at a module after a real build
    if looked.get("error") or not looked["app_rendered"] or not looked["shots"]:
        raise SystemExit(f"the browser check does not work here: {looked}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(f"{base}/api/v1/projects/{project}/download").read())).extractall(folder)
        module = next(Path(folder).glob("**/flask_app.py")).parent
        print("the download:", sorted(f.name for f in module.iterdir()))
        run_download(module)
    told("notice", f"Module built, shown, checked, downloaded and run in {time.time() - started:.0f} s on {platform.platform()} ({platform.machine()}), Python {platform.python_version()}")


def run_download(module: Path) -> None:
    """`python flask_app.py` in the unpacked folder, as command.txt says."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    log = module / "log.txt"
    with open(log, "wb") as out:
        process = subprocess.Popen([sys.executable, "flask_app.py"], cwd=module, stdout=out, stderr=out, env={**os.environ, "PORT": str(port), "BROWSER": "true"})
    try:
        for _ in range(120):
            try:
                page = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=60).read().decode()
                script = re.search(r'src="(http://[^"]*autoload\.js[^"]*)"|"(http://[^"]*autoload\.js[^"]*)"', page)
                if script and urllib.request.urlopen((script[1] or script[2]).replace("&amp;", "&"), timeout=60).status == 200:
                    return
            except OSError:
                time.sleep(0.5)
        raise SystemExit("the downloaded module did not answer: " + log.read_text(encoding="utf-8", errors="replace")[-1500:])
    finally:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True)
        process.terminate()
        process.wait(20)


def told(kind: str, text: str) -> None:
    """On GitHub the page of the run shows this without signing in."""
    print(f"::{kind} title=Walk through::" + text.replace("%", "%25").replace("\n", "%0A") if os.environ.get("GITHUB_ACTIONS") else text, flush=True)


if __name__ == "__main__":
    try:
        main(sys.argv[1].rstrip("/"), Path(sys.argv[2]))
    except (Exception, SystemExit) as error:
        told("error", f"{platform.platform()}, Python {platform.python_version()}: {error}"[:3500])
        sys.exit(1)
