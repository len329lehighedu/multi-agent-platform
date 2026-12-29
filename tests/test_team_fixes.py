"""The team's shared version can fail its own checks: two pull requests that each worked alone can disagree once both are merged.

Nobody was told (audit, 2026-12-28): Get latest said "You have the latest", then everybody's share was refused for a test that was
not theirs, and "Let the agents combine them" paid the model twice on every press and always ended in a refusal."""

import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from module_platform import team
from module_platform.layout import CONTROLS_FAIL, find_entry
from test_module_folders import git
from test_resolve import ALICE, BOB, BOTH, PATH, START, Combining
from test_team import TeamCase

VAL = "def v():\n    return 1\n"
TWO = "def v():\n    return 2\n"


def test_of(name, value, module="engine.val", call="v()"):
    function = call.split("(")[0]
    return f"import unittest\nfrom {module} import {function}\nclass T(unittest.TestCase):\n    def test_{name}(self):\n        self.assertEqual({call}, {value})\n"


class Merging(TeamCase):
    """Alice published; what reaches `main` through GitHub is pushed from a clone of its own, so it can disagree."""

    def on_main(self, files, message="Merged on GitHub"):
        work = Path(tempfile.mkdtemp(dir=self.home))
        git(self.home, "clone", "-q", str(self.github), str(work))
        for path, content in files.items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_text(content, encoding="utf-8")
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", message)
        git(work, "push", "-q", "origin", "HEAD:main")

    def red_main(self):
        """One pull request changed the value, the other tested the value it had."""
        self.on_main({"engine/val.py": TWO, "tests/test_val.py": test_of("val", 2)}, "The value is 2")
        self.on_main({"tests/test_ten.py": test_of("ten", 1)}, "Test the value")

    def pull_request_text(self, member):
        return parse_qs(urlsplit(member.state()["pull_request"]["url"]).query)["body"][0]

    def events(self, member, *facts, kind="revision.completed"):
        """The member's last build or change, as the Builder records it."""
        run = member.call("POST", "/runs", {"goal": "A change", "project_id": member.project, "mode": "change"}, 201)["id"]
        store = member.app.extensions["module_foundry"]["orchestrator"].store
        record = store.get(run)
        for data in facts:
            record.append_event(kind, data)
        store.save(record)


class RedMain(Merging):
    def setUp(self):
        super().setUp()
        self.alice = self.member("Alice")
        self.published(self.alice)

    def test_get_latest_says_which_checks_fail_and_offers_a_change(self):
        self.on_main({"engine/val.py": VAL})
        fine = self.alice.team("/pull")["done"]
        self.assertEqual((fine["message"], fine["checks"]["passed"], fine["failing"], fine["request"]), ("You have the latest: 1 file changed.", True, [], None))
        self.red_main()
        done = self.alice.team("/pull")
        self.assertEqual((done["behind"], self.alice.folder.joinpath("engine/val.py").read_text()), (0, TWO))
        told = done["done"]
        self.assertTrue(told["message"].startswith("You have the latest: 3 files changed."), told["message"])
        self.assertIn("test_ten", told["message"])
        self.assertNotIn("test_val ", told["message"])
        self.assertIn("nobody's fault", told["message"])
        self.assertEqual(len(told["failing"]), 1)
        self.assertTrue(told["request"].startswith("Make these tests agree with what the module does now: test_ten"), told["request"])
        self.assertFalse(told["checks"]["passed"])

    def test_checks_that_cannot_run_do_not_stop_get_latest(self):
        self.on_main({"engine/val.py": VAL})
        with mock.patch("module_platform.build.ModuleBuilder._run_checks", side_effect=OSError("no python")):
            done = self.alice.team("/pull")["done"]
        self.assertIn("You have the latest", done["message"])
        self.assertIn("could not be run", done["message"])

    def test_a_package_this_computer_lacks_is_not_called_a_disagreement(self):
        needs = "import rarepackage_xyz\n\ndef v():\n    return 1\n"
        self.on_main({"engine/val.py": needs, "tests/test_val.py": test_of("val", 1), "requirements.txt": "rarepackage_xyz\n"})
        done = self.alice.team("/pull")["done"]
        self.assertIn("does not have rarepackage_xyz", done["message"])
        self.assertIn("pip install -r requirements.txt", done["message"])
        self.assertEqual((bool(done["failing"]), done["request"]), (True, None))  # the page keeps the message, without the button

    def test_sharing_is_refused_only_for_what_the_team_does_not_have(self):
        self.red_main()
        alice = self.alice
        alice.team("/pull")
        alice.write({"README.md": "# New words\n"})
        done = alice.share(["README.md"], "Better words", title="Better words", description="Clearer.")
        self.assertIn("test_ten", done["done"]["message"])
        self.assertIn("team's version", done["done"]["message"])
        text = self.pull_request_text(alice)
        self.assertIn("Already failing in the team's version", text)
        self.assertIn("test_ten", text)
        self.assertTrue(text.endswith("Clearer."), text)
        # A failure of her own is still refused, and only hers is called hers.
        alice.write({"tests/test_mine.py": test_of("mine", 7)})
        refused = alice.share(["tests/test_mine.py"], "Mine", 409)["error"]
        self.assertEqual((refused["code"], [n.split()[0] for n in refused["failing"]]), ("checks_failed", ["test_mine"]))
        first, _, rest = refused["message"].partition("Already failing")
        self.assertIn("test_mine", first)
        self.assertNotIn("test_ten", first)
        self.assertIn("test_ten", rest)
        self.assertEqual(git(alice.folder, "worktree", "list").count("\n"), 1)

    def test_a_failure_the_team_repaired_since_is_not_blamed_on_who_started_before(self):
        self.red_main()
        alice = self.alice
        alice.team("/pull")
        self.on_main({"tests/test_ten.py": test_of("ten", 2)}, "Repaired")
        alice.write({"README.md": "# New words\n"})
        self.assertEqual(alice.share(["README.md"], "Better words")["done"]["action"], "share")

    def test_an_app_that_no_longer_opens_is_refused_even_when_the_teams_tests_fail(self):
        self.red_main()
        alice = self.alice
        alice.team("/pull")
        entry = find_entry(alice.folder)
        alice.write({entry: (alice.folder / entry).read_text() + "\nraise RuntimeError('broken')\n"})
        refused = alice.share([entry], "Broken", 409)["error"]
        self.assertEqual(refused["code"], "checks_failed")
        self.assertIn("does not open", refused["message"])

    def test_combining_says_whose_failures_they_are(self):
        alice = self.alice
        alice.write({"README.md": "# Mine\n"})
        alice.share(["README.md"], "Mine")
        self.red_main()
        done = alice.team("/combine")["done"]
        self.assertNotIn("together they fail", done["message"])
        self.assertIn("test_ten", done["message"])
        self.assertIn("team's version", done["message"])
        self.assertIn("test_ten", done["request"])
        alice.share([], "")  # nothing of hers fails

    def test_combining_two_that_disagree_names_the_test(self):
        alice = self.alice
        self.on_main({"engine/val.py": VAL})
        alice.team("/pull")
        alice.write({"tests/test_mine.py": test_of("mine", 1)})
        alice.share(["tests/test_mine.py"], "Mine")
        self.on_main({"engine/val.py": TWO})
        done = alice.team("/combine")["done"]
        self.assertIn("together they fail", done["message"])
        self.assertIn("test_mine", done["message"])


class AgentsCombineOnARedMain(Merging):
    def clash(self, *answers, **extra):
        provider = Combining(*answers)
        alice = self.member("Alice", provider)
        self.published(alice)
        alice.write({PATH: START})
        alice.share([PATH], "Items", mode="direct")
        alice.write({PATH: ALICE, **extra})
        self.events(alice, {"checks_passed": False, "open": [{"test": "test_mine", "says": "7 is not 1", "before": False}]})
        alice.share([PATH, *extra], "Add Alice's part", share_anyway=True)
        self.on_main({PATH: BOB, "engine/val.py": TWO, "tests/test_ten.py": test_of("ten", 1)}, "Add Bob's part")
        self.assertTrue(alice.state()["actions"]["resolve"]["ok"])
        return alice, provider

    def test_the_model_is_not_paid_twice_for_the_teams_own_failure(self):
        alice, provider = self.clash(BOTH)
        done = alice.team("/resolve")["done"]
        self.assertEqual(len(provider.asked), 1)
        self.assertEqual((alice.folder / PATH).read_text(), BOTH)
        self.assertIn("test_ten", done["message"])
        self.assertNotIn("checks pass", done["message"])
        self.assertIn("test_ten", done["request"])

    def test_open_points_of_ones_own_version_do_not_stop_it_either(self):
        alice, provider = self.clash(BOTH, **{"tests/test_mine.py": test_of("mine", 7, "engine.items", "a()")})
        done = alice.team("/resolve")["done"]
        self.assertEqual(len(provider.asked), 1)
        self.assertIn("test_mine", done["message"])

    def test_a_failure_the_combination_made_is_tried_again_and_then_left_for_the_builder(self):
        bad = BOTH + "\nassert len(ITEMS) == 2\n"
        items = {"tests/test_items.py": test_of("items", 1, "engine.items", "a()")}
        alice, provider = self.clash(bad, bad, **items)
        done = alice.team("/resolve")["done"]
        self.assertEqual(len(provider.asked), 2)
        self.assertRegex(done["message"], r"as they did before you combined: test_ten[^.]*\..*Together they fail the module's checks: test_items")
        self.assertIn("Ask the Builder to fix it before you share", done["message"])
        self.assertIn("test_items", done["request"])
        self.assertEqual((alice.folder / PATH).read_text(), bad)
        self.assertEqual(alice.share([], "Both", 409)["error"]["code"], "checks_failed")  # nothing of it reaches the team


class WhatFails(unittest.TestCase):
    def test_a_tab_that_stops_is_named_as_that(self):
        """Eve was told that "the checks could not run to the end", when a tab stopped after another one's button (live, 2026-12-29)."""
        said = lambda output: team.TeamService._failing(Path("nowhere"), {"passed": False, "output": output, "tests": [{"name": "test_a", "where": "T", "status": "ok"}]})
        with mock.patch.object(team, "opens", return_value={"passed": True}):
            stops, cut = said(f"{CONTROLS_FAIL}\n- Tab 'Predict', opened after 'Train'"), said("")
        self.assertIn("going through the tabs", " ".join(stops))
        self.assertIn("goes from tab to tab", team._repair(stops))
        self.assertEqual(cut, {team.NOT_RUNNING})


class OpenPoints(Merging):
    POINT = {"test": "test_mine", "says": "The energy is 7 percent too high", "before": False}

    def setUp(self):
        super().setUp()
        self.alice = self.member("Alice")
        self.published(self.alice)
        self.alice.write({"engine/val.py": VAL, "tests/test_mine.py": test_of("mine", 7)})
        self.files = ["engine/val.py", "tests/test_mine.py"]

    def test_a_module_handed_over_with_open_points_is_shared_after_a_yes(self):
        alice = self.alice
        self.events(alice, {"checks_passed": False, "open": [self.POINT]})
        refused = alice.share(self.files, "Energy", 409)["error"]
        self.assertEqual(refused["code"], "open_points")
        self.assertEqual(refused["open"], [{"test": "test_mine", "says": self.POINT["says"]}])
        self.assertIn("test_mine", refused["message"])
        self.assertEqual(alice.branch(), "main")
        done = alice.share(self.files, "Energy", share_anyway=True, title="Energy", description="More energy.")
        text = self.pull_request_text(alice)
        self.assertIn("Still open", text)
        self.assertIn("test_mine: The energy is 7 percent too high", text)
        self.assertIn("test_mine", done["done"]["message"])
        self.assertIn("test_mine", git(alice.folder, "log", "-1", "--format=%B"))
        # Settled later: the text no longer says so.
        alice.write({"tests/test_mine.py": test_of("mine", 1)})
        alice.share(["tests/test_mine.py"], "Settled", title="Energy", description="More energy.")
        self.assertEqual(self.pull_request_text(alice), "More energy.")

    def test_saying_yes_covers_only_what_was_handed_over(self):
        alice = self.alice
        self.assertEqual(alice.share(self.files, "Energy", 409, share_anyway=True)["error"]["code"], "checks_failed")  # nothing was handed over
        self.events(alice, {"checks_passed": False, "open": [self.POINT]})
        alice.write({"tests/test_other.py": test_of("other", 9)})
        refused = alice.share([*self.files, "tests/test_other.py"], "Energy", 409, share_anyway=True)["error"]
        self.assertEqual((refused["code"], [n.split()[0] for n in refused["failing"]]), ("checks_failed", ["test_other"]))

    def test_a_point_settled_by_hand_or_by_a_later_change_is_not_asked_about(self):
        alice = self.alice
        self.events(alice, {"checks_passed": False, "open": [self.POINT]})
        alice.write({"tests/test_mine.py": test_of("mine", 1)})
        self.assertNotIn("Still open", str(alice.share(self.files, "Energy")))
        self.events(alice, {"checks_passed": False, "open": [{**self.POINT, "test": "test_gone"}]}, {"checks_passed": True})
        alice.write({"README.md": "# Words\n"})
        alice.share(["README.md"], "Words")

    def test_of_two_changes_with_the_same_time_the_later_one_counts(self):
        """Windows' clock is coarse: two events can carry one time (GitHub, 2026-12-28)."""
        self.events(self.alice, {"checks_passed": False, "open": [{**self.POINT, "test": "test_gone"}]}, {"checks_passed": True})
        store = self.alice.app.extensions["module_foundry"]["orchestrator"].store
        for run in store.list():
            for event in run.events:
                event.created_at = run.events[0].created_at
            store.save(run)
        self.alice.write({"README.md": "# Words\n", "tests/test_mine.py": test_of("mine", 1)})
        self.alice.share([*self.files, "README.md"], "Words")

    def test_a_point_no_test_answers_is_asked_about_too(self):
        alice = self.alice
        alice.write({"tests/test_mine.py": test_of("mine", 1)})
        self.events(alice, {"checks_passed": False, "open": [{**self.POINT, "test": "test_skipped"}]}, kind="build.completed")
        self.assertEqual(alice.share(self.files, "Energy", 409)["error"]["code"], "open_points")

    def test_a_send_that_stopped_halfway_does_not_list_them_twice(self):
        alice, hook = self.alice, self.github / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", newline="\n")
        hook.chmod(0o755)
        self.events(alice, {"checks_passed": False, "open": [self.POINT]})
        alice.share(self.files, "Energy", 409, share_anyway=True, title="Energy", description="More energy.")
        hook.unlink()
        draft = alice.team("/share-draft", method="GET")
        self.assertEqual(draft["description"], "More energy.")
        alice.share([], draft["title"], share_anyway=True, title=draft["title"], description=draft["description"])
        self.assertEqual(self.pull_request_text(alice).count("Still open"), 1)


# Imported helpers that hold tests of their own must not run twice here.
del TeamCase

if __name__ == "__main__":
    unittest.main()
