"""The Builder repairs with tools on a private copy of the module, and only finished work reaches the module."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from module_platform.environment import module_env
from module_platform.providers.anthropic_provider import AnthropicProvider
from module_platform.providers.base import ModelRequest, ModelResponse
from module_platform.workbench import TOOLS, Workbench
from test_build import ENGINE, Scripted
from test_self_healing import ORIGINAL, broken_build
from test_stopped_runs import StoppedHelpers


class WorkbenchTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.module = self.root / "module"
        (self.module / ".git").mkdir(parents=True)
        (self.module / "engine.py").write_text("X = 1\nY = 1\n")
        (self.module / "old.py").write_text("Z = 0\n")
        self.checked = []

        def run_checks(folder, only):
            self.checked.append((folder, only))
            return {"passed": "X = 2" in (folder / "engine.py").read_text(), "output": "AssertionError: 1 != 2"}

        self.bench = Workbench(self.module, self.root / "copy", run_checks, sys.executable, module_env(PYTHONPATH="."))

    def test_work_stays_on_the_copy_and_comes_back_as_a_file_set(self):
        call = self.bench.call
        self.assertIn("1\tX = 1", call("read_file", {"path": "engine.py"}))
        self.assertIn("engine.py:1: X = 1", call("search", {"text": "x = 1"}))
        self.assertIn("FAILED", call("run_tests", {}))
        self.assertEqual(call("edit_file", {"path": "engine.py", "old": "X = 1", "new": "X = 2"}), "Changed.")
        self.assertIn("ALL PASSED", call("run_tests", {}))
        self.assertIn("Run all tests", call("run_tests", {"only": ["tests/test_a.py::T::test_b"]}))
        self.assertEqual(self.checked[-1][1], ["test_a.T.test_b"])
        self.assertEqual(call("run_python", {"code": "import engine; print(engine.X + engine.Y)"}), "3")
        call("write_file", {"path": "engine/new.py", "content": "N = 1\n"})
        call("delete_file", {"path": "old.py"})
        self.assertEqual(self.bench.file_set("n"), {"files": [{"path": "engine.py", "content": "X = 2\nY = 1\n"}, {"path": "engine/new.py", "content": "N = 1\n"}],
                                                    "delete": ["old.py"], "notes": "n"})
        self.assertEqual((self.module / "engine.py").read_text(), "X = 1\nY = 1\n")
        self.assertTrue((self.module / "old.py").is_file())
        self.assertFalse((self.bench.dir / ".git").exists())
        self.bench.close()
        self.assertFalse(self.bench.dir.exists())

    def test_a_full_path_into_the_module_is_understood(self):
        """Test output shows full paths, and the Builder used them: every such call was refused and cost a turn (live, 2026-12-28)."""
        for root in (self.module, self.bench.dir, self.bench.dir.resolve()):
            self.assertIn("X = 1", self.bench.call("read_file", {"path": str(root / "engine.py")}))
        self.bench.call("write_file", {"path": str(self.module / "engine" / "new.py"), "content": "N = 1\n"})
        self.assertEqual([f["path"] for f in self.bench.file_set("n")["files"]], ["engine/new.py"])
        self.assertFalse((self.module / "engine" / "new.py").exists())

    def test_a_mistake_is_answered_in_words_and_nothing_leaves_the_copy(self):
        call = self.bench.call
        self.assertIn("occurs 2 times", call("edit_file", {"path": "engine.py", "old": "= 1", "new": "= 3"}))
        self.assertIn("'content' is missing", call("write_file", {"path": "a.py"}))
        self.assertIn("There is no tool", call("rm", {}))
        for path in ("../engine.py", "/etc/hosts", ".git/config"):
            self.assertIn("NOT DONE", call("read_file", {"path": path}), path)
            self.assertIn("NOT DONE", call("write_file", {"path": path, "content": "x"}), path)
        self.assertIn("files can be written", call("write_file", {"path": "run.exe", "content": "x"}))
        if os.name != "nt":
            (self.root / "secret.py").write_text("S = 1\n")
            (self.bench.dir / "link.py").symlink_to(self.root / "secret.py")
            self.assertIn("inside the module", call("read_file", {"path": "link.py"}))
        self.assertEqual(self.bench.file_set("n")["files"], [])

    def test_a_modules_code_never_sees_the_platforms_keys(self):
        with mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "secret-value"}):
            bench = Workbench(self.module, self.root / "other", lambda *_: {}, sys.executable, module_env(PYTHONPATH="."))
        self.assertNotIn("secret-value", bench.call("run_python", {"code": "import os; print(sorted(os.environ.items()))"}))


class Conversation(unittest.TestCase):
    """AnthropicProvider.work against a stand-in for the SDK's client."""

    def work(self, *answers, call=None, **limits):
        sent, answers = [], list(answers)

        class Stream:
            def __init__(self, **params):
                sent.append({**params, "messages": list(params["messages"])})

            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def get_final_message(self):
                stop, blocks = answers.pop(0)
                return SimpleNamespace(stop_reason=stop, content=blocks, usage=SimpleNamespace(input_tokens=1000, output_tokens=100))

        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "x"}):
            provider = AnthropicProvider(Path(folder) / "usage.json")
            provider._get_client = lambda: SimpleNamespace(messages=SimpleNamespace(stream=Stream))
            request = ModelRequest("r", "builder", "You repair.", ({"role": "user", "content": "fix it"},), tools=TOOLS, metadata={"tier": "fast", "purpose": "repair"})
            return provider.work(request, call or (lambda name, given: None if name == "finish" else f"did {name}"), **limits), sent

    @staticmethod
    def use(name, id_="1", **given):
        return SimpleNamespace(type="tool_use", name=name, input=given, id=id_)

    def test_tool_calls_are_answered_until_the_work_is_finished(self):
        response, sent = self.work(("tool_use", [self.use("run_tests"), self.use("read_file", "2", path="a.py")]), ("tool_use", [self.use("finish", notes="n")]))
        self.assertEqual([a["content"] for a in sent[1]["messages"][-1]["content"]], ["did run_tests", "did read_file"])
        self.assertEqual((response.provider_metadata["ended"], response.usage["turns"], response.usage["input_tokens"]), ("finished", 2, 2000))
        self.assertGreater(response.usage["cost_usd"], 0)

    def test_a_call_cut_off_at_the_output_limit_is_not_carried_out(self):
        done = []
        _, sent = self.work(("max_tokens", [self.use("write_file", path="a.py", content="half")]), ("tool_use", [self.use("finish")]),
                            call=lambda name, given: done.append(name))
        self.assertEqual(done, ["finish"])
        self.assertIn("NOT DONE", sent[1]["messages"][-1]["content"][0]["content"])

    def test_it_stops_at_its_limits(self):
        step = ("tool_use", [self.use("run_tests")])
        self.assertEqual(self.work(step, step, step, turns=3)[0].provider_metadata["ended"], "limit")
        self.assertEqual(len(self.work(step, step, usd=0.0)[1]), 1)


class RepairsWithTools(StoppedHelpers):
    def test_a_build_is_repaired_on_the_copy_and_written_once(self):
        class Works(Scripted):
            def work(inner, request, call):
                inner.asked = request.messages[0]["content"]
                inner.first = call("run_tests", {})
                call("write_file", {"path": ENGINE, "content": ORIGINAL})
                inner.last = call("run_tests", {})
                assert call("finish", {"notes": "The slope was never computed; it is now."}) is None
                return ModelResponse(text="", usage={"cost_usd": 0.01}, provider_metadata={"ended": "finished"})

        provider = Works(on_build=broken_build)
        client, run_id, run = self.built(provider)
        self.assertIn("FAILED", provider.first)
        self.assertIn("ALL PASSED", provider.last)
        self.assertNotIn("repair", provider.builder_calls)  # no whole-file answer was needed
        self.assertTrue([e["data"] for e in run["events"] if e["type"] == "build.completed"][-1]["checks_passed"])
        self.assertEqual(self.text(client, run_id), ORIGINAL)
        self.assertIn("The slope was never computed", json.dumps(run["messages"]))

    def test_a_name_that_is_not_there_is_said_once_when_the_work_is_handed_over(self):
        """The tests passed on the copy because none of them opens the tab; said twice, the repair could go round in circles."""
        class Works(Scripted):
            def work(inner, request, call):
                call("write_file", {"path": ENGINE, "content": ORIGINAL})
                call("write_file", {"path": "tabs/extra_tab.py", "content": "def show():\n    from engine.sindy_model import fit_lines\n"})
                inner.said = [call("finish", {"notes": "The slope is computed."}), call("finish", {"notes": "The slope is computed."})]
                return ModelResponse(text="", usage={}, provider_metadata={"ended": "finished"})

        provider = Works(on_build=broken_build)
        _, _, run = self.built(provider)
        self.assertIn('tabs/extra_tab.py:2 uses "fit_lines"', provider.said[0])
        self.assertIsNone(provider.said[1])
        self.assertEqual(run["status"], "ready_for_review")


if __name__ == "__main__":
    unittest.main()
