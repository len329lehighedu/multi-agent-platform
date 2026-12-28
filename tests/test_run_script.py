"""`./run.sh`: nobody has to remember what Python is called on their computer."""

import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


@unittest.skipIf(os.name == "nt", "a shell script; Windows has run.bat")
class RunScriptTests(unittest.TestCase):
    def fake(self, folder: Path, name: str, new_enough: bool) -> None:
        path = folder / name
        path.write_text('#!/bin/sh\ncase "$1" in -c) exit %d;; esac\necho "%s $@ in $(pwd)"\n' % (0 if new_enough else 1, name))
        path.chmod(path.stat().st_mode | stat.S_IEXEC)

    def run_with(self, **pythons) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as folder:
            for name, ok in pythons.items():
                self.fake(Path(folder), name.replace("_", "."), ok)
            return subprocess.run([str(ROOT / "run.sh"), "--check", "two words"], cwd="/", capture_output=True, text=True, env={"PATH": f"{folder}:/usr/bin:/bin"})

    def test_the_first_python_that_is_new_enough_starts_the_platform(self):
        done = self.run_with(python3_14=False, python3_13=False, python3=False, python3_12=True)  # a computer may have newer ones
        self.assertEqual((done.returncode, done.stdout.strip()), (0, f"python3.12 run.py --check two words in {ROOT}"))

    def test_without_one_it_says_what_to_install(self):
        if any(Path(f, p).exists() for f in ("/usr/bin", "/bin") for p in ("python3.12", "python3.13", "python3.14")):
            self.skipTest("the system has a new Python of its own")
        done = self.run_with(python3_14=False, python3_13=False, python3_12=False, python3=False, python=False)
        self.assertEqual(done.returncode, 1)
        self.assertIn("python.org", done.stdout)

    def test_windows_line_endings_only_where_windows_reads_them(self):
        self.assertNotIn(b"\r", (ROOT / "run.sh").read_bytes())
        self.assertIn(b"run.py %*", (ROOT / "run.bat").read_bytes())


@unittest.skipUnless(os.name == "nt", "run.bat is for Windows")
class RunBatTests(unittest.TestCase):
    def test_the_platform_is_started_once_whatever_it_ends_with(self):
        """`py ... || python ...` started the platform a second time after Ctrl+C or an error."""
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "run.bat").write_bytes((ROOT / "run.bat").read_bytes())
            Path(folder, "run.py").write_text("import sys\nprint('started', sys.argv[1:])\nsys.exit(3)\n")
            done = subprocess.run(["cmd", "/c", str(Path(folder, "run.bat")), "--check"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.split("\n")[0].strip(), done.stdout.count("started")), (3, "started ['--check']", 1), done.stdout + done.stderr)


if __name__ == "__main__":
    unittest.main()
