"""The repository, the agents and what they leave in a module are in English, whatever language the prompts are in."""

import re
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace

from module_platform import history
from module_platform.providers import ModelRequest
from module_platform.providers.base import system_text

ROOT = Path(__file__).resolve().parents[1]
VIETNAMESE = re.compile("[\u0102\u0103\u0110\u0111\u01a0\u01a1\u01af\u01b0\u1ea0-\u1ef9]")
WRITTEN = {".py", ".md", ".js", ".css", ".html", ".txt", ".toml", ".yml", ".yaml", ".sh", ".bat", ".json", ".example"}


class EnglishTests(unittest.TestCase):
    def test_no_file_of_the_repository_has_vietnamese_in_it(self):
        listed = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT, capture_output=True, encoding="utf-8")
        if listed.returncode:
            self.skipTest("not a git checkout")
        found = []
        for name in filter(None, listed.stdout.split("\0")):
            path = ROOT / name
            if name.startswith(".claude/") or path.suffix not in WRITTEN or not path.is_file():
                continue
            text = name + "\n" + path.read_text(encoding="utf-8", errors="replace")
            found += [f"{name}: {line.strip()[:80]}" for line in text.splitlines() if VIETNAMESE.search(line)]
        self.assertEqual(found, [])

    def test_every_model_call_is_told_to_write_english(self):
        text = system_text(ModelRequest("r", "builder", "You build.", ()))
        self.assertTrue(text.startswith("You build."))
        self.assertIn("write everything in English", text)
        for name in ("anthropic_provider", "openai_provider"):
            source = (ROOT / f"src/module_platform/providers/{name}.py").read_text(encoding="utf-8")
            self.assertIn("system_text(request)", source)
            self.assertNotIn("request.system_prompt", source)

    def test_a_note_or_pull_request_does_not_carry_a_prompt_in_another_language(self):
        event = lambda n, kind, **data: SimpleNamespace(sequence=n, type=kind, data=data)
        events = [event(1, "artifact.accepted", name="task_spec", artifact={"title": "Heat equation", "learning_objectives": ["See heat spread."]}),
                  event(2, "revision.requested", number=1, request="Agrandir la légende"),
                  event(3, "handoff.returned", **{"from": "builder", "summary": "Larger legend."}), event(4, "revision.completed", number=1),
                  event(5, "revision.requested", number=2, request="Plot \u03bb on a log axis"), event(6, "revision.completed", number=2)]
        run = SimpleNamespace(goal="Équation de la chaleur", events=events, messages=[])
        facts = history.summary(run)
        self.assertEqual((facts["title"], facts["goal"]), ("Heat equation", "See heat spread."))
        self.assertEqual(facts["changes"], ["Larger legend.", "Plot \u03bb on a log axis"])
        run.goal = "Show how heat spreads"
        self.assertEqual(history.summary(run)["goal"], "Show how heat spreads")


if __name__ == "__main__":
    unittest.main()
