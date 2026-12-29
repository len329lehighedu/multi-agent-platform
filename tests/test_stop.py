"""The person can stop the agents. Without it a wrong request cost ten minutes and its money before anything could be said (2026-12-28)."""

import threading
import unittest

from test_build import ENGINE, Scripted, reply
from test_workflow import Helpers


class Waits(Scripted):
    """Waits inside the call named `at` until the test lets it go on, as a slow model does."""

    def __init__(self, at, **handlers):
        super().__init__(**handlers)
        self.at, self.reached, self.go = at, threading.Event(), threading.Event()

    def generate(self, request):
        if request.metadata.get("key") == self.at:
            self.reached.set()
            self.go.wait(20)
        return super().generate(request)


class Stopping(Helpers):
    def begin(self, provider, goal="Discover equations"):
        client = self.make_client({"fake": provider})
        run_id = client.post("/api/v1/runs", json={"goal": goal}).get_json()["id"]
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": goal})
        return client, run_id

    def stop(self, client, run_id, provider):
        self.assertTrue(provider.reached.wait(20))
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/stop").status_code, 202)
        calls = len(provider.requests)
        provider.go.set()
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["events"][-1]["type"], "run.interrupted", [(e["type"], str(e["data"])[:150]) for e in run["events"][-7:]])
        self.assertEqual(run["recovery"]["title"], "You stopped the agents")
        self.assertLessEqual(len(provider.requests) - calls, 2)  # only the call they were in (the replay notes it twice)
        return run

    def test_a_plan_is_stopped_and_goes_on_later(self):
        provider = Waits("research_brief")
        client, run_id = self.begin(provider)
        if self.wait_for(client, run_id, provider) == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
        run = self.stop(client, run_id, provider)
        self.assertEqual([a["action"] for a in run["recovery"]["actions"]], ["retry", "retry", "new_run"])
        provider.at = ""
        self.assertEqual(client.post(f"/api/v1/runs/{run_id}/retry", json={}).status_code, 202)
        run = self.wait_settled(client, run_id)
        self.assertEqual(run["status"], "ready_for_review", [(e["type"], str(e["data"])[:200]) for e in run["events"][-3:]])

    def wait_for(self, client, run_id, provider):
        while not provider.reached.is_set():
            status = client.get(f"/api/v1/runs/{run_id}").get_json()["status"]
            if status != "active":
                return status
        return "active"

    def test_a_stopped_change_leaves_the_module_as_it_was(self):
        provider = Waits("file_set:repair", on_revision=lambda _t: reply({ENGINE: "def fit_line(xs, ys):\n    return 0.0, 0.0\n"}))
        client, run_id = self.begin(provider)
        if self.wait_settled(client, run_id)["status"] == "awaiting_user":
            client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use built-in systems"})
            self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.wait_settled(client, run_id)
        text = lambda: client.get(f"/api/v1/runs/{run_id}/files/{ENGINE}").get_data(as_text=True)
        before = text()
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "Use another fit"})
        run = self.stop(client, run_id, provider)
        self.assertEqual(text(), before)
        self.assertIn("back to its previous version", run["recovery"]["reason"])
        self.assertIn("change", [a["action"] for a in run["recovery"]["actions"]])

    def test_nothing_to_stop_is_said(self):
        client, run_id = self.begin(Scripted())
        self.wait_settled(client, run_id)
        response = client.post(f"/api/v1/runs/{run_id}/stop")
        self.assertEqual(response.status_code, 400)


if __name__ == "__main__":
    unittest.main()
