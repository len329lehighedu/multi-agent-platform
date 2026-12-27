"""The problem report must help, and must never leak a key or a person's folder."""

import unittest
from pathlib import Path

from module_platform import diagnostics
from test_build import BROKEN, ENGINE, Scripted, reply
from test_workflow import Helpers


class ProblemReportTests(Helpers):
    def test_a_failed_run_is_explained_in_one_file(self):
        client, run_id, _ = self.run_to_end(Scripted(on_repair=lambda _t: reply({ENGINE: BROKEN})))
        builder = client.application.extensions["module_foundry"]["builder"]
        run = builder.store.get(run_id)
        run.append_event("build.checks", {"label": "build", "round": 0, "passed": False, "counts": {"FAIL": 1},
                                          "output": f"FAIL: test_x\nCLAUDE_API_KEY=sk-ant-api03-abcdefghijkl at {Path.home()}/work/x.py"})
        run.append_event("build.failed", {"reason": "A few tests still fail."})
        run.status = "needs_review"
        builder.store.save(run)
        response = client.get(f"/api/v1/runs/{run_id}/problem-report")
        text = response.get_data(as_text=True)
        self.assertEqual(response.status_code, 200)
        self.assertIn(f"problem-report-{run_id[:8]}.md", response.headers["Content-Disposition"])
        for expected in ("What was asked", "FAIL: test_x", "a few tests still fail", "build.failed", "Platform version", "browser check", "~/work/x.py"):
            self.assertIn(expected.lower(), text.lower())
        self.assertNotIn("sk-ant", text)
        self.assertNotIn(str(Path.home()), text)

    def test_unknown_run_is_404(self):
        client, _, _ = self.run_to_end(Scripted())
        self.assertEqual(client.get("/api/v1/runs/" + "0" * 32 + "/problem-report").status_code, 404)

    def test_secrets_are_removed_and_ordinary_text_is_not(self):
        for secret in ("sk-ant-api03-AbCdEf123456", "ghp_abcdefghijklmnop1234", "github_pat_11ABCDEFG0abcdefghij", "https://bob:hunter22@github.com/t/r",
                       'api_key="abcd1234efgh"', "password: correcthorse"):
            self.assertIn("[removed]", diagnostics.redact("x " + secret), secret)
        for plain in ("tolerance 0.15 at tests/test_engine.py:28", "https://github.com/team/gas-laws", "input_tokens=1200", "the token budget"):
            self.assertEqual(diagnostics.redact(plain), plain)


if __name__ == "__main__":
    unittest.main()
