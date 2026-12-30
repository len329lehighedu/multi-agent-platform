"""Faults found by reading the files, before anything runs: a name that is not there, in the module or in a library."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from module_platform import artifacts, static_pass
from module_platform.providers.base import ModelResponse
import test_build  # as modules: their own tests must not run again here
import test_workflow
from test_build import ENGINE, Scripted, reply
from test_workflow import Tweaked


def texts(**files):
    return {name.replace("__", "/").replace("//init/", "/__init__") + ".py": text for name, text in files.items()}


def found(**files):
    return [end["text"] for end in static_pass.find(texts(**files), sys.executable)]


class NamesOfTheModule(unittest.TestCase):
    MODEL = "import math\nLIMIT = 3\n\n\ndef fit(xs):\n    return xs\n"

    def test_a_name_another_file_does_not_define_is_found_with_what_it_has(self):
        said, = found(tabs__a_tab="from engine.x import fit, missing\n", engine__x=self.MODEL)
        self.assertIn('tabs/a_tab.py:1 uses "missing" from engine/x.py, which does not define it (it has ', said)
        self.assertIn("fit", said.split("it has")[1])

    def test_a_running_average_that_counts_zeros_beside_the_data(self):
        code = "import numpy as np\n\n\ndef mean(x, k=20):\n    window = np.ones(k) / k\n    return np.convolve(x, window, mode='%s')\n"
        said, = found(engine__x=code % "same")
        self.assertIn("engine/x.py:6 takes a running average", said)
        self.assertEqual(found(engine__x=code % "valid"), [])
        self.assertEqual(found(engine__x="import numpy as np\n\n\ndef mean(x, k):\n    return np.convolve(x, np.ones(k), 'same') / np.convolve(np.ones(len(x)), np.ones(k), 'same')\n"), [])
        self.assertEqual(found(engine__x="import numpy as np\n\n\ndef edges(x):\n    return np.convolve(x, [1, 0, -1], mode='same')\n"), [])

    def test_also_through_the_module_and_through_a_file_that_is_not_there(self):
        said = found(tabs__a_tab="from engine import x\nimport engine.x as em\nfrom engine.gone import z\nprint(x.fit, x.other, em.third)\n", engine__x=self.MODEL)
        self.assertEqual(len(said), 3, said)
        self.assertIn('imports from "engine.gone", but the module has no such file', said[0])
        self.assertIn('uses "other" from engine/x.py', said[1])
        self.assertIn('uses "third" from engine/x.py', said[2])

    def test_a_name_that_is_only_inside_a_function_or_a_class_cannot_be_imported(self):
        said = found(tabs__a_tab="from engine.x import fit, rows, LAST\n", engine__x="class Model:\n    def fit(self):\n        global LAST\n        LAST = rows = 1\n")
        self.assertEqual(len(said), 2, said)
        self.assertIn('uses "fit" from engine/x.py, which does not define it at its top level, only inside a function or class (it has Model)', said[0])

    def test_beside_the_file_and_in_a_package_with_a_file_of_its_own_name(self):
        said = found(engine__engine="from . import x\nfrom engine import y\nx.gone(y.lost, y.kept)\n\n\nclass Engine:\n    def y(self):\n        pass\n", engine__x="", engine__y="kept = 1\n")
        self.assertEqual([line.split(",")[0] for line in said], ['engine/engine.py:3 uses "gone" from engine/x.py', 'engine/engine.py:3 uses "lost" from engine/y.py'])

    def test_a_word_that_ends_like_version_is_no_other_way(self):
        self.assertEqual(len(found(tabs__a_tab="from engine import x\n\n\ndef show(conversion):\n    return x.gone() if conversion > 0.5 else None\n", engine__x="")), 1)

    def test_names_made_while_running(self):
        for made in ("exec('late = 1')", "for name in ['late']:\n    vars()[name] = 1", "import sys\nsetattr(sys.modules[__name__], 'late', 1)"):
            self.assertEqual(found(a="from b import late\n", b=made + "\n"), [], made)

    def test_a_virtual_environment_in_the_folder_is_not_read(self):
        with tempfile.TemporaryDirectory() as folder:
            for path in ("app.py", ".venv/lib/x.py", "tabs/venv/x.py"):
                Path(folder, path).parent.mkdir(parents=True, exist_ok=True)
                Path(folder, path).write_text("x = 1\n", encoding="utf-8")
            self.assertEqual(list(static_pass.sources(Path(folder))), ["app.py"])

    def test_every_way_a_name_can_be_there(self):
        self.assertEqual(found(
            tabs__a_tab="from engine.x import fit, math, LIMIT, Late\nfrom engine import x, Engine\nfrom engine.many import anything\nfrom engine.lazy import more\n"
                        "from .b_tab import part\nfrom . import b_tab\nx.LEVEL = 2\nprint(x.LEVEL, x.__name__)\n\n\ndef show(engine):\n    return engine.whatever\n",
            tabs__b_tab="def part():\n    pass\n", engine____init__="from .x import fit\n\n\nclass Engine:\n    pass\n",
            engine__x=self.MODEL + "try:\n    import fast as Late\nexcept ImportError:\n    Late = None\n",
            engine__many="from math import *\n", engine__lazy="def __getattr__(name):\n    return name\n",
            tests__test_a="from helpers import build\nfrom tabs.a_tab import show\n", tests__helpers="def build():\n    pass\n"), [])

    def test_a_file_of_the_standard_librarys_name_in_a_folder_is_not_meant(self):
        self.assertEqual(found(engine__a="from statistics import mean\n", engine__statistics="def spread():\n    pass\n"), [])

    def test_the_kit_the_platform_adds_counts_as_written(self):
        with tempfile.TemporaryDirectory() as folder:
            files = [{"path": "tabs/a_tab.py", "content": "from module_theme import control_panel, draw_points, nothing_like_it\n"}]
            said, = static_pass.slips({"files": files}, Path(folder), sys.executable)
        self.assertIn('"nothing_like_it" from module_theme.py', said["text"])
        self.assertIn("the platform writes that file", said["text"])  # what the Builder writes there is dropped


class NamesOfALibrary(unittest.TestCase):
    def test_a_package_that_is_not_installed(self):
        said, = found(tests__test_a="import a_package_nobody_has\n")
        self.assertIn('imports "a_package_nobody_has", which is not installed where this module runs', said)

    def test_names_and_keywords_bokeh_does_not_have(self):
        said = found(tabs__a_tab="\n".join([
            "from bokeh.models import Panels, Slider, Button, Div", "from bokeh.plotting import figure", "import bokeh.models as bm", "",
            "p = figure(plot_width=300, x_axis_label='t', tools='pan')", "p.vbar(x=[1], top=[2], width=0.5, x_offset=1)", "p.plot_height = 200",
            "s = Slider(title='k', start=0, end=1, value=0, stepp=1)", "b = Button(label='Go')", "print(b.clicks)", "bm.Sliders()", "from bokeh import models", "models.Buttons"]))
        for number, words in ((1, '"Panels"'), (5, '"plot_width", which it does not have (there is width)'), (6, 'vbar() the keyword "x_offset"'),
                              (7, '"p.plot_height", but a figure has no'), (8, "(there is step)"), (10, 'a Button has no "clicks" (there is on_click)'), (11, '"bm.Sliders"'), (13, '"models.Buttons"')):
            self.assertTrue(any(line.startswith(f"tabs/a_tab.py:{number} ") and words in line for line in said), (number, said))
        self.assertEqual(len(said), 8, said)

    def test_the_old_panel_of_a_tab(self):
        """Bokeh 3.8 has a Panel again, for something else: only its keywords give it away."""
        self.assertIn("TabPanel", " ".join(found(app="from bokeh.models import Div, Panel\nPanel(child=Div(), title='Train')\n")))

    def test_select_with_a_class_and_select_as_a_list(self):
        said = found(tests__test_a="\n".join([
            "from bokeh.layouts import column", "from bokeh.models import Button, Slider", "layout = column()", "layout.select_one(Slider)",
            "layout.select({'type': Slider})[0]", "buttons = layout.select({'type': Button})", "print(len(buttons))"]))
        self.assertEqual([line.split(" ")[0] for line in said], ["tests/test_a.py:4", "tests/test_a.py:5", "tests/test_a.py:7"])
        self.assertIn('select_one({"type": Slider})', said[0])

    def test_select_in_its_other_spellings(self):
        said = found(tests__test_a="from bokeh.models import HoverTool, Slider\n\n\ndef look(layout, plot):\n    layout.select_one(type=Slider)\n    layout.select(dict(type=Slider))[0]\n"
                                   "    plot.select(type=HoverTool)[0]\n    plot.select(dict(type=HoverTool))[0]\n")
        self.assertEqual([line.split(" ")[0] for line in said], ["tests/test_a.py:5", "tests/test_a.py:6"])

    def test_code_that_is_right_is_left_alone(self):
        self.assertEqual(found(tabs__a_tab="\n".join([
            "import numpy as np", "from bokeh.layouts import column, gridplot", "from bokeh.models import Button, ColumnDataSource, HoverTool, Slider", "from bokeh.plotting import figure",
            "source = ColumnDataSource(data={'x': [1]})", "p = figure(width=300, x_range=(0, 1), active_scroll=None, y_axis_type='log')",
            "p.scatter('x', 'x', source=source, size=3, marker='circle', color='red', legend_label='a', hover_color='blue', muted_alpha=0.1, name='k', level='glyph')",
            "p.image(image=[[[1]]], x=0, y=0, dw=1, dh=1, alpha=0.5)", "p.circle([1], [1], size=4)", "p.scatter([1], [1], radius=0.1)", "p.xaxis.axis_label = 't'", "p.legend.location = 'left'",
            "p.select(HoverTool)[0]", "layout = column(p, gridplot([[p]], width=3), sizing_mode='stretch_width')", "found = list(layout.select({'type': Slider}))", "found[0].value",
            "np.random.default_rng(0)", "np.linalg.norm([1])", "options = {'width': 3}", "figure(**options)"])), [])

    def test_a_way_round_for_another_version_or_computer_is_left_alone(self):
        self.assertEqual(found(a="\n".join([
            "import sys", "import numpy as np", "try:", "    import a_package_nobody_has", "    from numpy import trapz_old", "except ImportError:", "    trapz_old = None",
            "area = np.trapz_new if hasattr(np, 'trapz_new') else None", "if sys.platform == 'win32':", "    import winreg_only"])), [])

    def test_a_name_that_is_bound_twice_is_left_alone(self):
        self.assertEqual(found(a="from bokeh.plotting import figure\np = figure()\n\n\ndef draw(p, figure):\n    figure(plot_width=3)\n    return p.anything\n"), [])

    def test_an_interpreter_that_cannot_be_asked_says_nothing(self):
        self.assertEqual(static_pass.find(texts(a="import a_package_nobody_has\n"), "/no/such/python"), [])


class WhatAnAnswerBreaks(unittest.TestCase):
    def test_a_name_taken_away_that_another_file_still_uses(self):
        with tempfile.TemporaryDirectory() as folder:
            module = Path(folder)
            (module / "engine").mkdir()
            (module / "engine/x.py").write_text("def fit():\n    pass\n\n\ndef old():\n    pass\n", encoding="utf-8")
            (module / "app.py").write_text("from engine.x import fit, never\nimport a_package_nobody_has\n", encoding="utf-8")
            change = {"files": [{"path": "engine/x.py", "content": "def refit():\n    pass\n"}]}
            said = [end["text"] for end in static_pass.slips(change, module, sys.executable)]
        self.assertEqual(len(said), 1, said)  # what the module had wrong before is not this answer's
        self.assertIn('app.py:1 uses "fit" from engine/x.py', said[0])


class SentBack(test_build.BuildTests):
    """Through a whole build: only the files concerned are asked for again, and the module is handed over whatever comes back."""

    EXTRA = "tabs/extra_tab.py"

    def built(self, *answers, path=EXTRA):
        """A build whose Builder returns the recorded module with an extra file, one content per answer."""
        contents = iter(answers)

        def answer(_context):
            response = super(Scripted, provider).generate(provider.requests[-1])
            data = json.loads(json.dumps(response.structured_output))
            extra = {"path": path, "content": next(contents)}
            data["artifact"]["files"] = [*data["artifact"]["files"], extra] if len(provider.builder_calls) == 1 else [extra]
            return ModelResponse(text=json.dumps(data), structured_output=data, usage={})

        provider = Scripted(on_build=answer)
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        run = self.wait_settled(client, run_id)
        asked = list({id(r): r for r in provider.requests if r.metadata.get("key") == "file_set:build"}.values())  # the replay beneath notes them too
        return client, run_id, run, asked

    def test_only_the_file_is_asked_for_again_and_the_others_are_kept(self):
        client, run_id, run, asked = self.built("from engine.sindy_model import fit_lines\n", "from engine.sindy_model import fit_line\n")
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(len(asked), 2)
        self.assertIn(f'- {self.EXTRA}:1 uses "fit_lines" from {ENGINE}, which does not define it (it has fit_line)', asked[1].messages[-1]["content"])
        self.assertIn("ONLY", asked[1].messages[-1]["content"])
        self.assertTrue(next(e["data"] for e in run["events"] if e["type"] == "build.checks")["passed"])
        paths = {f["path"] for f in client.get(f"/api/v1/runs/{run_id}/files").get_json()["items"]}
        self.assertLessEqual({self.EXTRA, ENGINE}, paths)

    def test_an_answer_that_is_wrong_again_is_not_a_dead_end(self):
        """No test imports the tab, so all pass: it is finished in a step of its own or named, and the module is handed over."""
        wrong = "def show():\n    from engine.sindy_model import fit_lines\n    return fit_lines\n"
        _, _, run, asked = self.built(wrong, wrong)
        self.assertEqual((run["status"], len(asked)), ("ready_for_review", 2))
        self.assertIn(f'{self.EXTRA}:2 uses "fit_lines"', next(e["data"] for e in run["events"] if e["type"] == "change.unfinished")["found"][0])
        self.assertIn('uses "fit_lines"', run["messages"][-1]["content"])

    def test_a_control_nothing_reads_is_asked_about_with_the_first_answer(self):
        tab = 'from bokeh.models import Slider\n\n\ndef show(storage):\n    seed = Slider(title="Seed", start=0, end=9, value=1)\n    return column(seed), %s\n'
        _, _, run, asked = self.built(tab % "None", tab % "lambda: seed.value")
        self.assertIn('puts the Slider "Seed" on the page', asked[1].messages[-1]["content"])
        self.assertNotIn("change.unfinished", self.types(run))

    def test_a_page_in_another_language_is_sent_back_once_and_then_named(self):
        page = "templates/fragment/method.html"
        _, _, run, asked = self.built(f"<p>{SPANISH}</p>", f"<p>{ENGLISH}</p>", path=page)
        self.assertIn(f"- {page}: write the text in English", asked[1].messages[-1]["content"])
        self.assertNotIn("not written in English", run["messages"][-1]["content"])
        _, _, run, asked = self.built(f"<p>{SPANISH}</p>", f"<p>{SPANISH}</p>", path=page)
        self.assertEqual((run["status"], len(asked)), ("ready_for_review", 2))
        self.assertIn(f"Not right yet:\n- The page {page} is not written in English.", run["messages"][-1]["content"])

    def test_a_module_that_is_right_costs_no_second_answer(self):
        _, _, _, asked = self.built("from engine.sindy_model import fit_line\n", path="engine/extra.py")  # a new tab is one the plan has
        self.assertEqual(len(asked), 1)


for name in [n for n in dir(test_build.BuildTests) if n.startswith("test_")]:  # its own tests run in test_build
    setattr(SentBack, name, None)


SPANISH = ("El alumno elige una onda cuadrada o triangular y ve como la suma de los armonicos se acerca a la forma ideal cuando el numero de terminos crece. "
           "Cerca de cada salto queda un pico que no desaparece, y la pregunta es por que. El espectro muestra la amplitud de cada termino, y el error medio baja "
           "mientras que el pico junto al salto se mantiene. Compare las tres ondas y explique cual converge mas rapido y por que motivo.")
ENGLISH = ("The learner picks a square or a triangle wave and sees how the sum of the harmonics comes close to the ideal shape when the number of terms grows. "
           "Near each jump there is a peak that does not go away, and the question is why. The spectrum shows how large each term is, and the mean error falls "
           "while the peak beside the jump stays. Compare the three waves and explain which of them converges faster and why this is so.")


class Language(unittest.TestCase):
    def test_a_plan_in_another_language(self):
        self.assertIn("not in English", artifacts.plan_language({"tabs": [{"id": "a", "intro": SPANISH}]})[0])
        self.assertEqual(artifacts.plan_language({"tabs": [{"id": "a", "intro": ENGLISH}]}), [])

    def test_a_language_written_without_spaces(self):
        japanese = "\u5b66\u7fd2\u8005\u306f\u6ce2\u3092\u9078\u3073\u307e\u3059\u3002" * 10
        self.assertEqual(len(artifacts.plan_language({"intro": japanese})), 1)
        self.assertEqual(artifacts.foreign_pages({"a.html": f"<p>{japanese}</p>"}), ["a.html"])

    def test_english_with_few_common_words_is_english(self):
        steps = "Choose the dataset. Set learning rate. Press Train. Watch loss fall. Compare both curves. Increase hidden units. Notice overfitting. Lower learning rate. " * 3
        works = "Hopfield J, Neural networks and physical systems, PNAS 1982. van der Waals J, Equations of gases, 1873. Poincar\u00e9 H, Three bodies, 1890. LeCun Y, Bengio Y, Hinton G, Deep learning, Nature 2015. " * 3
        self.assertEqual(artifacts.foreign_pages({"a.html": steps, "b.html": works}), [])
        german = "Die Lernenden w\u00e4hlen eine Welle und sehen, wie sich die Summe der idealen Form n\u00e4hert, wenn die Zahl der Terme w\u00e4chst. " * 4
        self.assertEqual(artifacts.foreign_pages({"a.html": german}), ["a.html"])

    def test_what_the_person_said_names_and_short_texts_do_no_harm(self):
        self.assertEqual(artifacts.plan_language({"statement": ENGLISH, "quote": SPANISH + SPANISH, "title": "Serie de Fourier"}), [])
        self.assertEqual(artifacts.plan_language({"title": "Series de Fourier para estudiantes de primer curso"}), [])

    def test_pages_without_their_formulas_and_code(self):
        page = "{% raw %}<div class='sv-page'><p>%s</p><pre>" + "for i in x: y += w[i] " * 40 + "</pre>$$" + r"\frac{a}{b} x_i y_j " * 40 + "$$</div>"
        self.assertEqual(artifacts.foreign_pages({"templates/fragment/a.html": page.replace("%s", SPANISH),
                                                  "templates/fragment/b.html": page.replace("%s", ENGLISH), "templates/fragment/c.html": "<p>Hola</p>"}), ["templates/fragment/a.html"])


class LanguageOfAPlan(test_workflow.Helpers):
    def plan(self, repeat_bad):
        def spanish(data):
            if data.get("artifact"):
                data["artifact"]["sections"][0]["purpose"] = " ".join([SPANISH] * 6)
        return self.run_to_end(Tweaked(("designer", spanish), repeat_bad))[2]

    def test_it_is_sent_back_once(self):
        run = self.plan(False)
        self.assertEqual(run["status"], "ready_for_review")
        errors, = [e["data"]["errors"] for e in run["events"] if e["type"] == "artifact.rejected"]
        self.assertIn("not in English", errors[0])
        self.assertNotIn("artifact.accepted_with_notes", [e["type"] for e in run["events"]])

    def test_a_second_answer_that_is_worse_does_not_cost_the_plan(self):
        served = []

        def worse(data):
            if data.get("artifact"):
                served.append(1)
                if len(served) == 1:
                    data["artifact"]["sections"][0]["purpose"] = " ".join([SPANISH] * 6)
                else:
                    data["artifact"] = {"sections": "none"}
        run = self.run_to_end(Tweaked(("designer", worse), True))[2]
        self.assertEqual((run["status"], len(served)), ("ready_for_review", 2))
        self.assertIn("The ui spec is not written in English.", run["messages"][-1]["content"])

    def test_a_second_time_it_is_taken_and_named(self):
        run = self.plan(True)
        self.assertEqual(run["status"], "ready_for_review")
        self.assertEqual(len([e for e in run["events"] if e["type"] == "artifact.rejected"]), 1)
        self.assertIn("The ui spec is not written in English.", run["messages"][-1]["content"])


if __name__ == "__main__":
    unittest.main()
