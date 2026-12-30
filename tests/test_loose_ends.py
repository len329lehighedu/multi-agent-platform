"""A change is finished only when its parts are connected (live, 2026-12-27: E-SINDy failed for every uploaded file)."""
import json
import tempfile
import unittest
from pathlib import Path

from module_platform import design_kit, loose_ends
from module_platform.providers.base import ModelResponse
import test_build  # as a module: its own tests must not run again here
from test_build import ENGINE, Scripted, reply

TRAIN = '''def refresh(engine, storage, data):
    run = engine.fit(data)
    run["t_all"] = data["t"]
    storage["runs"][run["run_id"]] = run
'''
ENSEMBLE = '''def fit(engine, storage, chosen, seed_box):
    base = storage["runs"][chosen]
    if base.get("observed_full") is None:
        raise ValueError("no stored trajectory")
    config = dict(threshold=0.1, ensemble_seed=int(seed_box.value))
    return engine.fit(dict(t=base["t_all"], observed=base["observed_full"]), config)
'''
ENGINE_CODE = '''def fit(data, config):
    return dict(run_id="r1", coef=config["threshold"], t=data["t"], observed=data["observed"])


storage = {"runs": {}}
'''


class LooseEnds(unittest.TestCase):
    def module(self, **files):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, text in files.items():
            path = folder / (name.replace("__", "/") + ".py")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        return folder

    def names(self, module):
        return {(e["kind"], e["name"]) for e in loose_ends.find(module)}

    def test_the_live_case_is_found(self):
        module = self.module(tabs__train=TRAIN, tabs__ensemble=ENSEMBLE, engine__model=ENGINE_CODE)
        self.assertEqual(self.names(module), {("unstored", "observed_full"), ("unused", "ensemble_seed")})
        self.assertIn("tabs/ensemble.py:3", loose_ends.line(loose_ends.find(module)[0]))

    def test_connecting_both_sides_settles_it(self):
        module = self.module(tabs__train=TRAIN.replace('run["t_all"]', 'run["observed_full"] = data["observed"]\n    run["t_all"]'),
                             tabs__ensemble=ENSEMBLE, engine__model=ENGINE_CODE.replace('["threshold"]', '["threshold"] + config.get("ensemble_seed", 0)'))
        self.assertEqual(self.names(module), set())

    def test_a_dictionary_that_makes_what_it_does_not_have(self):
        """Live, 2026-12-29: COLORS["trials"] was sent back as a name nobody stores, and the theme gives every name a colour."""
        tab = 'from module_theme import COLORS\nfrom engine.count import seen\nLINE = COLORS["trials"]\nN = seen["draws"]\nM = other["missing"]\n'
        module = self.module(tabs__a_tab=tab, engine__count="from collections import defaultdict\nseen = defaultdict(int)\n")
        self.assertEqual(self.names(module), {("unstored", "missing")})  # before the kit is there
        (module / "module_theme.py").write_text(design_kit.MODULE_THEME, encoding="utf-8")
        self.assertEqual(self.names(module), {("unstored", "missing")})

    def test_a_test_that_stores_the_key_by_hand_does_not_count(self):
        module = self.module(tabs__train=TRAIN, tabs__ensemble=ENSEMBLE, engine__model=ENGINE_CODE, tests__test_x='run = {"observed_full": 1}\n')
        self.assertIn(("unstored", "observed_full"), self.names(module))

    def test_what_may_be_stored_some_other_way_is_left_alone(self):
        module = self.module(app="\n".join([
            'import os, json', 'port = os.environ.get("PORT")', 'quiet = cfg.get("verbose", False)',
            'for k in range(3): row["data%d" % k] = 0', 'print(row["data2"])',
            'for k in names: row[f"pred_{k}"] = 0', 'print(row["pred_x"])',
            'print(table["velocity"])', 'def make(alpha): return locals()', 'print(made["alpha"])']))
        (module / "data.csv").write_text("time,velocity\n0,1\n")
        self.assertEqual(self.names(module), set())

    def test_a_shared_entry_nobody_stores_is_found_whatever_else_has_its_name(self):
        """The ordinary case of 2026-12: `frame` is also a class field somewhere, and a read with a default was trusted."""
        reads = 'def show(engine, storage):\n    if "frame" in storage:\n        return storage["frame"]\n    return storage.get("uploaded_frame", None)\n'
        module = self.module(tabs__show=reads, tabs__data='def keep(storage, d):\n    storage["uploaded_data"] = d\n',
                             engine__model="class Run:\n    frame: int = 0\n\n\ndef fit(uploaded_frame):\n    return uploaded_frame\n")
        self.assertEqual(self.names(module), {("unstored", "frame"), ("unstored", "uploaded_frame")})
        said = [loose_ends.line(end) for end in loose_ends.find(module)]
        self.assertIn('tabs/show.py:4 looks for storage.get("uploaded_frame"), but no file of the module ever stores "uploaded_frame" there', said[1])
        self.assertIn("(stored there: uploaded_data)", said[1])

    def test_every_way_an_entry_can_be_stored(self):
        reads = "def show(storage):\n    return [" + ", ".join(f'storage["{key}"]' for key in ("a", "b", "c", "d", "e", "f", "g", "h", "i", "run_1", "k")) + "]\n"
        module = self.module(tabs__show=reads, tabs__store="\n".join([
            "from engine.names import KEY", "def keep(storage, state):", '    storage["a"] = 1', '    storage.setdefault("b", {})', '    storage.update({"c": 1}, d=2)',
            '    storage.__setitem__("e", 1)', "    storage[KEY] = 1", "    helper(storage, 3)", '    storage[f"run_{state}"] = 1', "    mine = storage", '    mine["h"] = 1',
            "def helper(kept, n):", '    kept["g"] = n']), engine__names='KEY = "f"\n',
            app='from module_tabs import build_tabs\nbuild_tabs(None, {"i": 1})\nstorage: dict = {"k": []}\n')
        self.assertEqual(self.names(module), set())

    def test_a_setting_that_is_stored_and_never_read_is_found(self):
        """Changing a control in one tab did not change the other tabs that depend on it."""
        train = ("def train_tab_layout(engine, storage):\n    depth = Slider(title='Depth', start=1, end=9, value=3)\n"
                 "    def keep():\n        storage['depth'] = int(depth.value)\n    def moved(_attr, _old, value):\n        storage['seed'] = int(value)\n"
                 "    depth.on_change('value', lambda attr, old, new: storage.update(size=new))\n")
        module = self.module(tabs__train_tab=train, tabs__look_tab="def look_tab_layout(engine, storage):\n    return engine.fit(depth=3)\n", engine__model="def fit(depth, seed=0):\n    return depth\n")
        self.assertEqual(self.names(module), {("unread", "depth"), ("unread", "seed"), ("unread", "size")})
        self.assertIn('tabs/train_tab.py:4 stores a control\'s value as storage["depth"], but no file of the module reads that entry', loose_ends.line(loose_ends.find(module)[0]))
        for look in ("storage['depth'] + storage.get('seed', 0) + storage['size']", "[storage[name] for name in ('depth', 'seed', 'size')]", "engine.fit(**storage)", "dict(storage.items())",
                     "[mine[f'{name}'] for mine in [storage]]", "('depth' in storage, storage.pop('seed'), storage['size'])",
                     "[show(name) for name in sorted(storage)]", "print(storage)", "storage[engine.names()[0]]", "storage.get(engine.name)"):
            module = self.module(tabs__train_tab=train, tabs__look_tab=f"def look_tab_layout(engine, storage):\n    return {look}\n")
            self.assertEqual(self.names(module), set(), look)
        module = self.module(tabs__train_tab=train, tabs__look_tab="def look_tab_layout(engine, storage):\n    for name in storage:\n        show(name)\n    new = engine.rows()\n    storage['rows_seen'] = new\n")
        self.assertEqual(self.names(module), set())

    def test_a_shared_dictionary_that_goes_ways_that_cannot_be_followed(self):
        """Correct code in other styles: each stores `run` in the shared dictionary, under another name."""
        keep = "def keep(kept, r=1):\n    kept['run'] = r\n"
        for tab in ("from functools import partial\n" + keep + "def go(storage, b):\n    b.on_click(partial(keep, storage))\n",
                    keep + "def go(storage):\n    Thread(target=keep, args=(storage,)).start()\n",
                    "def go(storage):\n    context = {'shared': storage}\n    context['shared']['run'] = 1\n",
                    "@dataclass\nclass State:\n    kept: dict\n    def save(self):\n        self.kept['run'] = 1\ndef go(storage):\n    State(storage).save()\n",
                    "def go(storage):\n    s: dict = storage\n    s['run'] = 1\n", "def go(storage=None):\n    s = storage or {}\n    s['run'] = 1\n",
                    "def go(engine, storage):\n    e, s = engine, storage\n    s['run'] = 1\n", "async def fill(kept):\n    kept['run'] = 1\nasync def go(storage):\n    await fill(storage)\n",
                    "def b_tab_layout(engine, state):\n    state['run'] = 1\n", "from module_tabs import build_tabs\nstart = {'run': 1}\nbuild_tabs(None, start)\n"):
            module = self.module(tabs__a_tab="def show(storage):\n    return storage['run']\n", tabs__b_tab=tab)
            self.assertEqual(self.names(module), set(), tab)

    def test_a_class_named_in_a_type_is_no_entry(self):
        self.assertEqual(self.names(self.module(engine__a='class Run:\n    pass\n\n\ndef runs() -> list["Run"]:\n    return []\n')), set())

    def test_an_argument_the_tests_write_out_is_not_shared_data(self):
        module = self.module(engine__shift='def rule(change):\n    return change["pct"] if change["kind"] == "species" else 0\n', tabs__a='rule({"kind": "volume"})\n',
                             tests__test_a='rule({"kind": "species", "pct": 5})\n')
        self.assertEqual(self.names(module), set())

    CONTROLS = """from bokeh.models import Button, Select, Slider
def tab(engine, storage):
    seed = Slider(title="Seed", start=0, end=9, value=1, step=1)
    seed.visible = True
    go = Button(label="Go")
    noise = Slider(title="Noise", start=0, end=1, value=0, step=0.1)
    steps, only = Slider(title="Steps", start=1, end=5, value=1, step=1), 3
    size = Slider(title="Size", start=1, end=5, value=1, step=1)
    kind = Select(title="Data", options=["Built in"], value="Built in")
    more = Button(label="More")
    read = lambda control: control.value
    def refresh():
        return engine.fit(noise.value, read(size))
    for control in (more, noise):
        control.on_event("button_click", refresh)
    return tab_layout(control_panel("Data", seed, noise, steps, size, [kind, more]), column(go), below=[only])
"""

    def test_a_control_that_is_only_placed_on_the_page_is_found(self):
        module = self.module(tabs__a_tab=self.CONTROLS)
        self.assertEqual(self.names(module), {("idle", "Seed"), ("idle", "Go")})  # not the one used through a loop, a helper, or with nothing to choose
        self.assertIn('tabs/a_tab.py:3 puts the Slider "Seed" on the page, but nothing in that file reads its value', loose_ends.line(loose_ends.find(module)[0]))

    def test_also_without_a_plain_variable(self):
        module = self.module(tabs__a_tab="class Tab:\n    def build(self):\n        self.seed = Slider(title='Seed', start=0, end=9, value=1)\n        kind: Select = Select(title='Kind', options=['a', 'b'])\n"
                                         "        return column(self.seed, kind, Button(label='Go'))\n")
        self.assertEqual(self.names(module), {("idle", "Seed"), ("idle", "Kind"), ("idle", "Go")})

    def test_controls_reached_in_another_way_are_quiet(self):
        seed = "def tab():\n    seed = Slider(title='Seed', name='seed', start=0, end=9, value=1)\n    panel = column(seed)\n    "
        for code in (seed + "panel.children[0].on_change('value', refresh)\n", seed + "return panel, lambda: panel.select_one({'name': 'seed'}).value\n",
                     "def tab():\n    out = TextInput(title='Result')\n    def show():\n        out.value = 'three'\n    return column(out), show\n",
                     "def tab():\n    return column(Button(label='Open', js_event_callbacks={'button_click': [CustomJS(code='')]}))\n"):
            self.assertEqual(self.names(self.module(tabs__a_tab=code)), set(), code)
        self.assertEqual(self.names(self.module(tabs__controls="seed = Slider(title='Seed', start=0, end=9, value=1)\npanel = column(seed)\n",
                                                tabs__a_tab="from tabs.controls import seed\nprint(seed.value)\n")), set())
        self.assertEqual(self.names(self.module(tabs__a_tab=seed + "panel.children[0] = plot\n    return panel\n")), {("idle", "Seed")})  # putting something in is no look-up

    def test_the_same_controls_connected_are_quiet(self):
        module = self.module(tabs__a_tab=self.CONTROLS.replace("fit(noise.value", "fit(seed.value, noise.value").replace("    for control", "    go.on_click(refresh)\n    for control"))
        self.assertEqual(self.names(module), set())

    def test_the_developers_own_are_not_reported_again(self):
        module = self.module(tabs__train=TRAIN, tabs__ensemble=ENSEMBLE, engine__model=ENGINE_CODE)
        before = loose_ends.find(module)
        (module / "tabs/ensemble.py").write_text("\n\n" + ENSEMBLE + '    print(base["clean_full"])\n', encoding="utf-8")
        self.assertEqual([e["name"] for e in loose_ends.added(before, module)], ["clean_full"])


NEW = "tabs/extra_tab.py"
HALF = 'def show(storage):\n    return storage["whole_series"]\n'
STORED = 'def keep(storage, data):\n    storage["whole_series"] = data\n'
TEST = 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_the_extra_tab(self):\n        """AC1"""\n        self.assertTrue(True)\n'


class Finishing(test_build.BuildTests):
    """The same through a whole change request."""

    def change(self, provider, content="show the whole series"):
        client, run_id = self.planned(provider)
        client.post(f"/api/v1/runs/{run_id}/approve")
        self.wait_settled(client, run_id)
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": content})
        return client, run_id, self.wait_settled(client, run_id)

    def scripted(self, revision, finish):
        provider = Scripted(on_revision=revision)
        provider.handlers["finish"] = finish
        return provider

    def data(self, run, kind):
        return next(e["data"] for e in reversed(run["events"]) if e["type"] == kind)

    def test_a_missing_connection_is_finished_before_it_is_reported(self):
        provider = self.scripted(lambda _t: reply({NEW: HALF}), lambda _t: reply({"tabs/keep_tab.py": STORED, "tests/test_extra.py": TEST}))
        _, _, run = self.change(provider)
        asked = next(r for r in provider.requests if r.metadata.get("key") == "file_set:finish").messages[0]["content"]
        self.assertIn(f'{NEW}:2 reads storage["whole_series"]', asked)
        self.assertIn("show the whole series", asked)
        self.assertEqual(self.data(run, "change.finished")["left"], [])
        done = self.data(run, "revision.completed")
        self.assertEqual(done["files"], [NEW, "tabs/keep_tab.py", "tests/test_extra.py"])
        self.assertNotIn("Not right yet", run["messages"][-1]["content"])

    def test_what_the_builder_says_is_missing_is_finished_too(self):
        def half(_text):
            answer = reply({NEW: "def show():\n    return 1\n", "tests/test_extra.py": TEST})
            answer.structured_output["artifact"]["unfinished"] = [f"{ENGINE} has to return the whole series", "none"]
            return answer
        provider = self.scripted(half, lambda _t: reply({"tabs/keep_tab.py": STORED}))
        _, _, run = self.change(provider)
        self.assertEqual(self.data(run, "change.unfinished")["said"], [f"{ENGINE} has to return the whole series"])
        asked = next(r for r in provider.requests if r.metadata.get("key") == "file_set:finish").messages[0]["content"]
        self.assertIn(f"--- {ENGINE}", asked)

    def test_a_repair_that_writes_the_named_file_settles_it(self):
        """Live (2026-12-27): the repair had stored the data already, and the user was still told that it was missing."""
        def half(_text):
            answer = reply({NEW: "def show():\n    return 1\n", "tests/test_extra.py": TEST.replace("assertTrue(True)", "assertTrue(False)")})
            answer.structured_output["artifact"]["unfinished"] = ["tabs/keep_tab.py has to store the series"]
            return answer
        provider = self.scripted(half, None)
        provider.handlers["repair"] = lambda _t: reply({"tabs/keep_tab.py": STORED, "tests/test_extra.py": TEST.replace("assertTrue(True)", "assertFalse(False)")})
        _, _, run = self.change(provider)
        self.assertNotIn("change.unfinished", self.types(run))
        self.assertNotIn("has to store the series", run["messages"][-1]["content"])

    def test_when_it_cannot_be_finished_the_user_is_told_and_the_change_stands(self):
        broken = 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_no(self):\n        self.fail("no")\n'
        provider = self.scripted(lambda _t: reply({NEW: HALF}), lambda _t: reply({"tests/test_extra.py": broken}))
        provider.handlers["repair"] = lambda _t: reply({"tabs/other_tab.py": "x = 1\n"})
        client, run_id, run = self.change(provider)
        self.assertEqual(run["status"], "ready_for_review")
        last = run["messages"][-1]["content"]
        self.assertIn("Not right yet:", last)
        self.assertIn("whole_series", last)
        paths = {f["path"] for f in client.get(f"/api/v1/runs/{run_id}/files").get_json()["items"]}
        self.assertIn(NEW, paths)
        self.assertFalse({"tests/test_extra.py", "tabs/other_tab.py"} & paths)
        self.assertEqual(len(self.data(run, "revision.completed")["unfinished"]), 1)
        # Asked for again, it is still this work's to finish.
        provider.handlers.update(revision=lambda _t: reply({NEW: HALF + "\n"}), finish=lambda _t: reply({"tabs/keep_tab.py": STORED}))
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "finish it"})
        run = self.wait_settled(client, run_id)
        self.assertEqual(self.data(run, "change.finished")["left"], [])

    KEEP = "tabs/keep_tab.py"
    BUTTON = 'from bokeh.models import Button\n\n\ndef layout():\n    return Button(label="%s")\n'

    def feature(self, finish, request="let them choose a planet", wanted_gone=()):
        """A feature that rewrites a tab and drops its button; `finish` answers the step that asks for it back."""
        from unittest import mock
        client, run_id, _ = self.change(provider := self.scripted(lambda _t: reply({self.KEEP: self.BUTTON % "Swap the throws", "tests/test_extra.py": TEST}), finish))
        project = client.post("/api/v1/projects", json={"name": "Throws"}).get_json()
        builder = client.application.extensions["module_foundry"]["builder"]
        module = builder.module_dir(builder.store.get(run_id))
        run = builder.store.get(run_id)
        builder._watch_ends(run_id, module)
        (module / self.KEEP).write_text(self.BUTTON % "Choose a planet", encoding="utf-8")
        run.kind = "feature"
        builder.store.save(run)
        whole = provider.generate

        def generate(request):  # the Tester's reading of which controls the user wanted gone
            if request.metadata.get("key") == "gone_controls":
                data = {"message": "Read.", "question": None, "handoff_summary": "read", "artifact": {"wanted_gone": list(wanted_gone)}}
                return ModelResponse(text=json.dumps(data), structured_output=data, usage={})
            return whole(request)

        with mock.patch.object(builder, "_stage"), mock.patch.object(builder, "_handoff"), mock.patch.object(provider, "generate", generate):
            result, left, _ = builder._tie_ends(run_id, module, builder.w.artifacts(run), {"passed": True, "output": ""}, "feature", request)
        self.assertTrue(result["passed"] and project)
        asked = [r.messages[0]["content"] for r in provider.requests if r.metadata.get("key") == "file_set:finish"]
        return asked, left, builder._gone_controls(run_id, module)

    def test_a_button_the_user_wanted_gone_is_not_put_back(self):
        """Live, 2026-12-28: "Remove the ... button" as a feature; the button was taken out, put back by this step, and taken out again.
        The Tester reads the request: people write in any language and in their own words."""
        asked, _, told = self.feature(lambda _t: reply({}), "Quita el botón de intercambio, confunde a mis alumnos. Añade un botón de planeta.", wanted_gone=[1])
        self.assertEqual(asked, [])
        self.assertIn('Button "Swap the throws"', told)

    def test_a_button_a_feature_dropped_comes_back_or_is_named(self):
        both = (self.BUTTON % "Swap the throws") + (self.BUTTON % "Choose a planet").replace("def layout", "def planets")
        asked, left, told = self.feature(lambda _t: reply({self.KEEP: both}))
        self.assertIn('the module had the control Button "Swap the throws" (tabs/keep_tab.py) before this change, and it is gone', asked[0])
        self.assertIn("comes back beside the new ones", asked[0])
        self.assertEqual((left, told), ([], ""))
        broken = 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_no(self):\n        self.fail("no")\n'
        _, left, told = self.feature(lambda _t: reply({"tests/test_extra.py": broken}))
        self.assertEqual(left, [])  # named once, in its own list
        self.assertIn('gone now (say so if you want them back):\n- Button "Swap the throws"', told)

    def test_a_change_request_that_drops_one_only_says_so(self):
        client, run_id, _ = self.change(provider := self.scripted(lambda _t: reply({self.KEEP: self.BUTTON % "Swap the throws", "tests/test_extra.py": TEST}), None))
        provider.handlers["revision"] = lambda _t: reply({self.KEEP: self.BUTTON % "Choose a planet"})
        client.post(f"/api/v1/runs/{run_id}/chat", json={"content": "a planet button in place of the swap button"})
        run = self.wait_settled(client, run_id)
        self.assertNotIn("finish", provider.builder_calls)
        self.assertIn('- Button "Swap the throws" (tabs/keep_tab.py)', run["messages"][-1]["content"])

    def test_a_change_without_a_test_says_so(self):
        _, _, run = self.change(self.scripted(lambda _t: reply({NEW: "def show():\n    return 1\n"}), None))
        self.assertIn("No test was written for this change", run["messages"][-1]["content"])
        self.assertNotIn("change.unfinished", self.types(run))

    def test_a_change_with_a_test_does_not(self):
        _, _, run = self.change(self.scripted(lambda _t: reply({NEW: "def show():\n    return 1\n", "tests/test_extra.py": TEST}), None))
        self.assertNotIn("No test was written", run["messages"][-1]["content"])

    def test_the_builder_is_told_to_test_what_the_user_does(self):
        provider = self.scripted(lambda _t: reply({NEW: "x = 1\n"}), None)
        self.change(provider)
        asked = next(r for r in provider.requests if r.metadata.get("key") == "file_set:revision")
        self.assertIn("the way the user does", asked.messages[0]["content"])
        self.assertIn("unfinished", asked.system_prompt)


for name in [n for n in dir(test_build.BuildTests) if n.startswith("test_")]:  # its own tests run in test_build
    setattr(Finishing, name, None)


if __name__ == "__main__":
    unittest.main()
