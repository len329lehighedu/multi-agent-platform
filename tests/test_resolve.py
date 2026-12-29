"""Both changed the same lines: the agents combine them, or nothing changes.

A student who never resolved a conflict was told to open an editor and "decide what to keep" (design review, 2026-12-27)."""

import json
import subprocess
import sys
from unittest import mock

from module_platform import combine_versions
from module_platform.providers.base import ModelResponse, ProviderError
from test_module_folders import git
from test_team import TeamCase
from test_workflow import Tweaked

START = "def a():\n    return 1\n\n\nITEMS = [a]\n"
ALICE = "def a():\n    return 1\n\n\ndef alice_part():\n    return 'alice'\n\n\nITEMS = [a, alice_part]\n"
BOB = "def a():\n    return 1\n\n\ndef bob_part():\n    return 'bob'\n\n\nITEMS = [a, bob_part]\n"
BOTH = ALICE.replace("ITEMS = [a, alice_part]", "def bob_part():\n    return 'bob'\n\n\nITEMS = [a, alice_part, bob_part]")
PATH = "engine/items.py"
ITEMS_TEST = {"tests/test_items.py": "import unittest\nfrom engine.items import ITEMS\nclass T(unittest.TestCase):\n    def test_items(self):\n        self.assertIn(len(ITEMS), (2, 3))\n"}


class Combining(Tweaked):
    def __init__(self, *answers):
        super().__init__()
        self.answers, self.asked = list(answers), []

    def generate(self, request):
        if request.metadata.get("key") != "combine_versions":
            return super().generate(request)
        self.asked.append(request)
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        files = answer if isinstance(answer, dict) else {PATH: answer}
        data = {"message": "Combined.", "artifact": {"files": [{"path": path, "content": content} for path, content in files.items()], "choices": ["The list holds both parts."]}}
        return ModelResponse(text=json.dumps(data), structured_output=data, usage={})


def quick_checks(module, only=None, python=None):
    """The one test that matters here, instead of the whole module's checks (the first test runs those for real)."""
    if not (module / "tests/test_items.py").is_file():
        return {"passed": True, "output": "", "tests": []}
    done = subprocess.run([sys.executable, "-m", "unittest", "tests.test_items"], cwd=module, capture_output=True, text=True)
    return {"passed": done.returncode == 0, "output": done.stderr, "tests": []}


class ResolveTests(TeamCase):
    def clash(self, *answers, extra=None, quick=True):
        """Alice and Bob changed the same lines and Bob's work is merged; Alice is on her branch."""
        if quick:
            patch = mock.patch("module_platform.build.ModuleBuilder._run_checks", side_effect=quick_checks)
            patch.start()
            self.addCleanup(patch.stop)
        provider = Combining(*answers)
        alice, bob = self.member("Alice", provider), self.member("Bob")
        self.published(alice)
        alice.write({PATH: START})
        alice.share([PATH], "Items", mode="direct")
        self.cloned(bob)
        alice.write({PATH: ALICE})
        bob.write({PATH: BOB, **(extra or {})})
        alice.share([PATH], "Add Alice's part")
        self.merge_on_github(bob.share([PATH, *(extra or {})], "Add Bob's part")["work_branch"])
        state = alice.state()
        self.assertEqual((state["mergeable"], state["actions"]["resolve"]["ok"]), (False, True), state["actions"])
        self.assertIn("agents can combine", state["actions"]["combine"]["why"])
        return alice, provider

    def unchanged(self, alice, head):
        self.assertEqual((alice.folder / PATH).read_text(), ALICE)
        self.assertEqual(git(alice.folder, "rev-parse", "HEAD"), head)
        self.assertEqual(git(alice.folder, "status", "--porcelain"), "")
        self.assertEqual(git(alice.folder, "worktree", "list").count("\n"), 1)

    def test_the_agents_keep_both_parts_and_the_pull_request_goes_on(self):
        alice, provider = self.clash(BOTH, quick=False)
        branch = alice.branch()
        done = alice.team("/resolve")
        self.assertEqual((alice.folder / PATH).read_text(), BOTH)
        self.assertTrue(done["done"]["checks"]["passed"])
        self.assertEqual(done["done"]["choices"], ["The list holds both parts."])
        self.assertEqual((alice.branch(), done["behind"], done["conflicts"], done["changes"]), (branch, 0, [], []))
        self.assertEqual(git(alice.folder, "worktree", "list").count("\n"), 1)
        asked = provider.asked[0].messages[0]["content"]
        self.assertIn("MINE: Add Alice's part", asked)
        self.assertIn("Add Bob's part", asked)
        self.assertEqual(provider.asked[0].metadata["tier"], "strong")
        self.assertEqual(alice.share([], "")["work_branch"], branch)
        self.merge_on_github(branch, squash=True)
        alice.team("/pull")
        self.assertEqual((alice.folder / PATH).read_text(), BOTH)

    def test_losing_a_teammates_part_is_not_accepted(self):
        alice, provider = self.clash(ALICE, BOTH)
        self.assertEqual(alice.team("/resolve")["done"]["action"], "resolve")
        self.assertIn("bob_part, which THEIRS added, is missing", provider.asked[1].messages[2]["content"])

    def test_when_it_cannot_be_done_nothing_changed(self):
        for answers in ((ALICE, ALICE), (ProviderError("No credit left"),), (BOTH.replace("return 'bob'", "return ("), BOTH + "<<<<<<< HEAD\n")):
            with self.subTest(answers=str(answers)[:30]):
                self.setUp()
                alice, _ = self.clash(*answers)
                head = git(alice.folder, "rev-parse", "HEAD")
                refused = alice.team("/resolve", status=409)
                self.assertIn("Nothing was changed", alice.refused(refused))
                self.assertEqual(refused["error"]["files"], [PATH])
                self.unchanged(alice, head)

    def test_a_combination_that_fails_the_checks_is_tried_once_more_then_left(self):
        alice, provider = self.clash(BOTH + "\nassert len(ITEMS) == 2\n", BOTH, extra=ITEMS_TEST)
        self.assertTrue(alice.team("/resolve")["done"]["checks"]["passed"])
        self.assertIn("failed the module's checks", provider.asked[1].messages[0]["content"])
        self.assertNotIn("assert len", (alice.folder / PATH).read_text())
        self.setUp()
        bad = BOTH + "\nassert len(ITEMS) == 2\n"
        alice, _ = self.clash(bad, bad, extra=ITEMS_TEST)
        head = git(alice.folder, "rev-parse", "HEAD")
        done = alice.team("/resolve")["done"]  # not a dead end: the Builder goes on from both parts, and nothing is shared before that
        self.assertFalse(done["checks"]["passed"])
        self.assertIn("Ask the Builder to fix it before you share", done["message"])
        self.assertTrue(done["request"])
        self.assertNotEqual(git(alice.folder, "rev-parse", "HEAD"), head)

    def test_a_test_that_says_mine_is_the_last_is_corrected(self):
        """Live, 2026-12-29: each of four students' tests said that their own tab was the last, and the agents could not touch that test."""
        last = ("import unittest\nfrom engine.items import ITEMS\nclass T(unittest.TestCase):\n    def test_items(self):\n        self.assertEqual(ITEMS[-1].__name__, 'bob_part')\n"
                "    def test_first(self):\n        self.assertEqual(ITEMS[0](), 1)\n")
        mine_last = BOTH.replace("alice_part, bob_part]", "bob_part, alice_part]")
        fair = last.replace("assertEqual(ITEMS[-1].__name__, 'bob_part')", "assertIn('bob_part', [i.__name__ for i in ITEMS])")
        path = "tests/test_items.py"
        alice, provider = self.clash(mine_last, {PATH: mine_last, path: fair}, extra={path: last})
        done = alice.team("/resolve")["done"]
        self.assertTrue(done["checks"]["passed"])
        self.assertIn(last, provider.asked[1].messages[0]["content"])
        self.assertEqual((alice.folder / path).read_text(), fair)
        # A test that comes back without what it checked is put back as it was; the student gets the rest and the change to ask for.
        for loose in (last.replace("        self.assertEqual(ITEMS[-1].__name__, 'bob_part')\n", "        pass\n"), fair.replace("ITEMS[0](), 1", "1, 1"), last[:last.index("    def test_items")] + "    pass\n"):
            with self.subTest(loose=loose[-80:]):
                self.setUp()
                alice, _ = self.clash(mine_last, {PATH: mine_last, path: loose}, extra={path: last})
                done = alice.team("/resolve")["done"]
                self.assertEqual((alice.folder / path).read_text(), last)
                self.assertIn("Ask the Builder to fix it before you share", done["message"])

    def test_nothing_to_resolve_or_unshared_work_is_said_plainly(self):
        alice, _ = self.clash(BOTH)
        alice.write({"engine/other.py": "X = 1\n"})
        self.assertIn("not shared yet", alice.refused(alice.team("/resolve", status=409)))
        eve = self.member("Eve")
        project = eve.call("POST", "/projects", {"name": "Alone"}, 201)["id"]
        self.assertIn("lives only on this computer", eve.call("GET", f"/projects/{project}/team")["actions"]["resolve"]["why"])


    def test_two_additions_in_one_place_need_no_agent(self):
        """Live: three people each added a method to one class and a name to one import line; Git called it a conflict."""
        start = "from engine import data\n\n\nclass Engine:\n    def fit(self):\n        return data.X\n"
        one = start.replace("import data", "import cv, data") + "\n    def folds(self):\n        return cv.K\n"
        two = start.replace("import data", "import data, qq") + "\n    def residuals(self):\n        return qq.R\n"
        with mock.patch.dict(globals(), {"START": start, "ALICE": one, "BOB": two}):
            alice, provider = self.clash()  # no answer scripted: a call would fail
            done = alice.team("/resolve")["done"]
        self.assertEqual(provider.asked, [])
        self.assertIn("You both only added things", done["message"])
        self.assertEqual((alice.folder / PATH).read_text(), start.replace("import data", "import cv, data, qq")
                         + "\n    def folds(self):\n        return cv.K\n\n    def residuals(self):\n        return qq.R\n")


class BothAddedTests(TeamCase):
    def test_what_code_may_keep_together_and_what_someone_must_decide(self):
        both = combine_versions.both_added
        self.assertIsNone(both(PATH, START, ALICE, BOB))  # a list both changed: an agent's work
        base = "def a():\n    return 1\n"
        self.assertIsNone(both("a.py", base, base + "\ndef b():\n    return 2\n", base + "\ndef b():\n    return 3\n"))  # the same name twice
        self.assertIsNone(both("a.py", base, base.replace("1", "2"), base.replace("1", "3")))
        self.assertIsNone(both("a.py", base, base.replace("    return", "    x = 5\n    return"), base.replace("    return", "    x = 6\n    return")))
        self.assertIsNone(both("a.py", "import data\n", "import cv\n", "import data, qq\n"))  # one removed an import
        page = "<div>\n<p>start</p>\n</div>\n"
        kept = both("a.html", page, page.replace("</div>", "<p>mine</p>\n</div>"), page.replace("</div>", "<p>theirs</p>\n</div>"))
        self.assertLess(kept.index("mine"), kept.index("theirs"))
        self.assertTrue(kept.endswith("</div>\n"))
        self.assertIsNone(both("a.html", page, page.replace("</div>", "<section>\n</div>"), page.replace("</div>", "<p>theirs</p>\n</div>")))
        self.assertIsNone(both("a.css", "a {}\n", "a {}\nb {}\n", "a {}\nc {}\n"))


class LostWork(TeamCase):
    def test_what_counts_as_lost(self):
        self.assertEqual(combine_versions.lost(PATH, START, ALICE, BOB, BOTH), [])
        self.assertTrue(combine_versions.lost(PATH, START, ALICE, BOB, BOB))
        page = "\n".join(f"<p>line number {i}</p>" for i in range(6))
        self.assertTrue(combine_versions.lost("templates/fragment/a.html", "", page, "<p>other text here</p>", "<p>other text here</p>"))
        self.assertEqual(combine_versions.lost("a.html", "", page, "<p>other text here</p>", page + "<p>other text here</p>"), [])


if __name__ == "__main__":
    import unittest
    unittest.main()
