"""Windows can refuse to load a package's program file (Smart App Control). First seen on 2026-12-27, on the first Windows
computer of a friend: every run stopped with the message below, whatever they asked for, and starting again did not help."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from module_platform import environment, native, recovery, visual
from module_platform.api import startup_notes
from test_recovery import run_with

SOURCE = str(Path(native.__file__).resolve().parents[1])
LOADS = "jiter" not in str(native.look(parts={"jiter": ("jiter",)}))  # GitHub also runs this where Windows really blocks it
SAYS = "DLL load failed while importing {}: An Application Control policy has blocked this file."
# Python runs `sitecustomize` before anything else: the named program files cannot be loaded in that process.
BLOCK = """
import sys
class Refuse:
    def find_spec(self, name, path=None, target=None):
        if name in %r:
            raise ImportError("DLL load failed while importing " + name.rsplit(".", 1)[-1] + ": An Application Control policy has blocked this file.")
sys.meta_path.insert(0, Refuse())
"""
EVENTS = [{"type": "message_start", "message": {"id": "m", "type": "message", "role": "assistant", "model": "claude-haiku-5-5", "content": [],
                                                "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 5, "output_tokens": 1}}},
          {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
          {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": '{"answer": '}},
          {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": '"é"}'}},
          {"type": "content_block_stop", "index": 0},
          {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 9}},
          {"type": "message_stop"}]


class Service(BaseHTTPRequestHandler):
    """The model service, on this computer: one streamed answer for each call."""

    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for event in EVENTS:
            self.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())

    def log_message(self, *_):
        pass


class BlockedFiles(unittest.TestCase):
    def python(self, code: str, *blocked: str, **env) -> subprocess.CompletedProcess:
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, "sitecustomize.py").write_text(BLOCK % (blocked,), encoding="utf-8")
            return subprocess.run([sys.executable, "-c", code], capture_output=True, encoding="utf-8", timeout=120,
                                  env={**os.environ, "PYTHONUTF8": "1", "PYTHONPATH": os.pathsep.join([folder, SOURCE]), **env})

    def test_claude_answers_when_windows_blocks_jiter(self):
        # HTTPServer looks the computer's name up before it listens, which takes half a minute on GitHub's Macs.
        with mock.patch("socket.getfqdn", return_value="localhost"):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        call = ("from module_platform.providers import AnthropicProvider, ModelRequest\n"
                "answer = AnthropicProvider(api_key='test', budget=9).generate(ModelRequest('r', 'builder', 's', ({'role': 'user', 'content': 'hi'},),"
                " metadata={'json': True, 'tier': 'fast', 'key': 'k'}))\n"
                "import jiter; print(answer.structured_output['answer'], hasattr(jiter, '__file__'))")
        where = {"ANTHROPIC_BASE_URL": f"http://127.0.0.1:{server.server_port}", "NO_PROXY": "127.0.0.1"}
        for blocked, own in ((("jiter",), "False"), (("jiter.jiter",), "False"), ((), str(LOADS))):  # the package itself, the file in it, nothing
            done = self.python(call, *blocked, **where)
            self.assertEqual(done.stdout.split(), ["é", own], (blocked, done.stderr[-1500:]))

    def test_the_openai_connector_starts_without_it_too(self):
        done = self.python("from module_platform.providers import OpenAIProvider; print(type(OpenAIProvider()._get_client()).__name__)", "jiter", OPENAI_API_KEY="test")
        self.assertEqual(done.stdout.strip(), "OpenAI", done.stderr[-1500:])

    def test_what_has_no_way_round_is_named_before_a_run(self):
        done = self.python("from module_platform import native; import json; print(json.dumps(native.look()))", "scipy.linalg._fblas", "greenlet._greenlet")
        found = json.loads(done.stdout)
        self.assertEqual(sorted(p for p in found if p in ("numpy", "scipy", "playwright", "anthropic")), ["playwright", "scipy"], found)
        self.assertEqual(found["scipy"], SAYS.format("_fblas"))

    def test_agents_are_not_offered_a_blocked_package_and_the_start_says_so(self):
        blocked = {"pandas": SAYS.format("lib"), "playwright": SAYS.format("_greenlet")}
        with mock.patch("module_platform.environment.refused", return_value=blocked), mock.patch("module_platform.api.refused", return_value=blocked), \
                mock.patch("module_platform.visual.refused", return_value=blocked):
            packages = environment.available_packages()
            self.assertNotIn("pandas", packages)
            self.assertIn("numpy", packages)
            self.assertFalse(visual.available())
            text = "\n".join(startup_notes("claude", "claude", True, packages))
        self.assertIn("refuses to load pandas, playwright", text)
        self.assertNotIn("not installed", text)

    def test_a_stopped_run_says_that_the_key_and_the_request_are_fine(self):
        info = recovery.explain(run_with(("agent.failed", {"agent_id": "project_manager", "error": "Claude request failed: " + SAYS.format("jiter")})), can_retry=True)
        self.assertEqual(info["kind"], "blocked")
        self.assertIn("Your request and your key are fine", info["reason"])
        self.assertIn("git pull", info["actions"][0]["hint"])
        self.assertEqual(info["actions"][-1]["label"], "Keep going")


if __name__ == "__main__":
    unittest.main()
