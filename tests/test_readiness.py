"""Before anyone starts: what is missing on this computer, and how to get it."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from module_platform import gitinfo, readiness
from test_workflow import Helpers, Tweaked


def by_id(told):
    return {item["id"]: item for item in told["items"]}


class ReadinessTests(Helpers):
    def look(self, notice=None, git=True, version=True, name="Ann", known=True, manager=None, refused=None, browser=True, system="linux"):
        with mock.patch.multiple(gitinfo, installed=lambda: git, read=lambda *a: name), mock.patch.object(readiness.module_repo, "can_try_merges", return_value=version), \
                mock.patch.multiple(readiness, signed_in=lambda: known, _manager=lambda *a, **k: manager, refused=lambda: refused or {}), \
                mock.patch.object(readiness.visual, "available", return_value=browser), mock.patch.object(readiness.sys, "platform", system), \
                mock.patch.dict(os.environ):
            for variable in ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL"):
                os.environ.pop(variable, None)
            return readiness.look(notice)

    def test_a_ready_computer_has_nothing_to_do(self):
        told = self.look()
        self.assertEqual((told["missing"], told["ready"]), ([], {"build": True, "team": True}))
        self.assertFalse([i for i in told["items"] if "fix" in i])

    def test_without_git_modules_can_be_built_and_the_team_part_says_how(self):
        for system, wanted in (("win32", "Git for Windows"), ("darwin", "xcode-select --install"), ("linux", "package manager")):
            told = self.look(git=False, system=system)
            self.assertEqual((told["missing"], told["ready"]), (["git"], {"build": True, "team": False}))
            self.assertIn(wanted, str(by_id(told)["git"]))
            self.assertIn("GitHub Desktop alone is not enough", by_id(told)["git"]["text"])

    def test_a_name_and_a_sign_in_are_asked_for_before_the_first_pull_request(self):
        told = self.look(name=None, known=False)
        self.assertEqual(told["missing"], ["name", "github"])
        self.assertEqual(len(by_id(told)["name"]["commands"]), 2)
        self.assertEqual(by_id(told)["github"]["commands"], ["gh auth login"])
        self.assertEqual(told["ready"], {"build": True, "team": False})
        told = self.look(known=False, manager=mock.Mock(stdout="2.6"))  # Git for Windows brings the program that signs in
        self.assertEqual((by_id(told)["github"]["action"], told["ready"]["team"]), ("sign_in", True))

    def test_a_missing_key_and_blocked_packages(self):
        self.assertFalse(self.look(notice="No API key for claude")["ready"]["build"])
        self.assertTrue(self.look(refused={"pandas": "DLL load failed"})["ready"]["build"])
        self.assertFalse(self.look(refused={"numpy": "DLL load failed"})["ready"]["build"])

    def test_the_answer_never_holds_an_account_or_a_secret(self):
        listed = subprocess.CompletedProcess([], 0, stdout="ann-account\n", stderr="")
        with mock.patch.object(readiness, "_manager", return_value=listed), self.make_client({"replay": Tweaked()}) as client:
            told = client.get("/api/v1/readiness").get_data(as_text=True)
        self.assertIn('"github"', told)
        self.assertNotIn("ann-account", told)

    def test_git_is_found_where_its_installer_puts_it(self):
        """Installed while the platform runs: a program keeps the PATH its terminal had."""
        with tempfile.TemporaryDirectory() as folder:
            program = Path(folder, "Git", "cmd", "git.exe")
            program.parent.mkdir(parents=True)
            program.write_text("")
            with mock.patch.dict(os.environ, {"PATH": "", "ProgramFiles": folder}), mock.patch.object(gitinfo.os, "name", "nt"), \
                    mock.patch.object(gitinfo.shutil, "which", return_value=None), mock.patch.object(gitinfo, "read", side_effect=lambda *a: os.environ["PATH"]):
                gitinfo.installed()
                self.assertIn(str(program.parent), os.environ["PATH"])

    @unittest.skipUnless(os.name == "nt", "the sign-in button is for Git for Windows")
    def test_git_for_windows_brings_the_program_behind_the_sign_in_button(self):
        self.assertIsNotNone(readiness._manager("--version"))


if __name__ == "__main__":
    unittest.main()
