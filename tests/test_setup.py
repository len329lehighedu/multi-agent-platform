"""A fresh clone must work like the machine the platform was written on (2026-12-22: scipy, scikit-learn and
playwright were installed here but in no requirements file, so a clone lost ODE fits and the browser check)."""

import re
import unittest
from pathlib import Path

from module_platform.api import startup_notes

ROOT = Path(__file__).resolve().parents[1]


def names(path: Path) -> set[str]:
    lines = [line.split("#")[0].strip() for line in path.read_text(encoding="utf-8").splitlines()]
    return {re.split(r"[=<>!~\[ ]", line)[0].lower().replace("_", "-") for line in lines if line}


class SetupTests(unittest.TestCase):
    def test_every_requirement_is_pinned_in_the_lock(self):
        wanted, lock = names(ROOT / "requirements.in"), names(ROOT / "requirements.lock.txt")
        self.assertEqual(wanted - lock, set())
        self.assertLessEqual({"numpy", "scipy", "pandas", "scikit-learn", "playwright", "bokeh", "flask", "anthropic"}, wanted)
        for line in (ROOT / "requirements.lock.txt").read_text().splitlines():
            self.assertRegex(line, r"^\S+==\S+$")

    def test_the_example_env_holds_no_key(self):
        text = (ROOT / ".env.example").read_text(encoding="utf-8")
        self.assertRegex(text, r"(?m)^CLAUDE_API_KEY=$")
        self.assertNotIn("sk-", text)

    def test_startup_says_what_is_missing(self):
        every = {"numpy": "2", "scipy": "1", "pandas": "3", "scikit-learn": "1"}
        self.assertFalse([n for n in startup_notes("claude", "claude", True, every) if "WARNING" in n])
        text = "\n".join(startup_notes("replay", "claude", False, {"numpy": "2"}))
        self.assertIn("MODULE_FOUNDRY_PROVIDER=claude is not available", text)
        self.assertIn("browser check is off", text)
        self.assertIn("scipy, pandas, scikit-learn", text)


if __name__ == "__main__":
    unittest.main()
