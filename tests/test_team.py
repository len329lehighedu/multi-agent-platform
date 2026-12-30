"""Four people, one module repository: publish, clone, pull requests, get latest, combine, review.

Two platform instances with their own data and git identity share one bare repository that stands in for GitHub: git is told
to use that folder whenever it is asked for https://github.com/team/pendulum, so the addresses are the real ones."""

import json
import os
import shutil
import stat
import tempfile
import unittest
import urllib.request
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from module_platform import gitinfo, history, module_repo, unshareable
from module_platform.api import create_app
from module_platform.team import URL_LIMIT, TeamService
from test_build import Scripted, reply
from test_module_folders import git
from test_team_safety import TAB, LinkedModule, tab
from test_workflow import PROJECT_ROOT, Helpers, Tweaked

ADDRESS = "https://github.com/team/pendulum"
WHICH = shutil.which


class Member:
    """One person's computer: a platform instance, a modules folder and a git identity."""

    def __init__(self, test, name, home, providers=None):
        self.test, self.name, self.home = test, name, home / name.lower()
        self.modules = self.home / "modules"
        self.home.mkdir(parents=True)
        self.config = self.home / "gitconfig"
        # Forward slashes: git reads a backslash as an escape, and then asked the real GitHub on Windows.
        self.config.write_text(f'[user]\n\tname = {name}\n\temail = {name.lower()}@example.com\n[url "{(home / "github.git").as_posix()}"]\n\tinsteadOf = {ADDRESS}\n')
        self.app = create_app(PROJECT_ROOT, self.home / "var", providers=providers or {"replay": Tweaked()}, stream_poll=0.01, modules_root=self.modules)
        self.app.testing = True
        self.client, self.project = self.app.test_client(), None

    def act(self):
        """Git reads this member's own configuration (and nothing of the computer the tests run on)."""
        os.environ.update(GIT_CONFIG_GLOBAL=str(self.config), GIT_CONFIG_NOSYSTEM="1")

    def call(self, method, path, body=None, status=200):
        self.act()
        answer = self.client.open(f"/api/v1{path}", method=method, json=body)
        self.test.assertEqual(answer.status_code, status, (self.name, method, path, answer.data[:1500]))
        return answer.get_json()

    def team(self, action="", body=None, status=200, method="POST"):
        return self.call(method if action or method != "POST" else "GET", f"/projects/{self.project}/team{action}", body, status)

    def state(self):
        return self.team("?fetch=1", method="GET")

    @property
    def folder(self):
        return Path(self.call("GET", f"/projects/{self.project}")["module_dir"])

    def write(self, files):
        for path, content in files.items():
            (self.folder / path).parent.mkdir(parents=True, exist_ok=True)
            (self.folder / path).write_text(content, encoding="utf-8")

    def branch(self):
        return git(self.folder, "symbolic-ref", "--short", "HEAD").strip()

    def share(self, paths, message, status=200, **more):
        return self.team("/share", {"message": message, "paths": paths, **more}, status)

    def refused(self, answer):
        return answer["error"]["message"]


class TeamCase(Helpers):
    def setUp(self):
        self.addCleanup(mock.patch.dict(os.environ).start() and mock.patch.stopall)
        self.home = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.home, True)
        self.github = self.home / "github.git"
        git(self.home, "init", "-q", "--bare", "-b", "main", str(self.github))

    def member(self, name, provider=None):
        member = Member(self, name, self.home, {"replay": provider} if provider else None)
        self.addCleanup(member.app.extensions["module_foundry"]["team"].previews.stop_all)
        return member

    def published(self, alice):
        """Alice built the module in the platform and publishes it."""
        alice.project = alice.call("POST", "/projects", {"name": "Pendulum"}, 201)["id"]
        alice.write({p.relative_to(self.module).as_posix(): p.read_text() for p in self.module.rglob("*") if p.is_file()})
        return alice.team("/publish", {"remote_url": ADDRESS})

    def cloned(self, bob):
        bob.project = bob.call("POST", "/projects/clone", {"url": ADDRESS}, 201)["id"]

    def merge_on_github(self, branch, squash=False):
        """What the merge button does, in a third clone; after a squash GitHub also deletes the branch (a common setting)."""
        work = Path(tempfile.mkdtemp(dir=self.home))
        git(self.home, "clone", "-q", str(self.github), str(work))
        if squash:
            git(work, "merge", "-q", "--squash", f"origin/{branch}")
            git(work, "commit", "-q", "-m", f"{branch} (#1)")
        else:
            git(work, "merge", "-q", "--no-ff", "-m", f"Merge {branch}", f"origin/{branch}")
        git(work, "push", "-q", "origin", "main")
        if squash:
            git(work, "push", "-q", "origin", "--delete", branch)

    @classmethod
    def setUpClass(cls):
        cls.shelf = Path(tempfile.mkdtemp())
        cls.addClassCleanup(shutil.rmtree, cls.shelf, True)
        maker = LinkedModule("make_module")
        client = maker.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Pendulum", "module_path": str(cls.shelf / "Pendulum")}).get_json()
        maker.build(client, project["id"], "Build the module")
        maker.doCleanups()
        cls.module = cls.shelf / "Pendulum"
        shutil.rmtree(cls.module / "docs")


class PullRequestLoop(TeamCase):
    def test_alice_and_bob(self):
        feature = {"engine/energy.py": "def energy(w):\n    return w * w / 2\n",
                   "tests/test_energy.py": "import unittest\nfrom engine.energy import energy\nclass T(unittest.TestCase):\n    def test_rest(self):\n        self.assertEqual(energy(0), 0)\n",
                   TAB: tab("With an energy readout")}
        alice, bob = self.member("Alice"), self.member("Bob", Scripted(on_build=lambda _: reply(feature)))

        # Alice publishes, Bob clones and links.
        done = self.published(alice)
        self.assertEqual((done["linked"], done["branch"], done["remote_url"], done["changes"]), (True, "main", ADDRESS, []))
        self.assertEqual(alice.folder, alice.modules / "Pendulum")
        self.assertIn(".env", (alice.folder / ".gitignore").read_text())
        self.cloned(bob)
        self.assertEqual(bob.call("GET", "/module-folders")["items"][0], {"path": str(bob.folder), "name": "pendulum", "entry": "pendulum_sindy.py", "repo": True,
                                                                          "remote_url": ADDRESS, "linked_project_id": bob.project})
        self.assertEqual(bob.state()["actions"]["pull"], {"ok": False, "why": "You already have the latest."})

        # Bob's agents build a feature; he opens a pull request with the suggested text.
        run = bob.call("POST", "/runs", {"goal": "Add an energy readout", "project_id": bob.project}, 201)["id"]
        bob.call("POST", f"/runs/{run}/chat", {"content": "Add an energy readout"}, 202)
        if self.wait_settled(bob.client, run)["status"] == "awaiting_user":
            bob.call("POST", f"/runs/{run}/chat", {"content": "Use built-in systems"}, 202)
            self.wait_settled(bob.client, run)
        bob.call("POST", f"/runs/{run}/approve", None, 202)
        self.assertEqual(self.wait_settled(bob.client, run)["status"], "ready_for_review")
        draft = bob.team("/share-draft", method="GET")
        self.assertIn("Add an energy readout", draft["description"])
        self.assertIn("AC1", draft["description"])
        self.assertIn("Automated tests: passed", draft["description"])
        note = next(p for p in draft["paths"] if p.startswith("docs/history/"))
        self.assertEqual(sorted(draft["paths"]), sorted([*feature, note]))
        shared = bob.share(draft["paths"], draft["message"], title=draft["title"], description=draft["description"])
        first = shared["work_branch"]
        self.assertTrue(first.startswith("bob/"), first)
        self.assertEqual((shared["changes"], shared["pull_request"]["created"], shared["pull_request"]["merged"]), ([], False, False))
        page = urlsplit(shared["pull_request"]["url"])
        self.assertEqual((page.netloc, page.path), ("github.com", f"/team/pendulum/compare/main...{first}"))
        self.assertEqual(parse_qs(page.query)["title"], [draft["title"]])
        self.assertEqual(git(self.github, "log", "-1", "--format=%an", first).strip(), "Bob")

        # Alice, in the middle of something else, reviews it in the platform.
        alice.write({"engine/draft.py": "HALF = 'done'\n"})
        listed = alice.team("/branches?fetch=1", method="GET")
        self.assertEqual([(b["branch"], b["author"], b["ahead"], b["mergeable"]) for b in listed], [(first, "Bob", 1, True)])
        self.assertIn("engine/energy.py", listed[0]["files"])
        self.assertEqual(bob.team("/branches", method="GET"), [])
        before = git(alice.folder, "status", "--porcelain=v2", "--branch")
        review = alice.team("/review", {"branch": first})
        self.assertTrue(review["checks"]["passed"], review["checks"])
        self.assertEqual(review["preview"]["state"], "running", review["preview"])
        self.assertEqual(urllib.request.urlopen(review["preview"]["url"]).status, 200)
        self.assertTrue(Path(review["path"], "engine/energy.py").is_file())
        self.assertTrue(Path(review["path"]).is_relative_to(alice.home / "var"))
        self.assertFalse((alice.folder / "engine/energy.py").exists())
        self.assertEqual(alice.state()["review"]["branch"], first)
        self.assertEqual(alice.team("/review", method="DELETE"), {"ended": True})
        self.assertFalse(Path(review["path"]).exists())
        self.assertEqual(git(alice.folder, "worktree", "list").count("\n"), 1)
        self.assertEqual(git(alice.folder, "status", "--porcelain=v2", "--branch"), before)

        # Merged with a merge commit: both get latest and are on main.
        self.merge_on_github(first)
        self.assertIn("engine/draft.py", [c["path"] for c in alice.state()["changes"]])
        self.assertIsNone(alice.state()["actions"]["pull"]["why"])  # nobody else touched her draft, so it does not stop her
        (alice.folder / "engine/draft.py").unlink()
        self.assertTrue(bob.state()["pull_request"]["merged"])
        for member in (alice, bob):
            self.assertEqual(member.team("/pull")["done"]["action"], "pull")
            self.assertEqual((member.branch(), member.state()["behind"], member.state()["changes"]), ("main", 0, []))
            self.assertTrue((member.folder / "engine/energy.py").is_file())

        # Squashed: none of Bob's commits is on main, and he still gets back to it. He had already begun something new.
        bob.write({TAB: tab("Second version")})
        second = bob.share([TAB], "Clearer text")["work_branch"]
        self.assertNotEqual(second, first)
        bob.write({TAB: tab("Third version")})
        self.assertEqual(bob.share([TAB], "Even clearer text")["work_branch"], second)  # the same pull request
        self.merge_on_github(second, squash=True)
        self.assertTrue(bob.state()["pull_request"]["merged"])
        bob.write({TAB: tab("Fourth version")})
        self.assertIsNone(bob.state()["actions"]["pull"]["why"])  # he may go home first; he shares at once
        third = bob.share([TAB], "One more")
        self.assertNotIn(third["work_branch"], (first, second))
        self.assertEqual((third["ahead"], third["behind"]), (1, 0))  # only the new work, on top of the merged one
        self.merge_on_github(third["work_branch"], squash=True)
        for member in (alice, bob):
            member.team("/pull")
            self.assertEqual((member.branch(), member.state()["behind"]), ("main", 0))
            self.assertIn("Fourth version", (member.folder / TAB).read_text())

        # Two open pull requests; Bob's is merged first, so Alice combines before hers goes in.
        alice.write({"engine/alice.py": "A = 1\n"})
        bob.write({"engine/bob.py": "B = 1\n"})
        hers, his = alice.share(["engine/alice.py"], "Alice's part")["work_branch"], bob.share(["engine/bob.py"], "Bob's part")["work_branch"]
        self.merge_on_github(his)
        state = alice.state()
        self.assertEqual((state["ahead"], state["behind"], state["diverged"], state["mergeable"]), (1, 2, True, True))
        self.assertIn("Combine", state["actions"]["pull"]["why"])
        combined = alice.team("/combine")
        self.assertTrue(combined["done"]["checks"]["passed"])
        self.assertTrue((alice.folder / "engine/bob.py").is_file() and (alice.folder / "engine/alice.py").is_file())
        self.assertEqual(alice.share([], "")["work_branch"], hers)
        self.merge_on_github(hers, squash=True)
        for member in (alice, bob):
            member.team("/pull")
            self.assertEqual(member.branch(), "main")
            self.assertTrue((member.folder / "engine/bob.py").is_file() and (member.folder / "engine/alice.py").is_file())

        # Both change the same line: refused, the file is named, and nobody's version is lost.
        alice.write({TAB: tab("ALICE")})
        bob.write({TAB: tab("BOB")})
        hers, his = alice.share([TAB], "Alice's title")["work_branch"], bob.share([TAB], "Bob's title")["work_branch"]
        self.merge_on_github(his)
        state = alice.state()
        self.assertEqual((state["mergeable"], state["conflicts"]), (False, [TAB]))
        self.assertIn(TAB, alice.refused(alice.team("/combine", status=409)))
        self.assertIn("ALICE", (alice.folder / TAB).read_text())
        self.assertEqual((git(alice.folder, "status", "--porcelain"), alice.branch()), ("", hers))
        self.assertIn("BOB", git(self.github, "show", f"main:{TAB}"))
        self.assertIn("ALICE", git(self.github, "show", f"{hers}:{TAB}"))


class Sharing(TeamCase):
    def setUp(self):
        super().setUp()
        self.alice, self.bob = self.member("Alice"), self.member("Bob")
        self.published(self.alice)
        self.cloned(self.bob)

    def test_only_the_chosen_files_are_committed_and_keys_are_refused(self):
        bob = self.bob
        bob.write({"engine/a.py": "A = 1\n", "engine/b.py": "KEY = 'sk-ant-api03-abc'\n", "config.env": "X=1\n", "tabs/données côté.py": "S = 'données'\n", "README.md": "# New\n"})
        git(bob.folder, "add", "README.md")  # staged by hand, and not chosen
        blocked = {c["path"]: c["blocked"] for c in bob.state()["changes"]}
        self.assertEqual({p for p, why in blocked.items() if why}, {"engine/b.py", "config.env"})
        head = git(bob.folder, "rev-parse", "HEAD")
        self.assertIn("engine/b.py looks like a secret", bob.refused(bob.share(["engine/a.py", "engine/b.py"], "x", 409)))
        self.assertIn("nope.py", bob.refused(bob.share(["nope.py"], "x", 409)))
        self.assertEqual((git(bob.folder, "rev-parse", "HEAD"), bob.branch()), (head, "main"))
        done = bob.share(["engine/a.py", "tabs/données côté.py"], "Ajouter les données")
        self.assertEqual(done["work_branch"], "bob/ajouter-les-donnees")
        self.assertEqual(set(git(bob.folder, "-c", "core.quotepath=false", "show", "--name-only", "--format=%s", "HEAD").split("\n")) - {""},
                         {"Ajouter les données", "engine/a.py", "tabs/données côté.py"})
        self.assertIn("3 changes you did not choose stay", done["done"]["message"])
        self.assertEqual({c["path"] for c in done["changes"]}, {"engine/b.py", "config.env", "README.md"})

    def test_failing_checks_and_a_missing_name_share_nothing(self):
        bob = self.bob
        bob.write({"tests/test_bad.py": "import unittest\nclass T(unittest.TestCase):\n    def test_x(self):\n        self.assertEqual(1, 2)\n"})
        refused = bob.share(["tests/test_bad.py"], "x", 409)
        self.assertEqual(refused["error"]["code"], "checks_failed")
        self.assertIn("test_x", refused["error"]["checks"]["output"])
        self.assertEqual((bob.branch(), git(self.github, "for-each-ref", "--format=%(refname)").split()), ("main", ["refs/heads/main"]))
        bob.config.write_text(bob.config.read_text().split("[url", 1)[1].join(["[url", ""]))  # no name, no address
        self.assertIn("This computer", bob.state()["actions"]["share"]["why"])

    def test_a_send_github_refused_is_saved_and_goes_out_later_with_its_own_text(self):
        """Live (2026-12-28): the commit was made, the push was not; the open dialog still listed the files and said they had
        "no change to share any more", and opened again it called the work "Update the module"."""
        bob, hook = self.bob, self.github / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'error: GH013: Repository rule violations found.' >&2\nexit 1\n", newline="\n")
        hook.chmod(0o755)
        bob.write({"engine/a.py": "A = 1\n"})
        first = bob.share(["engine/a.py"], "Planets", 409, title="Planets in Compare", description="Three planets.")["error"]
        self.assertEqual((first["code"], first["saved"]), ("push_refused", True))
        self.assertIn("saved as a commit on this computer, but not sent yet: GitHub did not accept them. It says: \u201cGH013: Repository rule violations found\u201d.", first["message"])
        state = bob.state()
        self.assertEqual((state["changes"], state["unpushed"], state["pull_request"]["pushed"]), ([], 1, False))
        again = bob.share(["engine/a.py"], "x", 409)["error"]  # from the list that was still open
        self.assertIn("already saved as a commit", again["message"])
        self.assertTrue(again["saved"])
        draft = bob.team("/share-draft", method="GET")
        self.assertEqual((draft["title"], draft["description"], draft["paths"]), ("Planets in Compare", "Three planets.", []))
        hook.unlink()
        done = bob.share([], draft["title"], title=draft["title"], description=draft["description"])
        self.assertEqual((done["unpushed"], done["pull_request"]["pushed"]), (0, True))
        self.assertIn("Planets%20in%20Compare", done["pull_request"]["url"])

    def test_a_teammates_work_brought_into_a_branch_is_not_counted_as_own(self):
        """The console said "4 changes to share" when three of them were the team's own, brought in by Combine."""
        alice, bob = self.alice, self.bob
        alice.write({"engine/alice.py": "A = 1\n"})
        bob.write({"engine/bob.py": "B = 1\n"})
        alice.share(["engine/alice.py"], "Alice's part")
        self.merge_on_github(bob.share(["engine/bob.py"], "Bob's part")["work_branch"])
        self.assertEqual(alice.state()["unpushed"], 0)
        alice.team("/combine")
        state = alice.state()
        self.assertEqual((state["unpushed"], state["actions"]["share"]["ok"]), (1, True))  # the joining commit, which the pull request still needs
        self.assertEqual(alice.share([], "")["unpushed"], 0)
        self.assertIn("engine/bob.py", git(self.github, "ls-tree", "-r", "--name-only", alice.branch()))

    def test_direct_mode_and_a_teammate_who_was_first(self):
        alice, bob = self.alice, self.bob
        alice.write({"engine/a.py": "A = 1\n"})
        done = alice.share(["engine/a.py"], "To main", mode="direct")
        self.assertEqual((done["branch"], done["work_branch"], done["pull_request"], done["ahead"]), ("main", None, None, 0))
        bob.write({"engine/b.py": "B = 1\n"})
        first = bob.share(["engine/b.py"], "Also to main", 409, mode="direct")
        self.assertEqual(first["error"]["code"], "teammate_first")
        self.assertTrue(bob.state()["actions"]["combine"]["ok"])
        bob.team("/combine")
        bob.share([], "", mode="direct")
        alice.team("/pull")
        self.assertTrue((alice.folder / "engine/b.py").is_file())
        self.assertEqual(git(self.github, "rev-list", "--count", "main").strip(), "4")

    def test_a_commit_made_on_main_by_hand_goes_through_a_pull_request_and_main_settles(self):
        bob = self.bob
        bob.write({"engine/a.py": "A = 1\n"})
        git(bob.folder, "add", "-A")
        git(bob.folder, "commit", "-qm", "Made in an editor")
        self.assertEqual((bob.state()["ahead"], bob.state()["changes"]), (1, []))
        branch = bob.share([], "")["work_branch"]
        self.assertEqual(branch, "bob/made-in-an-editor")
        self.merge_on_github(branch, squash=True)
        bob.team("/pull")
        state = bob.state()
        self.assertEqual((state["branch"], state["ahead"], state["behind"], state["actions"]["share"]["ok"]), ("main", 0, 0, False))
        self.alice.write({"engine/c.py": "C = 1\n"})
        self.alice.share(["engine/c.py"], "C", 409, mode="direct")
        self.alice.team("/combine")
        self.alice.share([], "", mode="direct")
        self.assertTrue(bob.state()["actions"]["pull"]["ok"])
        bob.team("/pull")
        self.assertTrue((bob.folder / "engine/c.py").is_file())

    def test_an_older_git_still_sees_a_squash_merge_and_does_not_guess_about_combining(self):
        bob = self.bob
        with mock.patch("module_platform.module_repo.can_try_merges", return_value=False), \
                mock.patch("module_platform.module_repo.trial_merge", return_value=(None, None, [])):
            bob.write({"engine/a.py": "A = 1\n"})
            branch = bob.share(["engine/a.py"], "A")["work_branch"]
            self.alice.write({"engine/c.py": "C = 1\n"})
            self.alice.share(["engine/c.py"], "C", mode="direct")
            self.assertIn("Git 2.38", bob.state()["actions"]["combine"]["why"])
            self.merge_on_github(branch, squash=True)
            self.assertTrue(bob.state()["pull_request"]["merged"])
            self.assertEqual(bob.team("/pull")["branch"], "main")

    def test_a_deleted_and_renamed_file_and_two_people_on_one_branch(self):
        alice, bob = self.alice, self.bob
        (bob.folder / "app_paths.py").unlink(missing_ok=True)
        moved = sorted(p for p in (bob.folder / "templates/fragment").glob("*.html"))[0]
        moved.rename(moved.with_name("renamed.html"))
        paths = [c["path"] for c in bob.state()["changes"]]
        branch = bob.share(paths, "Rename a section")["work_branch"]
        self.assertEqual(git(bob.folder, "status", "--porcelain"), "")
        # Alice takes the branch in her editor, commits to it and shares; Bob gets it although it is not merged.
        git(alice.folder, "fetch", "-q")
        git(alice.folder, "switch", "-q", branch)
        alice.write({"engine/together.py": "T = 1\n"})
        self.assertEqual(alice.share(["engine/together.py"], "On Bob's branch")["work_branch"], branch)
        self.assertEqual((bob.state()["behind"], bob.state()["actions"]["pull"]["ok"]), (1, True))
        bob.team("/pull")
        self.assertEqual((bob.branch(), (bob.folder / "engine/together.py").is_file()), (branch, True))

    @unittest.skipIf(os.name == "nt", "the stand-in for GitHub's tool is a shell script")
    def test_a_pull_request_opened_on_githubs_page_is_noticed(self):
        """Without GitHub's tool the console went on asking for a pull request that was open already."""
        bob = self.bob
        bob.write({"engine/a.py": "A = 1\n"})
        with mock.patch("shutil.which", side_effect=lambda name, *a, **k: None if name == "gh" else WHICH(name, *a, **k)):
            branch = bob.share(["engine/a.py"], "Add A", title="Add A")["work_branch"]
            git(self.github, "update-ref", "refs/pull/3/head", "main")  # another one
            before = bob.state()["pull_request"]
            self.assertEqual((before["created"], "/compare/" in before["url"]), (False, True))
            git(self.github, "update-ref", "refs/pull/12/head", branch)  # what "Create pull request" does
            self.assertFalse(bob.team("", method="GET")["pull_request"]["created"])  # nobody asked GitHub
            after = bob.state()["pull_request"]
            self.assertEqual((after["created"], after["url"]), (True, f"{ADDRESS}/pull/12"))
            bob.write({"engine/a.py": "A = 2\n"})
            self.assertIn("up to date", bob.share(["engine/a.py"], "A is two")["done"]["message"])

    def test_github_tool_creates_the_pull_request_when_it_is_signed_in(self):
        tools = self.home / "bin"
        tools.mkdir()
        fake = tools / "gh"
        fake.write_text('#!/bin/sh\nif [ "$2" = view ]; then exit 1; fi\ncat > "$(dirname "$0")/body"\nprintf "%s\\n" "$@" > "$(dirname "$0")/args"\necho https://github.com/team/pendulum/pull/7\n')
        fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
        self.bob.write({"engine/a.py": "A = 1\n"})
        with mock.patch.dict(os.environ, {"PATH": f"{tools}{os.pathsep}{os.environ['PATH']}"}):
            done = self.bob.share(["engine/a.py"], "Add A", title="Add A", description="Because.")
        self.assertEqual((done["pull_request"]["url"], done["pull_request"]["created"]), ("https://github.com/team/pendulum/pull/7", True))
        self.assertEqual((tools / "body").read_text(), "Because.")
        self.assertIn(done["work_branch"], (tools / "args").read_text().splitlines())


class Refusals(TeamCase):
    def setUp(self):
        super().setUp()
        self.alice = self.member("Alice")

    def test_publish_keeps_the_platform_copy_when_anything_fails(self):
        alice = self.alice
        alice.project = alice.call("POST", "/projects", {"name": "Pendulum"}, 201)["id"]
        self.assertIn("no module to publish", alice.team(method="GET")["actions"]["publish"]["why"])
        alice.write({p.relative_to(self.module).as_posix(): p.read_text() for p in self.module.rglob("*") if p.is_file()})
        original = alice.folder
        listed = lambda: sorted((p.as_posix(), p.read_bytes()) for p in original.rglob("*") if p.is_file())
        before = listed()
        hook = self.github / "hooks" / "pre-receive"
        hook.write_text("#!/bin/sh\nexit 1\n")
        hook.chmod(0o755)
        with mock.patch("module_platform.team.socket.create_connection"):
            alice.team("/publish", {"remote_url": ADDRESS}, 409)
        self.assertEqual((listed(), alice.folder, list(alice.modules.iterdir())), (before, original, []))
        hook.unlink()
        alice.write({"engine/key.py": "K = 'sk-ant-api03-x'\n"})
        self.assertIn("engine/key.py", alice.refused(alice.team("/publish", {"remote_url": ADDRESS}, 409)))
        (original / "engine/key.py").unlink()
        run = alice.call("POST", "/runs", {"goal": "x", "project_id": alice.project, "mode": "change"}, 201)["id"]
        alice.team("/publish", {"remote_url": ADDRESS})
        self.assertEqual(listed(), before)
        self.assertEqual(alice.call("GET", f"/runs/{run}")["module_path"], str(alice.modules / "Pendulum"))  # earlier runs work there too
        other = self.member("Other")
        other.project = other.call("POST", "/projects", {"name": "Second"}, 201)["id"]
        other.write({"main.py": "x = 1\n"})
        self.assertIn("already has files", other.refused(other.team("/publish", {"remote_url": ADDRESS}, 409)))

    def test_addresses(self):
        alice = self.alice
        for bad in ("/etc", "file:///etc", "ext::sh -c x", "http://github.com/a/b", "--upload-pack=x", "https://token@github.com/a/b", "ssh://x@y/z", "git@github.com:a b", ""):
            answer = alice.call("POST", "/projects/clone", {"url": bad}, 400)
            self.assertNotIn("token@", answer["error"]["message"])
        self.assertFalse(alice.modules.exists())
        with mock.patch("module_platform.team.socket.create_connection"):  # the host answers, git gets nothing
            answer = alice.call("POST", "/projects/clone", {"url": ADDRESS + "-missing"}, 409)
        self.assertEqual(answer["error"]["code"], "sign_in")
        self.assertIn("This computer", answer["error"]["message"])
        self.assertEqual(list(alice.modules.iterdir()), [])
        with mock.patch("module_platform.team.socket.create_connection", side_effect=OSError):
            self.assertIn("internet connection", alice.refused(alice.call("POST", "/projects/clone", {"url": ADDRESS + "-missing"}, 409)))

    def test_without_git_and_without_a_repository(self):
        alice = self.alice
        folder = self.home / "Plain"
        shutil.copytree(self.module, folder)
        alice.project = alice.call("POST", "/projects", {"name": "Plain", "module_path": str(folder)}, 201)["id"]
        state = alice.team(method="GET")
        self.assertEqual((state["git_installed"], state["repo"]), (True, False))
        self.assertIn("not a git repository", state["actions"]["share"]["why"])
        nowhere = dict.fromkeys(("PATH", "ProgramFiles", "LOCALAPPDATA"), "/nonexistent")  # also where the Windows installer puts git
        with mock.patch.dict(os.environ, nowhere):
            state = alice.team(method="GET")
            self.assertEqual((state["git_installed"], state["repo"]), (False, False))
            self.assertIn("Git is not installed", state["actions"]["pull"]["why"])
            self.assertIn("Git is not installed", alice.refused(alice.team("/pull", status=409)))

    def test_nothing_happens_during_a_merge_on_no_branch_or_while_agents_work(self):
        alice, bob = self.alice, self.member("Bob")
        self.published(alice)
        self.cloned(bob)
        git(alice.folder, "checkout", "-q", "--detach")
        self.assertIn("No branch", alice.refused(alice.team("/pull", status=409)))
        git(alice.folder, "switch", "-q", "main")
        bob.write({TAB: tab("BOB")})
        bob.share([TAB], "Bob", mode="direct")
        alice.write({TAB: tab("ALICE")})
        git(alice.folder, "commit", "-qam", "Alice")
        git(alice.folder, "fetch", "-q")
        with self.assertRaises(Exception):
            git(alice.folder, "merge", "origin/main")
        state = alice.team(method="GET")
        self.assertEqual((state["in_progress"], state["conflicts"]), ("merge", [TAB]))
        for action in ("/pull", "/combine"):
            self.assertIn("unresolved merge conflicts", alice.refused(alice.team(action, status=409)))
        self.assertIn("unresolved merge conflicts", alice.refused(alice.share([TAB], "x", 409)))
        git(alice.folder, "merge", "--abort")
        workflow = bob.app.extensions["module_foundry"]["workflow"]
        run = bob.call("POST", "/runs", {"goal": "x", "project_id": bob.project}, 201)["id"]
        workflow.claim(run)
        with mock.patch("module_platform.build.RELEASE_WAIT", 0.05):
            self.assertIn("agents are working", bob.team(method="GET")["actions"]["share"]["why"])
            self.assertEqual(bob.team("/pull", status=409)["error"]["code"], "busy")
        workflow.release(run)

    def test_an_ignored_file_is_never_replaced(self):
        alice, bob = self.alice, self.member("Bob")
        self.published(alice)
        self.cloned(bob)
        git(alice.folder, "add", "-f", "--", TAB)
        alice.write({"logs/run.log": "team's\n"})
        git(alice.folder, "add", "-f", "logs/run.log")
        git(alice.folder, "commit", "-qm", "by hand")
        git(alice.folder, "push", "-q")
        bob.write({"logs/run.log": "Bob's own\n"})
        self.assertIn("logs/run.log", bob.refused(bob.team("/pull", status=409)))
        self.assertEqual((bob.folder / "logs/run.log").read_text(), "Bob's own\n")
        bob.write({"engine/b.py": "B = 1\n"})
        bob.share(["engine/b.py"], "Bob")
        self.assertIn("logs/run.log", bob.refused(bob.team("/combine", status=409)))
        self.assertEqual((bob.folder / "logs/run.log").read_text(), "Bob's own\n")

    def test_a_team_can_start_from_an_empty_repository(self):
        alice, bob = self.alice, self.member("Bob")
        self.cloned(alice)
        self.cloned(bob)
        self.assertIn("still empty", alice.state()["actions"]["pull"]["why"])
        alice.write({p.relative_to(self.module).as_posix(): p.read_text() for p in self.module.rglob("*") if p.is_file()})
        done = alice.share([c["path"] for c in alice.state()["changes"]], "First version")  # nothing to compare a pull request with yet
        self.assertEqual((done["branch"], done["pull_request"], done["changes"], done["ahead"]), ("main", None, [], 0))
        self.assertEqual(bob.state()["behind"], 1)
        bob.team("/pull")
        self.assertTrue((bob.folder / TAB).is_file())
        bob.write({TAB: tab("BOB")})
        self.assertTrue(bob.share([TAB], "Tab")["work_branch"].startswith("bob/"))

    def test_a_remote_that_is_not_github_and_a_module_in_a_subfolder(self):
        alice = self.alice
        big = self.home / "course"
        git(self.home, "clone", "-q", str(self.github), str(big))
        shutil.copytree(self.module, big / "Pendulum")
        (big / "other.txt").write_text("1\n")
        git(big, "add", "-A")
        git(big, "commit", "-qm", "course")
        git(big, "push", "-q", "origin", "HEAD:main")
        alice.project = alice.call("POST", "/projects", {"name": "Pendulum", "module_path": str(big / "Pendulum")}, 201)["id"]
        alice.write({TAB: tab("X")})
        (big / "other.txt").write_text("2\n")
        self.assertEqual([c["path"] for c in alice.state()["changes"]], [TAB])
        done = alice.share([TAB], "Tab")
        self.assertIsNone(done["pull_request"]["url"])
        self.assertIn("Open a pull request for it on your git host", done["done"]["message"])
        self.assertEqual(git(big, "status", "--porcelain").strip(), "M other.txt")


class Pieces(unittest.TestCase):
    def test_what_is_not_shared(self):
        folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, folder, True)
        cases = {".env": ("X=1", True), ".env.example": ("KEY=", False), "server.pem": ("x", True), "id_ed25519": ("x", True), "a.py": ("print('sk-ant-...')", False),
                 "b.py": ("sk-ant-api03-AbC", True), "c.txt": ("-----BEGIN OPENSSH PRIVATE KEY-----", True), "d.py": ("<<<<<<< HEAD\na\n=======\nb\n>>>>>>> x\n", True),
                 "keyboard.py": ("def key(): pass", False), "e.md": ("Title\n=======\n", False)}
        for name, (text, refused) in cases.items():
            (folder / name).write_text(text)
            self.assertEqual(bool(unshareable.reason(folder, name)), refused, name)
        (folder / "big.csv").write_bytes(b"1," * unshareable.CHUNK + b"ghp_" + b"a" * 36)
        self.assertEqual(unshareable.reason(folder, "big.csv"), unshareable.SECRET)

    def test_the_pull_request_page_stays_under_githubs_limit(self):
        repo = module_repo.Repo(Path("."), branch="bob/x", default="main")
        url = TeamService._compare_url(ADDRESS, repo, {"title": "Données", "description": "Mesurer & vérifier\n" * 900})
        self.assertLessEqual(len(url), URL_LIMIT)
        body = parse_qs(urlsplit(url).query)["body"][0]
        self.assertTrue(body.startswith("Mesurer & vérifier\n") and body.endswith("…"))

    def test_addresses_and_names(self):
        for url in ("https://github.com/team/gas-laws", "https://github.com/team/gas-laws.git", "git@github.com:team/gas-laws.git"):
            self.assertEqual(module_repo.github_page(url), "https://github.com/team/gas-laws")
        self.assertIsNone(module_repo.github_page("https://gitlab.com/team/gas-laws"))
        self.assertEqual(module_repo.public_url("https://me:secret@github.com/a/b"), "https://github.com/a/b")
        self.assertEqual(history.slug("Bruit ajouté: Gauß & Łuk!"), "bruit-ajoute-gauss-uk")

    def test_git_answers_in_a_fixed_language_and_never_waits(self):
        with mock.patch.dict(os.environ, {"GIT_DIR": "/elsewhere", "SSH_ASKPASS": "x", "LC_ALL": "vi_VN.UTF-8"}):
            env = gitinfo.environment()
        self.assertEqual((env["LC_ALL"], env["GIT_TERMINAL_PROMPT"]), ("C", "0"))
        self.assertNotIn("GIT_DIR", env)
        self.assertNotIn("SSH_ASKPASS", env)


class HistoryNotes(LinkedModule):
    def test_a_finished_feature_leaves_a_note_that_later_planning_reads(self):
        provider = Scripted(on_build=lambda _: reply({"engine/extra.py": "X = 1\n"}))
        client = self.make_client({"replay": provider})
        project = self.link(client)
        old = self.mine / "docs/history/2026-01-02-noise.md"
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_text("# Noise slider\n\nBob chose Gaussian noise.\n")
        run = self.build(client, project, "Add a residual plot")
        planning = next(r for r in provider.requests if r.metadata.get("key") == "design_spec").messages[0]["content"]
        self.assertIn("Bob chose Gaussian noise.", planning)
        writing = next(r for r in provider.requests if r.metadata.get("key") == "file_set:build").messages[0]["content"]
        self.assertNotIn("docs/history", writing)
        path = self.events(run, "history.written")[0]["path"]
        text = (self.mine / path).read_text()
        for expected in ("Add a residual plot", "## Acceptance criteria", "AC1", "Method: ", "Automated tests: passed"):
            self.assertIn(expected, text)
        self.assertLess(len(text), history.NOTE_LIMIT + 100)
        again = self.events(self.build(client, project, "Add a residual plot"), "history.written")[0]["path"]
        self.assertNotEqual(again, path)  # never over an existing note

    def test_a_module_kept_in_the_platform_gets_no_note(self):
        client = self.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Inside"}).get_json()
        run = self.build(client, project["id"], "Build it")
        self.assertEqual(self.events(run, "history.written"), [])
        self.assertFalse((Path(project["module_dir"]) / "docs").exists())


if __name__ == "__main__":
    unittest.main()
