"""docs/known-faults.md is only worth something while every test it names is there."""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class KnownFaults(unittest.TestCase):
    TEXT = (ROOT / "docs" / "known-faults.md").read_text(encoding="utf-8")

    def test_every_test_it_names_is_there(self):
        named = set(re.findall(r"`(test_\w+)\.(test_\w+)`", self.TEXT))
        self.assertGreater(len(named), 100)
        gone = [f"{file}.{test}" for file, test in sorted(named)
                if not (path := ROOT / "tests" / f"{file}.py").is_file() or not re.search(rf"def {test}\(", path.read_text(encoding="utf-8"))]
        self.assertEqual(gone, [], "renamed or removed: correct docs/known-faults.md too")

    def test_its_numbers_are_the_numbers_of_its_lines(self):
        parts = [part.count("\n- ") for part in self.TEXT.split("\n## ")[1:]]
        for number in (sum(parts), *parts):
            self.assertRegex(self.TEXT.split("\n## ")[0], rf"\b{number}\b")


if __name__ == "__main__":
    unittest.main()
