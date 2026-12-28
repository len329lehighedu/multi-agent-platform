"""run.py, the one command a teammate types. The whole path (a fresh clone, real installs) is a job in .github/workflows/tests.yml."""

import ast
import contextlib
import importlib.util
import io
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


def load(root: Path):
    spec = importlib.util.spec_from_file_location("run_script", ROOT / "run.py")
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)
    script.ROOT = str(root)
    return script


class RunTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp()) / "a folder with a space"
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root.parent, True)
        for name in ("requirements.lock.txt", ".env.example"):
            shutil.copy(ROOT / name, self.root / name)
        self.run = load(self.root)
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "OPENAI", "MODULE_FOUNDRY")) and k != "PORT"}
        patched = mock.patch.dict("os.environ", clean, clear=True)
        patched.start()
        self.addCleanup(patched.stop)

    def call(self, function, *arguments):
        """(exit code or result, everything printed)"""
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            try:
                result = function(*arguments)
            except SystemExit as stopped:
                result = stopped.code
        return result, out.getvalue()

    def fake_venv(self):
        python = Path(self.run.venv_python())
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")

    def test_an_old_python_can_read_the_script(self):
        """A syntax error is what someone on macOS's own Python 3.9, or on `python` = 2.7, would see otherwise."""
        tree = ast.parse((ROOT / "run.py").read_text(encoding="utf-8"))
        new = (ast.JoinedStr, ast.AnnAssign, ast.NamedExpr, ast.Match, ast.AsyncFunctionDef, ast.Nonlocal)
        for node in ast.walk(tree):
            self.assertNotIsInstance(node, new, getattr(node, "lineno", ""))
            if isinstance(node, ast.FunctionDef):
                self.assertFalse(node.returns or node.args.kwonlyargs or [a for a in node.args.args if a.annotation], node.name)
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [node.module] if isinstance(node, ast.ImportFrom) else [a.name for a in node.names]
                self.assertTrue(set(names) <= set(sys.stdlib_module_names), names)
        (ROOT / "run.py").read_bytes().decode("ascii")  # Python 2 refuses other letters without a coding line

    def test_an_old_python_gets_a_plain_message_and_the_name_of_a_newer_one(self):
        with mock.patch.object(self.run.sys, "version_info", (3, 9, 6)):
            with mock.patch.object(self.run, "other_python", return_value="python3.13"):
                code, text = self.call(self.run.start, None)
            self.assertEqual(code, 1)
            self.assertIn("needs Python 3.12 to 3.14; this is Python 3.9", text)
            self.assertIn("python3.13 run.py", text)
            with mock.patch.object(self.run, "other_python", return_value=None):
                self.assertIn("python.org", self.call(self.run.start, None)[1])
        self.assertFalse((self.root / ".venv").exists())

    def test_a_python_too_new_for_the_packages_is_not_used(self):
        """GitHub's Windows for ARM had 3.15 (2026-12-27): `py -3` took it, and pip failed after minutes of compiling numpy."""
        with mock.patch.object(self.run.sys, "version_info", (3, 15, 3)), mock.patch.object(self.run, "other_python", return_value=None):
            code, text = self.call(self.run.start, None)
        self.assertEqual(code, 1)
        self.assertIn("this is Python 3.15. It is too new", text)
        self.assertIn("Install Python 3.14 from", text)
        for version, fits in (((3, 11), False), ((3, 12), True), ((3, 14), True), ((3, 15), False)):  # an environment made earlier
            with mock.patch.object(self.run, "version_of", return_value=version):
                self.assertEqual(self.run.venv_ready(), fits, version)

    def test_check_changes_nothing_and_never_prints_a_key(self):
        before = sorted(self.root.rglob("*"))
        code, text = self.call(self.run.main, ["--check", "--port", "8169"])
        self.assertEqual(code, 1)
        self.assertIn("the next start creates .env", text)
        self.assertEqual(sorted(self.root.rglob("*")), before)
        (self.root / ".env").write_text("CLAUDE_API_KEY=very-secret  # mine\nMODULE_FOUNDRY_PROVIDER='claude'\n", encoding="utf-8")
        code, text = self.call(self.run.main, ["--check", "--port", "8169"])
        self.assertRegex(text, r"ready +API key +set, for claude")
        self.assertNotIn("secret", text)

    def test_check_reports_git_without_needing_it(self):
        (self.root / ".env").write_text("MODULE_FOUNDRY_PROVIDER=replay\n", encoding="utf-8")
        real = self.run.ask
        for git, expected in (({"--version": None}, "not installed"), ({"--version": "git 2", "user.name": None, "user.email": None}, "user.name"),
                              ({"--version": "git 2", "user.name": "An", "user.email": "an@x.edu"}, "An <an@x.edu>")):
            with mock.patch.object(self.run, "ask", side_effect=lambda c, git=git: "/x" if c[0] == "xcode-select" else git[c[-1]] if c[0] == "git" else real(c)), \
                    mock.patch.object(self.run, "port_taken", return_value=False):
                code, text = self.call(self.run.check, 8169)
            self.assertEqual(code, 0, text)
            self.assertIn(expected, next(line for line in text.splitlines() if " git " in line))

    def test_check_names_a_taken_port_from_the_env_file(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = other.getsockname()[1]
            (self.root / ".env").write_text(f"PORT={port}\n", encoding="utf-8")
            code, text = self.call(self.run.main, ["--check"])
        self.assertEqual(code, 1)
        self.assertRegex(text, rf"to do +port +{port} is in use")

    def test_packages_are_installed_only_when_the_list_changed(self):
        self.fake_venv()
        with mock.patch.object(self.run.subprocess, "call", return_value=0) as pip:
            self.call(self.run.install)
            self.call(self.run.install)
            self.assertEqual(pip.call_count, 1)
            with open(self.root / "requirements.lock.txt", "a", encoding="utf-8") as lock:  # a git pull
                lock.write("new==1\n")
            self.call(self.run.install)
            self.assertEqual(pip.call_count, 2)
        with open(self.root / "requirements.lock.txt", "a", encoding="utf-8") as lock:
            lock.write("newer==1\n")
        with mock.patch.object(self.run.subprocess, "call", return_value=1):  # no internet: tried again next time
            code, text = self.call(self.run.install)
        self.assertEqual(code, 1)
        self.assertIn("could not be installed", text)
        self.assertFalse(self.run.packages_ready())

    def test_env_file_is_made_once_and_the_user_is_told_where_the_key_goes(self):
        for step in ("make_venv", "install"):
            mock.patch.object(self.run, step).start()
        self.addCleanup(mock.patch.stopall)
        for windows in (False, True):
            with mock.patch.object(self.run, "WINDOWS", windows), mock.patch.object(self.run.os, "execve") as replace, \
                    mock.patch.object(self.run.os, "chdir"), mock.patch.object(self.run.subprocess, "Popen") as child:
                child.return_value.wait.side_effect = [KeyboardInterrupt, 0]  # Ctrl+C reaches both; the platform ends first
                code, text = self.call(self.run.start, 8169)
                command = child.call_args.args[0] if windows else replace.call_args.args[1]
                values = child.call_args.kwargs["env"] if windows else replace.call_args.args[2]
            self.assertIn("put your key after CLAUDE_API_KEY=", text)
            self.assertIn(str(self.root / ".env"), text)
            self.assertEqual(command[1:], ["-m", "module_platform"])
            self.assertTrue(command[0].endswith("python.exe" if windows else "python"))
            self.assertEqual((values["PORT"], values["PYTHONUTF8"]), ("8169", "1"))
        self.assertEqual((self.root / ".env").read_bytes(), (ROOT / ".env.example").read_bytes())
        (self.root / ".env").write_text("CLAUDE_API_KEY=mine\nMODULE_FOUNDRY_PROVIDER=claude\n", encoding="utf-8")
        self.call(self.run.make_env_file)
        self.assertIn("mine", (self.root / ".env").read_text(encoding="utf-8"))
        self.assertIsNone(self.run.key_problem(self.run.settings()))

    def test_a_broken_environment_is_made_again(self):
        """A .venv copied from another computer, or whose Python was removed, has a python that does not start."""
        self.fake_venv()
        with mock.patch.object(self.run.subprocess, "call", return_value=1) as made:
            code, text = self.call(self.run.make_venv)
        self.assertEqual(code, 1)
        self.assertIn("--clear", made.call_args.args[0])
        self.assertIn("making it again", text)

    def test_a_name_the_terminal_cannot_show_does_not_stop_the_start(self):
        raw = io.BytesIO()
        terminal = io.TextIOWrapper(raw, encoding="cp1252")
        with contextlib.redirect_stdout(terminal):
            self.run.say("commits carry the name Łukasz")
        self.assertIn(b"?ukasz", raw.getvalue())

    def test_help_runs(self):
        done = subprocess.run([sys.executable, str(ROOT / "run.py"), "--help"], capture_output=True, encoding="utf-8")
        self.assertIn("--check", done.stdout)


if __name__ == "__main__":
    unittest.main()
