"""What the agents do now is said while they do it: off the answer as it arrives, and off the tools the Builder uses."""

import json
import os
import re
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

from module_platform.activity import JUDGING, KEPT, PARTS, Activity, tool_line
from module_platform.brief import ARTIFACT
from module_platform.providers import AnthropicProvider, ModelRequest
from module_platform.workbench import TOOLS
from module_platform.workflow import STEPS, Stoppable


def request(key="", tools=()):
    return ModelRequest("r1", "builder", "system", ({"role": "user", "content": "hi"},), tools=tools, metadata={"tier": "fast", "json": True, **({"key": key} if key else {})})


class LinesTests(unittest.TestCase):
    def setUp(self):
        self.activity = Activity()

    def texts(self, run_id="r1"):
        return [line["text"] for line in self.activity.since(run_id, 0)[1]]

    def test_a_passing_line_goes_when_the_next_comes_and_the_same_line_is_said_once(self):
        self.activity.say("r1", "builder", "Thinking", passing=True)
        self.assertEqual(self.texts(), ["Thinking"])
        self.activity.say("r1", "builder", "Writing a.py")
        self.activity.say("r1", "builder", "Writing a.py")
        self.assertEqual(self.texts(), ["Writing a.py"])

    def test_since_gives_only_what_is_new_or_changed_and_an_update_keeps_the_line(self):
        self.activity.say("r1", "tester", "Writing the test plan")
        told, first = self.activity.since("r1", 0)
        self.assertEqual(self.activity.since("r1", told)[1], [])
        self.activity.update("r1", "Writing the test plan: cases")
        again = self.activity.since("r1", told)[1]
        self.assertEqual([(line["id"], line["text"]) for line in again], [(first[0]["id"], "Writing the test plan: cases")])

    def test_runs_are_apart_and_only_the_last_lines_are_kept(self):
        for number in range(KEPT + 5):
            self.activity.say("r1", "builder", f"Writing {number}.py")
        self.activity.say("r2", "tester", "Running all tests")
        self.assertEqual(len(self.texts()), KEPT)
        self.assertEqual(self.texts("r2"), ["Running all tests"])
        self.activity.clear("r1")
        self.assertEqual((self.texts(), self.texts("r2")), ([], ["Running all tests"]))

    def test_every_tool_of_the_builder_has_words_or_is_shown_another_way(self):
        given = {"path": "engine/model.py", "text": "alpha", "only": []}
        silent = [tool["name"] for tool in TOOLS if tool_line(tool["name"], given) is None]
        self.assertEqual(silent, ["ask_colleague"])
        self.assertEqual(tool_line("run_tests", {"only": ["a"]}), "Running 1 test")
        self.assertEqual(tool_line("edit_file", {}), "Changing a file")

    def test_a_file_is_named_when_its_path_arrives_in_pieces(self):
        progress = self.activity.follow(request("file_set:build")).metadata["progress"]
        for piece in ('{"artifact": {"files": [{"pa', 'th": "engine/mo', 'del.py", "content": "x = 1", ', '"notes": ""}, {"path": "tabs/train.py", "content"'):
            progress(piece)
        self.assertEqual(self.texts(), ["Writing engine/model.py", "Writing tabs/train.py"])

    def test_a_document_names_its_part_and_a_fault_in_a_line_costs_nothing(self):
        followed = self.activity.follow(request("ui_spec"))
        self.assertEqual(self.texts(), ["Thinking about the page spec"])
        followed.metadata["progress"]('{"artifact": {"learning_goals": ["')
        self.assertEqual(self.texts(), ["Writing the page spec: learning goals"])
        followed.metadata["progress"](None)  # not text: nothing is raised
        self.activity.say("r1", "tester", "Running all tests")
        self.assertEqual(self.texts(), ["Writing the page spec", "Running all tests"])

    def test_every_kind_of_call_in_the_platform_has_words(self):
        source = "".join(path.read_text(encoding="utf-8") for path in (Path(__file__).parents[1] / "src" / "module_platform").glob("*.py"))
        kinds = {*re.findall(r'"key": "([a-z_]+)"', source), *(step.artifact for step in STEPS if step.artifact), ARTIFACT}
        self.assertEqual(sorted(kinds - PARTS.keys() - JUDGING.keys()), [])

    def test_a_provider_that_knows_nothing_of_this_still_says_what_is_asked_of_it(self):
        class Plain:
            def generate(self, given):
                return given.metadata["key"]

        self.assertEqual(Stoppable(Plain(), lambda run_id: None, self.activity).generate(request("acceptance")), "acceptance")
        self.assertEqual(self.texts(), ["Comparing the code with what you asked"])


class LiveStreamTests(unittest.TestCase):
    """The vendor's own library, talking to a server on this computer that answers as the real one does."""

    def setUp(self):
        self.replies = replies = []

        class Server(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for event in replies.pop(0):
                    self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

            def log_message(self, *_):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Server)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        env = mock.patch.dict(os.environ, {"CLAUDE_API_KEY": "x", "ANTHROPIC_BASE_URL": f"http://127.0.0.1:{self.server.server_port}"})
        env.start()
        self.addCleanup(env.stop)
        self.activity = Activity()
        self.provider = Stoppable(AnthropicProvider(Path(folder.name) / "usage.json"), lambda run_id: None, self.activity)

    def answer(self, block, deltas, stop):
        self.replies.append([
            {"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [], "stop_reason": None,
                                                  "stop_sequence": None, "usage": {"input_tokens": 1, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": block}, *({"type": "content_block_delta", "index": 0, "delta": delta} for delta in deltas),
            {"type": "content_block_stop", "index": 0}, {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None}, "usage": {"output_tokens": 5}},
            {"type": "message_stop"}])

    def test_the_answer_is_whole_and_its_files_were_named_on_the_way(self):
        text = json.dumps({"artifact": {"files": [{"path": "engine/a.py", "content": "x"}, {"path": "tabs/b.py", "content": "y"}]}})
        self.answer({"type": "text", "text": ""}, [{"type": "text_delta", "text": text[i:i + 7]} for i in range(0, len(text), 7)], "end_turn")
        response = self.provider.generate(request("file_set:build"))
        self.assertEqual(response.structured_output, json.loads(text))
        self.assertEqual([line["text"] for line in self.activity.since("r1", 0)[1]], ["Writing engine/a.py", "Writing tabs/b.py"])

    def test_a_tool_is_named_while_it_is_written_and_when_it_is_used(self):
        given, seen = json.dumps({"path": "engine/a.py", "content": "x = 1"}), []
        self.answer({"type": "tool_use", "id": "t1", "name": "write_file", "input": {}}, [{"type": "input_json_delta", "partial_json": given[i:i + 9]} for i in range(0, len(given), 9)], "tool_use")
        self.answer({"type": "tool_use", "id": "t2", "name": "finish", "input": {}}, [{"type": "input_json_delta", "partial_json": '{"notes": "done"}'}], "tool_use")

        def call(name, arguments):
            seen.append((name, arguments, self.activity.since("r1", 0)[1][-1]["text"]))
            return None if name == "finish" else "Written."

        self.provider.work(request(tools=TOOLS), call)
        self.assertEqual(seen, [("write_file", {"path": "engine/a.py", "content": "x = 1"}, "Writing engine/a.py"), ("finish", {"notes": "done"}, "Handing the work over")])


if __name__ == "__main__":
    unittest.main()
