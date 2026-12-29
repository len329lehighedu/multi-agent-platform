"""Two people add a tab to one module at the same time and Git merges both; no page of theirs is lost.

Live, 2026-12-27: four developers on one module. Everyone who added a tab edited the entry file's list and a test's tab
count (a certain conflict), and seven page sections were written that never appeared in the menu."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from module_platform import artifacts, layout

ENTRY = ("from bokeh.io import curdoc\nfrom module_tabs import build_tabs\nfrom module_theme import THEME\n\n\ndef build_app():\n    return build_tabs(None, {})\n\n\n"
         "curdoc().theme = THEME\ncurdoc().add_root(build_app())\n")
INDEX = '{% extends "base.html" %}\n{% block title %}T{% endblock %}\n{% block heading %}T{% endblock %}\n'


def tab(name: str) -> str:
    return (f"from bokeh.models import Div\nfrom module_theme import ok, status_div\n\n\ndef {name}_tab_layout(engine, storage):\n    status = status_div()\n"
            f"    def refresh():\n        storage.setdefault('opened', []).append('{name}')\n        ok(status, 'opened')\n    return Div(text='{name}'), {{'refresh': refresh}}\n")


def files(**named) -> dict:
    return {"files": [{"path": path, "content": text} for path, text in named.pop("items").items()]}


def ui(tabs=(), sections=()) -> dict:
    return {"tabs": [{"id": i, "title": t} for i, t in tabs], "sections": [{"name": n, "label": l} for n, l in sections]}


class PartsTests(unittest.TestCase):
    def setUp(self):
        self.module = Path(tempfile.mkdtemp()) / "Gas_Laws"
        self.module.mkdir()
        self.addCleanup(shutil.rmtree, self.module.parent, ignore_errors=True)

    def write(self, module: Path, file_set: dict) -> None:
        for item in file_set["files"]:
            path = module / item["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(item["content"], encoding="utf-8")
        layout.scaffold(module)

    def first_version(self) -> None:
        first = files(items={"Gas_Laws.py": ENTRY, "templates/index.html": INDEX, "tabs/__init__.py": '"""Tabs."""\n', "tabs/train_tab.py": tab("train"), "tabs/predict_tab.py": tab("predict"),
                             "templates/fragment/storyline.html": "<p>story</p>\n", "templates/fragment/questions.html": "<p>q</p>\n",
                             "tests/test_smoke.py": "self.assertEqual(len(tabs.tabs), 2)\nself.assertEqual(len(rows), 2)\n"})
        artifacts.register_parts(first, ui([("train", "Train & Validate"), ("predict", "Predict")], [("storyline", "About"), ("questions", "Questions")]), self.module)
        self.write(self.module, first)

    def opened(self, module: Path) -> dict:
        """What the running app and page show, asked in a fresh process."""
        code = ("import json, re, os\nos.environ['BOKEH_URL'] = 'http://127.0.0.1:1/x'\nimport module_tabs, flask_app\nstorage = {}\ntabs = module_tabs.build_tabs(None, storage)\n"
                "for i in list(range(1, len(tabs.tabs))) + [0]: tabs.active = i\n"
                "page = flask_app.app.test_client().get('/').get_data(as_text=True)\n"
                "print(json.dumps({'tabs': [t.title for t in tabs.tabs], 'opened': storage['opened'], 'menu': re.findall(r'data-page=\"(\\w+)\">([^<]+)<', page)}))")
        done = subprocess.run([sys.executable, "-c", code], cwd=module, env={**os.environ, "PYTHONPATH": str(module)}, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        import json
        return json.loads(done.stdout.strip().splitlines()[-1])

    def feature(self, module: Path, name: str, title: str) -> dict:
        made = files(items={f"tabs/{name}_tab.py": tab(name), f"templates/fragment/{name}.html": f"<p>{name}</p>\n"})
        artifacts.register_parts(made, ui([(name, title)], [(name, title)]), module)
        return made

    def test_the_app_finds_its_tabs_and_sections_in_order(self):
        self.first_version()
        seen = self.opened(self.module)
        self.assertEqual(seen["tabs"], ["Train & Validate", "Predict"])
        self.assertEqual(seen["opened"], ["train", "predict", "train"])  # the first tab is open from the start; opening a tab refreshes that tab, not its neighbour
        self.assertEqual(seen["menu"], [["storyline", "About"], ["questions", "Questions"]])
        smoke = (self.module / "tests/test_smoke.py").read_text()
        self.assertIn("assertGreaterEqual(len(tabs.tabs), 2)", smoke)
        self.assertIn("assertEqual(len(rows), 2)", smoke)

    @unittest.skipUnless(shutil.which("git"), "git")
    def test_two_people_add_a_tab_at_once_and_git_merges_both(self):
        self.first_version()
        git = lambda *args: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.test", *args], cwd=self.module, capture_output=True, text=True)
        git("init", "-q", "-b", "main"), git("add", "-A"), git("commit", "-qm", "first")
        for name, title in (("cv", "Cross-validation"), ("correlation", "Correlated \u201cfeatures\u201d")):
            git("switch", "-q", "main"), git("switch", "-qc", name)
            self.write(self.module, self.feature(self.module, name, title))
            git("add", "-A"), git("commit", "-qm", name)
        git("switch", "-q", "main")
        for name in ("cv", "correlation"):
            merged = git("merge", "-q", "--no-edit", name)
            self.assertEqual(merged.returncode, 0, merged.stdout + merged.stderr)
        seen = self.opened(self.module)
        self.assertEqual(seen["tabs"], ["Train & Validate", "Predict", "Correlated \u201cfeatures\u201d", "Cross-validation"])
        self.assertEqual([name for name, _ in seen["menu"]], ["storyline", "correlation", "cv", "questions"])

    def test_a_module_that_lists_its_sections_gets_the_new_one_in_the_list(self):
        (self.module / "templates").mkdir()
        (self.module / "templates/index.html").write_text(INDEX.replace("\n", '\n{% set sections = [("storyline", "About"), ("questions", "Questions")] %}\n', 1))
        (self.module / "Gas_Laws.py").write_text("curdoc().add_root(Tabs(tabs=[a, b]))\n")
        made = self.feature(self.module, "cv", "Cross-validation")
        index = next(f["content"] for f in made["files"] if f["path"] == "templates/index.html")
        self.assertIn('[("storyline", "About"), ("cv", "Cross-validation"), ("questions", "Questions")]', index)
        self.assertNotIn("TAB = ", made["files"][0]["content"])  # its entry lists the tabs itself
        again = artifacts.register_parts(made, ui([], [("cv", "Cross-validation")]), self.module)
        self.assertEqual(again, [])

    def test_one_part_under_two_names_becomes_one_file(self):
        design = {"files": [{"path": "tabs/correlation_tab.py", "role": "tab"}, {"path": "templates/fragment/correlation.html", "role": "page"}, {"path": "engine/a.py", "role": "engine"}],
                  "criteria_map": [{"criterion_id": "AC1", "implementation": "tabs/correlation_tab.py: correlation_tab_layout draws it"}]}
        existing = {"tabs/fit_tab.py", "templates/fragment/storyline.html"}
        self.assertEqual(artifacts.match_part_names(design, ui([("corr", "Correlation")], [("correlation", "Correlation"), ("storyline", "About")]), existing), ["tabs/correlation_tab.py is tabs/corr_tab.py"])
        self.assertEqual([f["path"] for f in design["files"]], ["tabs/corr_tab.py", "templates/fragment/correlation.html", "engine/a.py"])
        self.assertEqual(design["criteria_map"][0]["implementation"], "tabs/corr_tab.py: corr_tab_layout draws it")
        two = {"files": [{"path": "tabs/alpha_tab.py"}, {"path": "tabs/beta_tab.py"}]}
        self.assertEqual(artifacts.match_part_names(two, ui([("gamma", "G"), ("delta", "D")]), set()), [])  # nothing says which is which

    def test_a_tab_without_its_place_follows_the_plan(self):
        """Live (2026-12-28): two tabs came with a title and no order, and the app sorted them by name."""
        made = files(items={"Sorting.py": "build_tabs(Engine(), {})", "tabs/stepping_tab.py": tab("stepping") + '\nTAB = {"title": "Stepping"}\n',
                            "tabs/growth_tab.py": tab("growth") + "\nTAB = {'title': 'Growth', 'order': 70}\n"})
        artifacts.register_parts(made, ui([("stepping", "Stepping"), ("growth", "Growth")]), self.module)
        by_path = {f["path"]: f["content"] for f in made["files"]}
        self.assertIn('TAB = {"order": 10, "title": "Stepping"}', by_path["tabs/stepping_tab.py"])
        self.assertIn("TAB = {'title': 'Growth', 'order': 70}", by_path["tabs/growth_tab.py"])

    def test_a_rewritten_page_keeps_its_menu(self):
        """Live (2026-12-28): asked for a dark page, the Builder wrote index.html anew, and the menu of eight sections was gone."""
        (self.module / "templates").mkdir(parents=True, exist_ok=True)
        (self.module / "templates" / "index.html").write_text('{% extends "base.html" %}\n{% set sections = [("storyline", "About"), ("questions", "Questions")] %}\n')
        made = files(items={"templates/index.html": '{% extends "base.html" %}\n{% block head %}<style>body { color: white }</style>{% endblock %}\n'})
        artifacts.register_parts(made, None, self.module)
        text = made["files"][0]["content"]
        self.assertTrue(text.startswith('{% extends "base.html" %}\n{% set sections = [("storyline", "About"), ("questions", "Questions")] %}'), text)
        self.assertIn("color: white", text)

    def test_the_kit_is_nobodys_to_change(self):
        self.first_version()
        made = files(items={"module_tabs.py": "changed", "tabs/cv_tab.py": tab("cv"), "module_theme.py": "changed"})
        self.assertEqual(sorted(artifacts.drop_kit_files(made, self.module)), ["module_tabs.py", "module_theme.py"])
        self.assertEqual([f["path"] for f in made["files"]], ["tabs/cv_tab.py"])
        (self.module / "module_theme.py").write_text("# the developer's own theme\n")
        self.assertEqual(artifacts.drop_kit_files(files(items={"module_theme.py": "changed", "a.py": ""}), self.module), [])
        # A theme that keeps every name is a real edit (larger axis labels), and a person who asks for another look gets it.
        (self.module / "module_theme.py").write_text("# Module Foundry\nCONTROL_WIDTH = 320\nAXIS = '13px'\n")
        made = files(items={"module_theme.py": "CONTROL_WIDTH = 320\nAXIS = '16px'\ndef banner(): pass\n", "module_tabs.py": "", "a.py": ""})
        self.assertEqual(artifacts.drop_kit_files(made, self.module), ["module_tabs.py"])
        self.assertEqual(artifacts.drop_kit_files(files(items={"module_theme.py": "AXIS = '16px'\n", "a.py": ""}), self.module), ["module_theme.py"])
        (self.module / "static" / "css").mkdir(parents=True, exist_ok=True)
        (self.module / "static" / "css" / "module.css").write_text("/* Module Foundry */")
        style = {"static/css/module.css": "body { background: black }", "a.py": ""}
        self.assertEqual(artifacts.drop_kit_files(files(items=style), self.module), ["static/css/module.css"])
        self.assertEqual(artifacts.drop_kit_files(files(items=style), self.module, look=True), [])

    def test_a_new_module_gets_the_kit_and_not_the_builders_stand_in(self):
        """Live, 2026-12-28: the Builder wrote a "placeholder" module_theme.py, and the module's plots ran past the edge of a narrow window."""
        with tempfile.TemporaryDirectory() as folder:
            made = files(items={"module_theme.py": "# placeholder", "tabs/a_tab.py": "import module_theme\n"})
            self.assertEqual(artifacts.drop_kit_files(made, Path(folder), new=True), ["module_theme.py"])
            self.assertEqual([f["path"] for f in made["files"]], ["tabs/a_tab.py"])

    def test_a_long_row_of_tab_titles_wraps(self):
        """Live PCA module (2026-12-27): ten titles in one row made the page wider than the screen; two visual fixes changed the plots."""
        self.first_version()
        code = ("from bokeh.document import Document\nimport module_tabs, module_theme\ndoc = Document()\ndoc.theme = module_theme.THEME\ntabs = module_tabs.build_tabs(None, {})\n"
                "doc.add_root(tabs)\nprint(tabs.stylesheets)")
        done = subprocess.run([sys.executable, "-c", code], cwd=self.module, env={**os.environ, "PYTHONPATH": str(self.module)}, capture_output=True, text=True)
        self.assertIn("flex-wrap: wrap", done.stdout, done.stderr[-800:])

    def test_a_rewritten_part_keeps_its_place(self):
        self.first_version()
        again = files(items={"templates/fragment/storyline.html": "<p>better</p>\n", "tabs/train_tab.py": tab("train") + '\nTAB = {"title": "Train", "order": 5}\n'})
        artifacts.register_parts(again, ui([("train", "Train & Validate")], [("storyline", "About")]), self.module)
        self.write(self.module, again)
        seen = self.opened(self.module)
        self.assertEqual(seen["menu"][0], ["storyline", "About"])
        self.assertEqual(seen["tabs"], ["Train", "Predict"])


if __name__ == "__main__":
    unittest.main()
