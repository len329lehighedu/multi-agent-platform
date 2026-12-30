"""Two people on one module, in the ways that went wrong when testers tried to break it (2026-12-29): nobody's work may disappear while
the answer says "combined", a step that cannot be done leaves the folder as it was, and every refusal names something a student can do."""

import json
import os
import shutil
import stat
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from module_platform import combine_versions, gitinfo, module_repo
from module_platform.providers.base import ProviderError
from test_module_folders import git
from test_resolve import ALICE, BOB, BOTH, ITEMS_TEST, PATH, START, Combining, quick_checks
from test_team import TeamCase
from test_team_fixes import Merging

PAGE = "templates/fragment/notes.html"
NOTES = "<section>\n<h2>Notes</h2>\n<p>First line.</p>\n<p>Second line.</p>\n<p>Third line.</p>\n</section>\n"
ENERGY = NOTES.replace("</section>", "<p>Energy is kept.</p>\n</section>")


class Conflicts(Merging):
    def setUp(self):
        super().setUp()
        patch = mock.patch("module_platform.build.ModuleBuilder._run_checks", side_effect=quick_checks)
        patch.start()
        self.addCleanup(patch.stop)

    def alone(self, *answers, start=None):
        alice = self.member("Alice", Combining(*answers))
        self.published(alice)
        if start:
            self.change(alice, start)
            alice.share(list(start), "Start", mode="direct")
        return alice

    def clash(self, start, mine, theirs, *answers):
        """Alice's pull request and what was merged meanwhile. A file that is None is deleted."""
        alice = self.alone(*answers, start=start)
        self.change(alice, mine)
        alice.share(list(mine), "Mine")
        self.on_main(theirs, "Theirs")
        return alice

    def change(self, member, files):
        for path, content in files.items():
            if content is None:
                (member.folder / path).unlink()
            elif isinstance(content, bytes):
                (member.folder / path).parent.mkdir(parents=True, exist_ok=True)
                (member.folder / path).write_bytes(content)
            else:
                member.write({path: content})

    def on_main(self, files, message="Merged on GitHub"):
        work = self.home / f"main-{len(list(self.home.glob('main-*')))}"
        git(self.home, "clone", "-q", str(self.github), str(work))
        for path, content in files.items():
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).unlink(missing_ok=True) if content is None else (work / path).write_bytes(content if isinstance(content, bytes) else content.encode())
        git(work, "add", "-A")
        git(work, "commit", "-q", "-m", message)
        git(work, "push", "-q", "origin", "HEAD:main")

    def as_it_was(self, member, head, files):
        self.assertEqual(git(member.folder, "rev-parse", "HEAD"), head)
        self.assertEqual({p: (member.folder / p).read_text() if (member.folder / p).exists() else None for p in files}, files)
        self.assertIsNone(module_repo.look(member.folder).in_progress)
        self.assertEqual(git(member.folder, "worktree", "list").count("\n"), 1)


class NothingDisappears(Conflicts):
    def test_a_line_the_agents_left_out_is_asked_for_and_then_named(self):
        """Bob's new title stood away from the clash; the answer was Alice's file, and it said "combined"."""
        start = "TITLE = 'Train'\nA = 1\nB = 2\nC = 3\nstep = 5\n"
        mine, theirs = start.replace("step = 5", "step = 1"), start.replace("step = 5", "step = 9").replace("'Train'", "'Train the model'")
        both = mine.replace("'Train'", "'Train the model'")
        alice = self.clash({"tabs/a.py": start}, {"tabs/a.py": mine}, {"tabs/a.py": theirs}, {"tabs/a.py": mine}, {"tabs/a.py": both})
        alice.team("/resolve")
        self.assertEqual((alice.folder / "tabs/a.py").read_text(), both)
        answers = [{"tabs/a.py": mine}] * 2
        files = [{"path": "tabs/a.py", "start": start, "mine": mine, "theirs": theirs}]
        combined, choices, errors = combine_versions.ask(Combining(*answers), "p", files, "")
        self.assertEqual((combined["tabs/a.py"], errors), (mine, []))
        noted = combine_versions.notes(files, combined)
        self.assertIn("the team\u2019s version", noted[0])
        self.assertIn("Train the model", noted[0])
        # What had to follow the other's change is not missing: a renamed function, a count.
        self.assertEqual(combine_versions.left_out("def fit():\n    pass\nx = 1\n", "def train():\n    pass\nx = 2\n", "def fit():\n    pass\nx = 3\nbutton.on_click(fit)\n",
                                                   "def train():\n    pass\nx = 2\nbutton.on_click(train)\n"), {})
        # The better of two answers is taken, whichever came first.
        self.assertEqual(combine_versions.ask(Combining({"tabs/a.py": mine}, {"tabs/a.py": "def (\n"}), "p", files, "")[0]["tabs/a.py"], mine)

    def test_packages_styles_and_whole_files_count_too(self):
        gone = combine_versions.left_out
        self.assertEqual(gone("numpy\n", "numpy\nscipy\n", "numpy\npandas\n", "numpy\nscipy\n"), {"THEIRS": ["pandas"]})
        self.assertEqual(gone("numpy", "numpy\nscipy", "numpy\npandas", "numpy\nscipy\npandas"), {})
        self.assertEqual(gone("", "def a():\n    return 1\n", "def b():\n    return 2\n", "def a():\n    return 1\n"), {"THEIRS": ["def b():", "return 2"]})
        self.assertEqual(gone("x = 1\n", "x = 2\n", "x = 3\n", "x = 2\n"), {})  # someone had to choose
        self.assertEqual(gone(START, ALICE, BOB, BOTH), {})
        self.assertTrue(combine_versions.lost("a.json", '{"a": 1}', '{"a": 1, "b": 2}', '{"a": 1, "c": 3}', '{"a": 1, "b": 2 "c": 3}'))

    def test_a_method_never_becomes_a_part_of_the_others_function(self):
        start = "class Engine:\n    def fit(self):\n        return 1\n"
        method, function, other = start + "\n    def residuals(self):\n        return 2\n", start + "\n\ndef helper():\n    return 3\n", start + "\n\nclass More:\n    def go(self):\n        return 4\n"
        for mine, theirs in ((method, function), (function, method), (method, other), (other, method)):
            with self.subTest(mine=mine[-40:]):
                self.assertIn("Engine.residuals", combine_versions._places(combine_versions.both_added("engine/e.py", start, mine, theirs)))

    def test_one_deleted_what_the_other_changed(self):
        for mine, theirs, who in ((None, "T = 2\n", "you took it out"), ("T = 2\n", None, "the team took it out")):
            with self.subTest(who):
                self.setUp()
                alice = self.clash({"tabs/old.py": "T = 1\n", PATH: START}, {"tabs/old.py": mine, PATH: ALICE}, {"tabs/old.py": theirs, PATH: BOB}, BOTH)
                done = alice.team("/resolve")
                self.assertEqual(((alice.folder / "tabs/old.py").read_text(), (alice.folder / PATH).read_text()), ("T = 2\n", BOTH))
                self.assertIn(who, " ".join(done["done"]["choices"]))
                self.assertEqual((done["behind"], done["changes"]), (0, []))

    def test_both_gave_a_file_another_name(self):
        text = "".join(f"LINE_{i} = {i}\n" for i in range(12))
        alice = self.clash({"tabs/old.py": text}, {"tabs/old.py": None, "tabs/mine.py": text + "M = 1\n"}, {"tabs/old.py": None, "tabs/theirs.py": text + "T = 1\n"})
        done = alice.team("/resolve")
        self.assertEqual([(alice.folder / f"tabs/{n}.py").exists() for n in ("old", "mine", "theirs")], [False, True, True])
        self.assertEqual((done["behind"], done["changes"], len(done["done"]["choices"])), (0, [], 2))
        # Both also changed the same line: each name holds its own person's text, without git's marks.
        self.setUp()
        mine, theirs = text.replace("LINE_5 = 5", "LINE_5 = 'mine'"), text.replace("LINE_5 = 5", "LINE_5 = 'theirs'")
        alice = self.clash({"tabs/old.py": text}, {"tabs/old.py": None, "tabs/mine.py": mine}, {"tabs/old.py": None, "tabs/theirs.py": theirs})
        alice.team("/resolve")
        self.assertEqual([(alice.folder / f"tabs/{n}.py").read_text() for n in ("mine", "theirs")], [mine, theirs])

    def test_a_picture_both_replaced_and_a_table_that_is_not_utf8(self):
        for path, one, two, three in (("static/logo.png", b"\x89PNG\0a", b"\x89PNG\0b", b"\x89PNG\0c"), ("data/t.csv", b"temp\xe9rature\n1\n", b"temp\xe9rature\n1\n2\n", b"temp\xe9rature\n1\n3\n")):
            with self.subTest(path):
                self.setUp()
                alice = self.alone()
                self.change(alice, {path: one})
                alice.share([path], "Start", mode="direct")
                self.change(alice, {path: two})
                alice.share([path], "Mine")
                self.on_main({path: three})
                done = alice.team("/resolve")
                beside = Path(path).with_name(f"{Path(path).stem}-alice{Path(path).suffix}")
                self.assertEqual(((alice.folder / path).read_bytes(), (alice.folder / beside).read_bytes()), (three, two))  # byte for byte
                self.assertIn(beside.as_posix(), done["done"]["choices"][0])
                self.assertEqual(done["changes"], [])
        self.change(alice, {path: two + b"4\n"})  # the same again: the copy of last time is not a reason to refuse
        alice.share([path], "Mine again")
        self.on_main({path: three + b"5\n"})
        alice.team("/resolve")
        self.assertEqual((alice.folder / "data/t-alice-2.csv").read_bytes(), two + b"4\n")

    def test_both_wrote_a_function_of_one_name(self):
        start = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(6))
        mine, theirs = "def distance(a):\n    return a\n\n\n" + start, start + "def distance(a):\n    return a * 2\n"
        alice = self.clash({"engine/k.py": start}, {"engine/k.py": mine}, {"engine/k.py": theirs})
        done = alice.team("/combine")["done"]
        self.assertIn("both of you wrote distance", done["message"])
        self.assertIn("In engine/k.py two people each wrote distance", done["request"])
        self.assertEqual(combine_versions.written_twice("class A:\n    @property\n    def x(self): ...\n    @x.setter\n    def x(self, v): ...\n", ""), [])

    def test_other_line_endings_are_no_conflict(self):
        """Always on: on Windows an editor writes them, and there the two tests that found it failed for days before anybody read why."""
        start = "".join(f"def f{i}():\n    return {i}\n\n\n" for i in range(6))
        windows = lambda text: text.replace("\n", "\r\n").encode()
        for first, mine, theirs in ((windows, windows, str.encode), (str.encode, windows, str.encode), (str.encode, str.encode, windows)):
            with self.subTest(first=first, mine=mine):
                self.setUp()
                alice = self.clash({"engine/k.py": first(start)}, {"engine/k.py": mine("def top():\n    return 1\n\n\n" + start)}, {"engine/k.py": theirs(start + "def bottom():\n    return 2\n")})
                self.assertEqual((alice.state()["mergeable"], alice.state()["conflicts"]), (True, []))
                alice.team("/combine")
                self.assertEqual((alice.folder / "engine/k.py").read_text(), "def top():\n    return 1\n\n\n" + start + "def bottom():\n    return 2\n")

    def test_two_names_that_differ_in_capitals(self):
        alice = self.clash({PATH: START}, {"data/iris.csv": "1,2\n"}, {"data/Iris.csv": "3,4\n"})
        git(alice.folder, "config", "core.ignorecase", "true")
        told = alice.refused(alice.team("/combine", status=409))
        self.assertTrue("data/Iris.csv" in told and "data/iris.csv" in told, told)
        self.assertEqual(((alice.folder / "data/iris.csv").read_text(), alice.state()["changes"]), ("1,2\n", []))

    def test_nothing_is_left_of_a_pull_request_and_nobody_merged_it(self):
        alice = self.clash({"tabs/old.py": "T = 1\n"}, {"tabs/old.py": None}, {"tabs/old.py": "T = 2\n"})
        done = alice.team("/resolve")
        self.assertIn("nothing to share", done["done"]["message"])
        self.assertEqual((done["pull_request"]["empty"], done["actions"]["pull"]["ok"]), (True, True))
        self.assertNotIn("was merged", alice.team("/pull")["done"]["message"])
        self.assertEqual((alice.folder / "tabs/old.py").read_text(), "T = 2\n")

    def test_only_the_repair_could_not_be_asked(self):
        """The combination was complete and paid for; the second call had no credit, and all of it was thrown away."""
        bad = BOTH + "\nassert len(ITEMS) == 2\n"
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB, **ITEMS_TEST}, bad, ProviderError("No credit left"))
        done = alice.team("/resolve")["done"]
        self.assertEqual((alice.folder / PATH).read_text(), bad)
        self.assertIn("Ask the Builder to fix it before you share", done["message"])
        self.assertNotIn("then share", done["message"])
        self.assertTrue(done["request"])

    def test_a_file_git_ignores_is_not_replaced_by_resolve_either(self):
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB, "logs/notes.txt": "team's\n"}, BOTH)
        git(self.home / "main-0", "add", "-f", "logs/notes.txt")  # .gitignore names logs/
        git(self.home / "main-0", "commit", "-qm", "by hand")
        git(self.home / "main-0", "push", "-q", "origin", "HEAD:main")
        alice.write({"logs/notes.txt": "Alice's own\n"})
        self.assertIn("logs/notes.txt", alice.refused(alice.team("/resolve", status=409)))
        self.assertEqual((alice.folder / "logs/notes.txt").read_text(), "Alice's own\n")

    def test_an_edit_while_the_agents_work_is_kept_and_named(self):
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB}, BOTH)
        provider = alice.app.extensions["module_foundry"]["builder"].w.providers["replay"]
        plain = provider.generate
        def typing(request):
            alice.write({PATH: ALICE + "# typed meanwhile\n"})
            return plain(request)
        with mock.patch.object(provider, "generate", side_effect=typing):
            told = alice.refused(alice.team("/resolve", status=409))
        self.assertIn(PATH, told)
        self.assertIn("Nothing was changed", told)
        self.assertTrue((alice.folder / PATH).read_text().endswith("# typed meanwhile\n"))


class SquashedAndClosed(Conflicts):
    def test_later_work_on_a_squashed_branch_is_no_conflict_with_oneself(self):
        alice = self.alone(start={PAGE: NOTES})
        alice.write({PAGE: ENERGY})
        branch = alice.share([PAGE], "Energy note")["work_branch"]
        self.merge_on_github(branch, squash=True)
        self.on_main({PAGE: ENERGY.replace("<h2>Notes</h2>", "<h2>Notes for students</h2>")})
        better = ENERGY.replace("is kept.", "is kept without friction.")
        alice.write({PAGE: better})
        git(alice.folder, "commit", "-qam", "Made in an editor")
        state = alice.state()
        self.assertEqual((state["mergeable"], state["conflicts"], state["actions"]["combine"]["ok"]), (True, [], True))
        alice.team("/combine")
        self.assertEqual((alice.folder / PAGE).read_text(), better.replace("<h2>Notes</h2>", "<h2>Notes for students</h2>"))

    def test_a_commit_on_main_that_went_out_through_a_squashed_pull_request(self):
        alice = self.alone()
        alice.write({"engine/a.py": "A = 1\n"})
        git(alice.folder, "add", "-A")
        git(alice.folder, "commit", "-qm", "On main by hand")
        branch = alice.share([], "")["work_branch"]
        alice.write({"engine/a.py": "A = 2\n"})
        alice.share(["engine/a.py"], "Better")
        self.merge_on_github(branch, squash=True)
        state = alice.team("/pull")
        self.assertEqual((state["branch"], state["ahead"], state["behind"], state["changes"]), ("main", 0, 0, []))
        self.assertEqual((alice.folder / "engine/a.py").read_text(), "A = 2\n")

    def test_back_on_main_with_other_work_there(self):
        alice = self.alone()
        alice.write({"engine/a.py": "A = 1\n"})
        branch = alice.share(["engine/a.py"], "A")["work_branch"]
        git(alice.folder, "switch", "-q", "main")
        alice.write({"engine/own.py": "O = 1\n"})
        git(alice.folder, "add", "-A")
        git(alice.folder, "commit", "-qm", "Other work")
        git(alice.folder, "switch", "-q", branch)
        self.merge_on_github(branch)
        state = alice.team("/pull")
        self.assertIn("combine the two", state["done"]["message"])
        self.assertTrue(state["actions"]["combine"]["ok"], state["actions"])
        alice.team("/combine")
        self.assertTrue((alice.folder / "engine/own.py").is_file() and (alice.folder / "engine/a.py").is_file())

    def test_straight_to_main_from_a_merged_branch_is_a_pull_request(self):
        alice = self.alone()
        alice.write({"engine/a.py": "A = 1\n"})
        first = alice.share(["engine/a.py"], "A")["work_branch"]
        self.merge_on_github(first)
        alice.write({"engine/b.py": "B = 1\n"})
        done = alice.share(["engine/b.py"], "B", mode="direct")
        self.assertNotIn(done["work_branch"], (first, None))
        self.assertIn("pull request", done["done"]["message"])

    @unittest.skipIf(os.name == "nt", "a shell script stands in for gh")
    def test_a_closed_pull_request_gets_a_new_one(self):
        tools = self.home / "bin"
        tools.mkdir()
        fake = tools / "gh"
        fake.write_text('#!/bin/sh\nd="$(dirname "$0")"\nif [ "$2" = view ]; then cat "$d/open" 2>/dev/null; exit $?; fi\ncat > /dev/null\necho x >> "$d/made"\n'
                        'echo "https://github.com/team/pendulum/pull/$(wc -l < "$d/made" | tr -d \' \')" | tee "$d/open"\n')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        alice = self.alone()
        with mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}):
            alice.write({"engine/a.py": "A = 1\n"})
            self.assertIn("is open", alice.share(["engine/a.py"], "A")["done"]["message"])
            alice.write({"engine/a.py": "A = 2\n"})
            self.assertIn("up to date", alice.share(["engine/a.py"], "A2")["done"]["message"])
            (tools / "open").write_text("")  # closed on GitHub: none is open for this branch
            alice.write({"engine/a.py": "A = 3\n"})
            done = alice.share(["engine/a.py"], "A3")
            self.assertEqual((done["pull_request"]["url"][-7:], "is open" in done["done"]["message"]), ("/pull/2", True))
            (tools / "open").unlink()  # gh gives no answer: the known address stays
            alice.write({"engine/a.py": "A = 4\n"})
            self.assertEqual(alice.share(["engine/a.py"], "A4")["pull_request"]["url"][-7:], "/pull/2")


class StoppedHalfway(Conflicts):
    @unittest.skipUnless(sys.platform == "darwin", "a file that cannot be replaced is made with chflags")
    def test_a_file_another_program_holds_leaves_the_folder_as_it_was(self):
        old = {"aaa.py": "A = 1\n", "data/p.csv": "x\n1\n", "new.py": None, "zzz.py": "Z = 1\n"}
        new = {"aaa.py": "A = 2\n", "data/p.csv": "x\n2\n", "new.py": "N = 1\n", "zzz.py": "Z = 2\n"}
        for action in ("pull", "combine", "resolve", "pull after the merge"):
            with self.subTest(action):
                self.setUp()
                alice = self.alone(BOTH, BOTH, start={**{p: c for p, c in old.items() if c}, PATH: START})
                if action != "pull":
                    mine = {PATH: ALICE} if action == "resolve" else {"mine.py": "M = 1\n"}
                    alice.write(mine)
                    alice.share(list(mine), "Mine")
                branch = alice.branch()
                if action.endswith("merge"):
                    self.merge_on_github(branch, squash=True)
                self.on_main({**new, **({PATH: BOB} if action == "resolve" else {})})
                action = action.split()[0]
                head, held = git(alice.folder, "rev-parse", "HEAD"), alice.folder / "data/p.csv"
                subprocess.run(["chflags", "uchg", str(held)], check=True)
                self.addCleanup(subprocess.run, ["chflags", "nouchg", str(held)], capture_output=True)
                self.assertIn("data/p.csv", alice.refused(alice.team(f"/{action}", status=409)))
                self.as_it_was(alice, head, old)
                self.assertEqual(alice.branch(), branch)
                self.assertEqual(alice.state()["changes"], [])
                subprocess.run(["chflags", "nouchg", str(held)], check=True)
                alice.team(f"/{action}")
                self.assertEqual({p: (alice.folder / p).read_text() for p in new}, new)

    def test_line_endings_do_not_make_a_file_changed(self):
        """Git on Windows writes other line endings than it keeps; a file taken back was called changed for its size alone."""
        alice = self.alone(start={"aab.py": "A = 1\n", "zzz.csv": "1\n"})
        git(alice.folder, "config", "core.autocrlf", "true")
        self.on_main({"aab.py": "A = 2\n", "zzz.csv": "2\n"})
        head, plain = git(alice.folder, "rev-parse", "HEAD"), gitinfo.git
        def held(folder, *args, **more):
            if args[0] != "merge":
                return plain(folder, *args, **more)
            (alice.folder / "aab.py").write_bytes(b"A = 2\r\n")
            return subprocess.CompletedProcess(args, 1, "", "error: unable to unlink old 'zzz.csv'")
        with mock.patch("module_platform.gitinfo.git", side_effect=held):
            self.assertIn("Nothing was changed", alice.refused(alice.team("/pull", status=409)))
        self.assertEqual((git(alice.folder, "rev-parse", "HEAD"), alice.state()["changes"]), (head, []))
        self.assertEqual(alice.team("/pull")["changes"], [])

    def test_a_file_git_wrote_only_half_is_taken_back(self):
        """A full disk leaves an empty or cut off file, which then counted as the student's own change."""
        alice = self.alone(start={"data/p.csv": "x\n1\n", PATH: START})
        self.on_main({"data/p.csv": "x\n" + "2\n" * 50, "data/new.csv": "3\n" * 50, PATH: BOB})
        head, plain = git(alice.folder, "rev-parse", "HEAD"), gitinfo.git
        def full(folder, *args, **more):
            if args[0] != "merge":
                return plain(folder, *args, **more)
            alice.write({"data/p.csv": "", "data/new.csv": "3\n3", PATH: BOB})
            return subprocess.CompletedProcess(args, 128, "", "error: unable to write file data/p.csv")
        with mock.patch("module_platform.gitinfo.git", side_effect=full):
            told = alice.refused(alice.team("/pull", status=409))
        self.assertIn("unable to write", told)
        self.as_it_was(alice, head, {"data/p.csv": "x\n1\n", "data/new.csv": None, PATH: START})
        self.assertEqual(alice.team("/pull")["changes"], [])

    def test_another_git_program_is_said_before_the_agents_are_paid(self):
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB}, BOTH)
        lock = alice.folder / ".git/index.lock"
        lock.write_text("")
        with mock.patch("module_platform.team.time.sleep"):
            self.assertIn("index.lock", alice.refused(alice.team("/resolve", status=409)))
        self.assertEqual(len(alice.app.extensions["module_foundry"]["builder"].w.providers["replay"].asked), 0)
        lock.unlink()
        alice.team("/resolve")

    def test_another_branch_or_commit_while_the_agents_work(self):
        for other, said in ((("switch", "-q", "main"), "branch in this folder was changed"), (("commit", "-q", "--allow-empty", "-m", "x"), "committed in this folder meanwhile")):
            with self.subTest(said):
                self.setUp()
                alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB}, BOTH)
                provider = alice.app.extensions["module_foundry"]["builder"].w.providers["replay"]
                plain = provider.generate
                with mock.patch.object(provider, "generate", side_effect=lambda request: (git(alice.folder, *other), plain(request))[1]):
                    self.assertIn(said, alice.refused(alice.team("/resolve", status=409)))
                self.assertEqual(git(alice.folder, "log", "--format=%s", "main").count("Combine"), 0)

    def test_a_copy_a_stopped_platform_left_blocks_nothing(self):
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB}, BOTH)
        records = alice.app.extensions["module_foundry"]["orchestrator"].workspaces.project_dir(alice.project)
        for name in ("combine", "review", "base"):
            left = records / name / alice.folder.name
            left.parent.mkdir(parents=True, exist_ok=True)
            git(alice.folder, "worktree", "add", "-q", "--detach", str(left), "HEAD")
            admin = Path(git(left, "rev-parse", "--absolute-git-dir").strip())
            (admin / "locked").write_text("initializing")
            (admin / "HEAD").write_text("0" * 40 + "\n")  # stopped before it had a commit: every fetch fails on it
        with mock.patch("module_platform.team.socket.create_connection"):
            self.assertIsNone(alice.state()["fetch_error"])
        self.assertEqual(alice.team("/resolve")["behind"], 0)
        self.assertEqual(git(alice.folder, "worktree", "list").count("\n"), 1)

    def test_a_merge_git_never_started_is_not_called_combined(self):
        alice = self.clash({PATH: START}, {PATH: ALICE}, {PATH: BOB}, BOTH)
        head, plain = git(alice.folder, "rev-parse", "HEAD"), gitinfo.git
        def refusing(folder, *args, **more):
            return subprocess.CompletedProcess(args, 128, "", "error: invalid path") if "--no-commit" in args else plain(folder, *args, **more)
        with mock.patch("module_platform.gitinfo.git", side_effect=refusing):
            told = alice.refused(alice.team("/resolve", status=409))
        self.assertIn("invalid path", told)
        self.as_it_was(alice, head, {PATH: ALICE})

    def test_combining_never_starts_a_merge_in_the_folder(self):
        alice = self.alone(start={PATH: START})
        alice.write({"mine.py": "M = 1\n"})
        alice.share(["mine.py"], "Mine")
        self.on_main({"theirs.py": "T = 1\n"})
        plain, seen = gitinfo.git, []
        def watching(folder, *args, **more):
            seen.append((Path(folder), args))
            return plain(folder, *args, **more)
        with mock.patch("module_platform.gitinfo.git", side_effect=watching):
            state = alice.team("/combine")
        self.assertTrue(all("--ff-only" in args for _folder, args in seen if args[0] == "merge"))
        self.assertEqual((state["behind"], state["changes"], (alice.folder / "theirs.py").is_file()), (0, [], True))
        self.assertEqual(git(alice.folder, "log", "-1", "--format=%s").strip(), "Combine with origin/main")


class NoCircles(Conflicts):
    def test_a_file_that_can_never_be_shared_does_not_stop_the_teams_work(self):
        alice = self.alone(start={PATH: START})
        alice.write({"data/service-account.json": "{}", "engine/half.py": "H = 1\n"})
        self.on_main({"theirs.py": "T = 1\n"})
        state = alice.team("/pull")
        self.assertEqual((state["behind"], sorted(c["path"] for c in state["changes"])), (0, ["data/service-account.json", "engine/half.py"]))
        # Only a file both changed has to be shared first, and it is named.
        alice.write({PATH: ALICE})
        self.on_main({PATH: BOB})
        self.assertIn(f"also changed {PATH}", alice.refused(alice.team("/pull", status=409)))
        self.assertEqual((alice.folder / PATH).read_text(), ALICE)

    def test_new_work_goes_along_when_the_pull_request_is_merged(self):
        alice = self.alone(start={PATH: START})
        alice.write({"engine/a.py": "A = 1\n"})
        self.merge_on_github(alice.share(["engine/a.py"], "A")["work_branch"])
        alice.write({"engine/next.py": "N = 1\n"})
        state = alice.team("/pull")
        self.assertEqual((state["branch"], [c["path"] for c in state["changes"]]), ("main", ["engine/next.py"]))
        # The file she shared and went on with is the same in the team's version: the old `main` of this computer never comes back in between.
        alice.write({"engine/b.py": "B = 1\n"})
        second = alice.share(["engine/b.py"], "B")["work_branch"]
        self.merge_on_github(second, squash=True)
        alice.write({"engine/b.py": "B = 2\n"})
        self.assertEqual((alice.team("/pull")["branch"], (alice.folder / "engine/b.py").read_text()), ("main", "B = 2\n"))
        # A teammate changed it after the merge: it is said before anything moves.
        third = alice.share(["engine/b.py"], "B2")["work_branch"]
        self.merge_on_github(third)
        self.on_main({"engine/b.py": "B = 9\n"})
        alice.write({"engine/b.py": "B = 3\n"})
        self.assertIn("engine/b.py", alice.refused(alice.team("/pull", status=409)))
        self.assertEqual((alice.branch(), (alice.folder / "engine/b.py").read_text()), (third, "B = 3\n"))

    def test_the_branch_and_the_team_clash_with_each_other_only(self):
        """Each fitted her folder, not the other: Combine refused for ever, and the agents were never offered."""
        alice = self.alone(BOTH, start={PATH: START})
        alice.write({"engine/a.py": "A = 1\n"})
        branch = alice.share(["engine/a.py"], "A")["work_branch"]
        mate = self.home / "mate"
        git(self.home, "clone", "-q", "-b", branch, str(self.github), str(mate))
        (mate / PATH).write_text(ALICE)
        git(mate, "commit", "-qam", "On her branch")
        git(mate, "push", "-q")
        self.on_main({PATH: BOB})
        state = alice.state()
        self.assertEqual((state["mergeable"], state["conflicts"], state["actions"]["resolve"]["ok"]), (False, [PATH], True))
        self.assertEqual(alice.team("/resolve")["behind"], 0)
        self.assertEqual((alice.folder / PATH).read_text(), BOTH)

    def test_a_file_that_is_no_longer_in_git_and_a_folder_that_became_a_file(self):
        alice = self.alone(start={"out/run.txt": "1\n", "notes/a.md": "a\n"})
        git(alice.folder, "rm", "-q", "--cached", "out/run.txt")
        (alice.folder / ".git/info/exclude").write_text("out/\n")
        git(alice.folder, "commit", "-qm", "Out of git")
        alice.share([], "")
        work = self.home / "folder"
        git(self.home, "clone", "-q", str(self.github), str(work))
        git(work, "rm", "-rq", "notes")
        (work / "notes").write_text("one file\n")
        git(work, "add", "-A")
        git(work, "commit", "-qm", "One file")
        git(work, "push", "-q", "origin", "HEAD:main")
        self.assertEqual(alice.team("/combine")["behind"], 0)
        self.assertEqual(((alice.folder / "notes").read_text(), (alice.folder / "out/run.txt").read_text()), ("one file\n", "1\n"))

    def test_a_file_too_large_to_share_that_the_team_changed(self):
        alice = self.alone(start={"data/big.csv": "1\n"})
        self.on_main({"data/big.csv": "2\n"})
        alice.write({"data/big.csv": "3\n"})
        with mock.patch("module_platform.unshareable.reason", side_effect=lambda _m, p: "is larger than GitHub accepts" if p == "data/big.csv" else None):
            told = alice.refused(alice.team("/pull", status=409))
        self.assertIn('git restore "data/big.csv"', told)
        self.assertNotIn("Share it first", told)

    def test_unshared_changes_that_fail_are_not_the_teams_fault(self):
        alice = self.alone(start={PATH: START})
        alice.write(ITEMS_TEST)  # wants two parts; there is one
        self.on_main({"theirs.py": "T = 1\n"})
        done = alice.team("/pull")["done"]
        self.assertIn("together with your unshared changes", done["message"])
        self.assertNotIn("nobody's fault", done["message"])


del Merging, TeamCase

if __name__ == "__main__":
    unittest.main()
