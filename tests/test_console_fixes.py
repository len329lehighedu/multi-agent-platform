"""The console page never strands a person: a run that stopped always shows a card that leads somewhere, a delivered module
with open points is not an error, and a message goes where the person sent it. The page runs in a real browser; the API
is a stub, so what the page does is checked against docs/api-contract.md and nothing else."""

import json
import logging
import re
import tempfile
import threading
import unittest
from contextlib import contextmanager
from pathlib import Path

from module_platform import visual
from module_platform.api import create_app
from test_workflow import PROJECT_ROOT, Tweaked
from werkzeug.serving import make_server

KEEP = {"action": "retry", "label": "Keep going", "hint": "The agents pick up where they stopped."}
HINT = {"action": "retry", "label": "Keep going with a hint", "hint": "Tell the agents what to do differently.", "note": True}
CLOSED = {"kind": "closed", "title": "The platform was closed while the agents were working", "reason": "Nothing is wrong with your request.",
          "detail": "", "actions": [KEEP, HINT]}
OPEN = {"kind": "open_points", "title": "The module is ready; two points need a look", "reason": "You can use it now.", "detail": "", "actions": [
            {"action": "accept", "label": "Keep it as it is", "hint": "Nothing changes."},
            {"action": "retry", "label": "Keep going", "hint": "The Builder works on these points."},
            {"action": "undo", "label": "Undo this change", "hint": "The previous version comes back."},
            {"action": "restart", "label": "Write this part again", "hint": "From the clean module."}],
        "open": [{"test": "test_old", "says": "The legend overlaps the plot.", "before": True},
                 {"test": "test_energy", "says": "The energy drifts by 4 percent in 100 s.", "before": False}]}
GOAL = "Teach the damped pendulum"


class Api:
    """The run behind the page: `on_post` says what a POST does to it."""

    def __init__(self, kind="module", module=True):
        self.run = {"id": "r1", "goal": GOAL, "kind": kind, "status": "active", "messages": [], "events": [], "can_retry": False, "recovery": None}
        self.project = {"id": "p1", "name": "Pendulum", "versions": int(module), "has_module": module, "files": 3, "runs": [],
                        "module_dir": "/tmp/pendulum", "external": False}
        self.posts, self.refuse, self.on_post = [], {}, {}
        self.add("run.created", goal=GOAL, kind=kind)

    def add(self, type_, **data):
        self.run["events"].append({"sequence": len(self.run["events"]) + 1, "type": type_, "created_at": "2026-12-28T10:00:00+00:00", "data": data})
        return self

    def ends(self, status, recovery=None, can_retry=False):
        self.run.update(status=status, recovery=recovery, can_retry=can_retry)
        return self

    def built(self, **data):
        self.add("plan.approved").add("build.completed", version="v1", kind=self.run["kind"], files=["app.py"], **data)
        return self

    def __call__(self, route):
        request = route.request
        path = re.sub(r"^https?://[^/]+/api/v1", "", request.url)
        if request.method == "POST" and path.endswith("/preview"):
            return route.fulfill(json={"state": "stopped", "message": ""})
        if request.method == "POST":
            self.posts.append((path, json.loads(request.post_data or "null")))
            if path in self.refuse:
                return route.fulfill(status=400, json={"error": {"code": "invalid_request", "message": self.refuse[path]}})
            self.on_post.get(path, lambda: None)()
            return route.fulfill(json=self.run)
        if "/events/stream" in path:
            after = int(path.split("after=")[1])
            sent = "".join(f"id: {e['sequence']}\nevent: run_event\ndata: {json.dumps(e)}\n\n" for e in self.run["events"] if e["sequence"] > after)
            return route.fulfill(content_type="text/event-stream", body=sent + ("event: end\ndata: {}\n\n" if self.run["status"] != "active" else ""))
        if path == "/runs/r1":
            return route.fulfill(json=self.run)
        if path == "/projects/p1":
            return route.fulfill(json=self.project)
        if path == "/readiness":
            return route.fulfill(json={"items": [], "missing": [], "ready": {"build": True, "team": True}})
        return route.fulfill(json={"items": [], "state": "stopped", "message": ""})


@unittest.skipUnless(visual.available() and visual.installed_browsers(), "a browser to open the page in")
class ConsoleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from playwright.sync_api import sync_playwright

        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        app = create_app(PROJECT_ROOT, Path(folder.name) / "data", providers={"replay": Tweaked()}, modules_root=Path(folder.name) / "modules")
        log = logging.getLogger("werkzeug")
        cls.addClassCleanup(log.setLevel, log.level)
        log.setLevel(logging.ERROR)
        server = make_server("127.0.0.1", 0, app, threaded=True)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.server_close)
        cls.addClassCleanup(server.shutdown)
        cls.url = f"http://127.0.0.1:{server.server_port}"
        playwright = sync_playwright().start()
        cls.addClassCleanup(playwright.stop)
        cls.browser = playwright.chromium.launch(executable_path=visual.installed_browsers()[0], headless=True)
        cls.addClassCleanup(cls.browser.close)

    @contextmanager
    def page(self, api, run=True):
        page = self.browser.new_page(viewport={"width": 1440, "height": 900})
        page.set_default_timeout(5000)
        problems = []
        page.on("pageerror", lambda error: problems.append(str(error)))
        page.route("**/api/v1/**", api)
        try:
            page.goto(f"{self.url}/?project=p1" + ("&run=r1" if run else ""))
            page.wait_for_selector("#console:not([hidden])")
            yield page
            self.assertEqual(problems, [])
        finally:
            page.close()

    def buttons(self, page):
        return page.locator("#failure-actions button").all_text_contents()

    def reaches(self, page, phase):
        page.wait_for_function("phase => state.phase === phase", arg=phase)

    def says(self, page, selector, text):
        page.wait_for_function("([s, t]) => document.querySelector(s).textContent.includes(t)", arg=[selector, text])

    def write(self, page, text):
        page.fill("#prompt", text)
        page.click("#send")

    # -- a run that is not working is never shown as working ---------------------------------

    def test_a_run_the_platform_was_closed_on_offers_to_keep_going(self):
        for name, api, phase in (("planning", Api(module=False).add("workflow.started", steps=["researcher"]), "failed"),
                                 ("a change", Api().built().add("revision.requested", number=1, request="Make it faster"), "built")):
            with self.subTest(name):
                api.add("run.interrupted", agent_id="builder", message="The platform was closed.").ends("failed", CLOSED, True)
                with self.page(api) as page:
                    self.reaches(page, phase)
                    self.says(page, "#failure-reason", CLOSED["reason"])
                    self.assertEqual(self.buttons(page), ["Keep going", "Keep going with a hint"])
                    self.assertTrue(page.is_enabled("#prompt"))
                    page.get_by_role("button", name="Keep going", exact=True).click()
                    page.wait_for_timeout(100)
                self.assertEqual([path for path, _ in api.posts], ["/runs/r1/retry"])

    def test_a_reopened_run_that_goes_on_after_a_stop_shows_that_it_works(self):
        api = Api().add("plan.approved").add("build.failed", rolled_back=False, reason="x").add("build.continued", after="build.failed")
        with self.page(api) as page:
            self.reaches(page, "running")
            page.wait_for_timeout(300)
            self.assertFalse(page.is_visible("#failure-card"))

    def test_an_event_the_page_does_not_know_never_leaves_it_working(self):
        for card in (CLOSED, None):
            with self.subTest(card=bool(card)):
                api = Api(module=False).add("workflow.started", steps=["researcher"]).add("run.something_new").ends("failed", card, True)
                with self.page(api) as page:
                    self.reaches(page, "failed")
                    self.assertIn("Keep going", self.buttons(page))

    def test_a_card_always_has_something_to_press(self):
        empty = {**CLOSED, "actions": []}
        api = Api(kind="feature").add("plan.approved").add("build.failed", rolled_back=True, reason="x").ends("failed", empty)
        with self.page(api) as page:
            self.says(page, "#failure-title", empty["title"])
            self.assertEqual(self.buttons(page), ["Plan it again"])
            page.click("#failure-actions button")
            self.assertEqual(page.input_value("#prompt"), GOAL)
            self.assertTrue(page.is_checked("input[name=mode][value=feature]"))

    # -- the chat of a stopped run -----------------------------------------------------------

    def sent(self, page, api):
        """The box is empty and the message has left the page (on a busy computer the second comes later)."""
        page.wait_for_function("document.querySelector('#prompt').value === ''")
        for _ in range(100):
            if api.posts:
                return
            page.wait_for_timeout(50)

    def test_a_message_to_a_stopped_run_is_a_hint_to_keep_going_with(self):
        api = Api(kind="feature").add("plan.approved").add("build.failed", rolled_back=True, reason="x").ends("failed", CLOSED, True)
        with self.page(api) as page:
            self.says(page, "#failure-title", CLOSED["title"])
            self.write(page, "x" * 1001)
            self.says(page, "#messages", "up to 1000 characters")
            self.assertEqual(len(page.input_value("#prompt")), 1001)
            self.write(page, "still broken")
            self.sent(page, api)
        self.assertEqual(api.posts, [("/runs/r1/retry", {"note": "still broken"})])

    def test_a_message_to_a_run_that_cannot_go_on_plans_again_with_the_request_it_is_about(self):
        api = Api(kind="feature").add("plan.approved").add("build.failed", rolled_back=True, reason="x")
        api.ends("failed", {**CLOSED, "actions": [{"action": "new_run", "label": "Plan it again with this finding", "hint": "", "prefill": GOAL + "\n\nThe step was too large."}]})
        with self.page(api) as page:
            self.says(page, "#failure-title", CLOSED["title"])
            self.write(page, "still broken")
            self.sent(page, api)
        path, body = api.posts[0]
        self.assertEqual((path, body["mode"], body["setup"]), ("/runs", "feature", True))
        self.assertEqual(body["goal"], GOAL + "\n\nThe step was too large.\n\nstill broken")

    def test_a_refused_action_leaves_the_card_and_the_chat_as_they_were(self):
        card = {**CLOSED, "kind": "tests_fail", "actions": [KEEP]}
        api = Api().add("plan.approved").add("build.failed", rolled_back=False, reason="x").ends("needs_review", card, True)
        api.refuse["/runs/r1/retry"] = "Another run is working on this module."
        with self.page(api) as page:
            self.says(page, "#failure-title", card["title"])
            page.click("#failure-actions button")
            self.says(page, "#messages", "Another run is working")
            self.reaches(page, "built")
            self.assertEqual(self.buttons(page), ["Keep going"])

    # -- a delivered module with open points ---------------------------------------------------

    def open_points(self, kind="module"):
        return Api(kind=kind).built(checks_passed=False, open=OPEN["open"]).ends("ready_for_review", OPEN, True)

    def test_open_points_are_something_to_look_at_not_an_error(self):
        with self.page(self.open_points()) as page:
            self.says(page, "#failure-title", OPEN["title"])
            self.assertEqual(page.evaluate("state.phase"), "built")
            self.assertTrue(page.is_enabled("#prompt"))
            self.assertNotIn("red", page.get_attribute("#failure-card", "class").split())
            self.assertEqual(self.buttons(page), ["Keep it as it is", "Keep going", "Undo this change", "Write this part again"])
            self.assertEqual([" ".join(text.split()) for text in page.locator("#failure-open li").all_text_contents()],
                             ["The energy drifts by 4 percent in 100 s.", "The legend overlaps the plot. older than this request"])

    def test_the_buttons_stay_put_under_the_pointer(self):
        """In use (2026-12-28): the short hint of the pointed button made the card one line lower, the button moved, and the click missed."""
        card = {**OPEN, "actions": [{**OPEN["actions"][1], "hint": "The Builder goes on from here. The module stays usable, and a try that makes it worse is undone. " * 2},
                                    HINT, OPEN["actions"][0]]}
        with self.page(Api().built(checks_passed=False, open=OPEN["open"]).ends("ready_for_review", card, True)) as page:
            self.says(page, "#failure-title", OPEN["title"])
            places = set()
            for button in range(3):
                page.hover(f"#failure-actions button:nth-child({button + 1})")
                places.add(page.locator("#failure-actions").bounding_box()["y"])
            self.assertLess(max(places) - min(places), 2, places)  # a line of text is about 20
            page.locator("#failure-actions button").nth(1).click()
            self.assertTrue(page.is_visible("#failure-note"))

    def test_a_long_list_of_open_points_is_folded(self):
        card = {**OPEN, "open": [{"test": f"t{i}", "says": f"Point {i}.", "before": False} for i in range(8)]}
        with self.page(Api().built(checks_passed=False, open=card["open"]).ends("ready_for_review", card, True)) as page:
            self.says(page, "#failure-title", OPEN["title"])
            self.assertEqual(page.locator("#failure-open li:visible").count(), 5)
            page.get_by_text("Show 3 more").click()
            self.assertEqual(page.locator("#failure-open li:visible").count(), 8)

    def test_keeping_it_as_it_is_closes_the_card(self):
        api = self.open_points()
        api.on_post["/runs/r1/accept"] = lambda: api.add("build.accepted").ends("ready_for_review")
        with self.page(api) as page:
            self.says(page, "#failure-title", OPEN["title"])
            page.get_by_role("button", name="Keep it as it is").click()
            page.wait_for_selector("#failure-card", state="hidden")
            self.assertEqual(page.evaluate("state.phase"), "built")

    def test_undo_names_what_goes_away_and_asks_first(self):
        api = Api().built().add("revision.requested", number=1, request="Add a noise slider")
        api.add("revision.completed", number=1, files=["app.py"], checks_passed=False, open=OPEN["open"]).ends("ready_for_review", OPEN, True)
        api.on_post["/runs/r1/undo"] = lambda: api.add("build.undone").ends("ready_for_review")
        with self.page(api) as page:
            self.says(page, "#failure-title", OPEN["title"])
            asked = []
            page.once("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
            page.get_by_role("button", name="Undo this change").click()
            self.assertIn("Add a noise slider", asked[0])
            self.assertEqual(api.posts, [])
            page.once("dialog", lambda dialog: dialog.accept())
            page.get_by_role("button", name="Undo this change").click()
            page.wait_for_selector("#failure-card", state="hidden")
            self.assertEqual(page.evaluate("state.phase"), "built")
        self.assertEqual([path for path, _ in api.posts], ["/runs/r1/undo"])

    def test_writing_a_part_again_asks_for_a_restart(self):
        api = self.open_points()
        api.on_post["/runs/r1/retry"] = lambda: api.add("build.retried").ends("active")
        with self.page(api) as page:
            self.says(page, "#failure-title", OPEN["title"])
            page.get_by_role("button", name="Write this part again").click()
            self.reaches(page, "running")
        self.assertEqual(api.posts, [("/runs/r1/retry", {"restart": True})])

    # -- a message does what is selected -------------------------------------------------------

    def created(self, api):
        return next(body for path, body in api.posts if path == "/runs")

    def test_change_this_module_is_sent_as_a_direct_change(self):
        api = Api(kind="change")
        with self.page(api, run=False) as page:
            self.assertTrue(page.is_checked("input[name=mode][value=change]"))
            self.write(page, "Make the plot title larger")
            self.sent(page, api)
        self.assertEqual((self.created(api)["mode"], self.created(api)["setup"]), ("change", False))

    def test_new_feature_and_plan_it_again_are_planned_first(self):
        api = Api().built().ends("ready_for_review")
        with self.page(api) as page:
            self.reaches(page, "built")
            page.check("input[name=mode][value=feature]", force=True)
            self.write(page, "Add a tab about noise")
            self.sent(page, api)
        self.assertEqual((self.created(api)["mode"], self.created(api)["setup"]), ("feature", True))
        api = Api(kind="feature").add("plan.approved").add("build.failed", rolled_back=True, reason="x")
        api.ends("failed", {**CLOSED, "actions": [{"action": "new_run", "label": "Plan it again with this finding", "hint": "", "prefill": "Finding"}]})
        with self.page(api) as page:
            self.says(page, "#failure-title", CLOSED["title"])
            page.click("#failure-actions button")
            page.click("#send")
            self.sent(page, api)
        self.assertEqual((self.created(api)["goal"], self.created(api)["mode"], self.created(api)["setup"]), ("Finding", "feature", True))

    # -- stopping at a threshold -----------------------------------------------------------------

    def test_stop_says_what_really_happens_to_the_module(self):
        for kind, true, untrue in (("feature", "goes back to how it was", "files are kept"), ("module", "files are kept", "goes back")):
            with self.subTest(kind):
                api = Api(kind=kind).add("plan.approved").add("criterion.question", criterion_id="C1", statement="s", measured="4", current="3", proposed="5", reason="r")
                with self.page(api.ends("awaiting_user")) as page:
                    self.reaches(page, "criterion")
                    asked = []
                    page.once("dialog", lambda dialog: (asked.append(dialog.message), dialog.dismiss()))
                    page.click("#criterion-stop")
                    self.assertIn(true, asked[0])
                    self.assertNotIn(untrue, asked[0])


if __name__ == "__main__":
    unittest.main()
