"""The platform on a teammate's computer: any project name, macOS, Windows or Linux.

Windows and Linux branches are simulated here by patching; `.github/workflows/tests.yml` runs the suite on the real systems."""

import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import types
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock
from urllib.parse import unquote

from module_platform import api, healing, visual
from module_platform.build import ModuleBuilder, failure_digest
from module_platform.environment import _other_interpreter
from module_platform.files import locked, replace_file
from module_platform.layout import entry_stem, python_for, scaffold
from module_platform.preview import PreviewManager
from module_platform.providers import AnthropicProvider, OpenAIProvider, ProviderError
from module_platform.providers.anthropic_provider import SpendLedger
from module_platform.providers.base import ModelRequest
from test_workflow import Helpers, Tweaked

SRC = str(Path(__file__).resolve().parents[1] / "src")
APP = "from bokeh.io import curdoc\nfrom bokeh.models import Div\ncurdoc().add_root(Div(text='hi'))\n"


class NameTests(Helpers):
    def test_names_work_on_every_system(self):
        for name, stem in {"Gas Laws": "Gas_Laws", "Równania różniczkowe": "Rownania_rozniczkowe", "Łamanie światła": "Lamanie_swiatla", "Équations d'état": "Equations_d_etat", "Éléments finis": "Elements_finis",
                           "熱力学": "module", "熱力学 PCA": "PCA", "3D plots": "m_3D_plots", "Con": "m_Con", "lpt1": "m_lpt1",
                           "lambda": "m_lambda", "x² + 1": "x2_1", "!!!": "module"}.items():
            self.assertEqual(entry_stem(name), stem)
            self.assertTrue(stem.isascii() and stem.isidentifier(), stem)
            self.assertEqual(entry_stem(stem), stem)  # the Builder is told the name from the folder, not from the project

    def test_a_project_with_accented_letters_previews_and_downloads(self):
        """2026-12-27: the download failed (a raw name in a header), and Bokeh answered 404 for the app."""
        client = self.make_client({"replay": Tweaked()})
        project = client.post("/api/v1/projects", json={"name": "Równania różniczkowe"}).get_json()
        module = Path(project["module_dir"])
        (module / f"{module.name}.py").write_text(APP, encoding="utf-8")
        info = client.post(f"/api/v1/projects/{project['id']}/preview").get_json()
        client.delete(f"/api/v1/projects/{project['id']}/preview")
        self.assertEqual(info["state"], "running", info)
        response = client.get(f"/api/v1/projects/{project['id']}/download")
        header = response.headers["Content-Disposition"]
        header.encode("ascii")
        self.assertIn('filename="Rownania_rozniczkowe.zip"', header)
        self.assertEqual(unquote(header.split("filename*=UTF-8''")[1]), "Równania_różniczkowe.zip")
        self.assertIn("Rownania_rozniczkowe/Rownania_rozniczkowe.py", zipfile.ZipFile(io.BytesIO(response.data)).namelist())

    def test_a_linked_module_bokeh_cannot_serve_says_what_to_rename(self):
        module = Path(tempfile.mkdtemp()) / "Mod"
        module.mkdir()
        (module / "Światło.py").write_text(APP, encoding="utf-8")
        info = PreviewManager().start("p", module)
        self.assertEqual(info["state"], "failed")
        self.assertIn("for example to Swiatlo.py", info["message"])


class ChildProcessTests(unittest.TestCase):
    def setUp(self):
        self.module = Path(tempfile.mkdtemp()) / "Mod"
        (self.module / "tests").mkdir(parents=True)

    def test_checks_read_any_output_and_run_the_module_in_utf8(self):
        """On Windows an accented letter in a test's output ended the build with a UnicodeDecodeError."""
        (self.module / "tests" / "test_a.py").write_text(
            "import sys, unittest\nclass T(unittest.TestCase):\n    def test_a(self):\n"
            "        sys.stderr.buffer.write(b'caf\\xe9 '); print('x ≤ é', file=sys.stderr)\n"
            "        self.assertEqual(sys.flags.utf8_mode, 1)\n        self.fail('Δ')\n", encoding="utf-8")
        result = ModuleBuilder._run_checks(self.module)
        self.assertFalse(result["passed"])
        self.assertIn("x ≤ é", result["output"])
        self.assertIn("AssertionError: Δ", result["output"])

    def test_a_windows_traceback_points_at_the_module_and_not_the_library(self):
        log = ('Traceback (most recent call last):\n  File "C:\\work\\Gas\\tabs\\fit.py", line 7, in run\n    fit()\n'
               '  File "C:\\Python313\\Lib\\json\\decoder.py", line 3, in decode\n    raise x\nValueError: bad\n')
        self.assertEqual(visual.server_errors(log), ['File "C:\\work\\Gas\\tabs\\fit.py", line 7, in run: ValueError: bad'])
        failures = "".join(f"\n{'=' * 70}\nERROR: test_{n} (test_a.T)\n{'-' * 70}\n{log}" for n in "ab")
        self.assertIn("in run]", failure_digest(failures))

    def test_a_modules_own_environment_is_found_on_windows(self):
        python = self.module / "venv" / "Scripts" / "python.exe"
        python.parent.mkdir(parents=True)
        python.write_text("", encoding="utf-8")
        with mock.patch("sys.platform", "win32"):
            self.assertEqual(python_for(self.module), str(python))
        with mock.patch("sys.platform", "linux"):  # a Windows environment on a shared disk cannot run here
            self.assertNotEqual(python_for(self.module), str(python))

    def test_an_interpreter_that_cannot_run_is_not_fatal(self):
        self.assertTrue(_other_interpreter(str(self.module / "missing"), ())[0])

    def test_command_txt_serves_every_system(self):
        (self.module / "Mod.py").write_text(APP, encoding="utf-8")
        for page in (False, True):
            if page:
                (self.module / "templates").mkdir()
                (self.module / "templates" / "index.html").write_text("{{ script | safe }}", encoding="utf-8")
                (self.module / "command.txt").unlink()
            scaffold(self.module)
            text = (self.module / "command.txt").read_text(encoding="utf-8")
            self.assertIn("Python 3.12, 3.13 or 3.14", text)
            start = "flask_app.py" if page else "-m bokeh serve --show Mod.py"
            self.assertRegex(text, rf"macOS, Linux: +python3 {start}")
            self.assertRegex(text, rf"Windows: +python {start}")


class BrowserTests(unittest.TestCase):
    """The browser check was off on Windows and Linux even with a browser installed: only macOS paths were known."""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(mock.patch.stopall)
        mock.patch.object(Path, "home", return_value=self.root).start()

    def on(self, system, **environment):
        mock.patch("sys.platform", system).start()
        mock.patch.dict("os.environ", {**environment, "MODULE_FOUNDRY_VISUAL": "on"}, clear=True).start()

    def put(self, path):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("", encoding="utf-8")
        target.chmod(0o755)
        return str(target)

    def test_windows_finds_chrome_then_edge(self):
        self.on("win32", **{"PROGRAMFILES": str(self.root / "PF"), "PROGRAMFILES(X86)": str(self.root / "PF86"), "LOCALAPPDATA": str(self.root / "Local")})
        self.assertEqual((visual.installed_browsers(), visual.available()), ([], False))
        edge = self.put("PF86/Microsoft/Edge/Application/msedge.exe")
        chrome = self.put("Local/Google/Chrome/Application/chrome.exe")
        self.assertEqual((visual.installed_browsers(), visual.available()), ([chrome, edge], True))

    @unittest.skipIf(os.name == "nt", "looks up programs without .exe")
    def test_linux_finds_chromium_on_the_path(self):
        self.on("linux", PATH=str(self.root / "bin"))
        with mock.patch.object(visual, "Path", side_effect=lambda p: self.root / "none" if str(p) == "/opt/google/chrome/chrome" else Path(p)):
            self.assertEqual(visual.installed_browsers(), [])
            chromium = self.put("bin/chromium-browser")
            self.assertEqual(visual.installed_browsers(), [chromium])

    def test_playwrights_own_browser_is_found_where_each_system_keeps_it(self):
        with mock.patch.object(visual, "installed_browsers", return_value=[]):
            for system, folder, environment in (("linux", ".cache", {}), ("linux", "xdg", {"XDG_CACHE_HOME": str(self.root / "xdg")}),
                                                ("win32", "Local", {"LOCALAPPDATA": str(self.root / "Local")}), ("darwin", "Library/Caches", {})):
                self.on(system, **environment)
                self.assertFalse(visual.available(), (system, folder))
                self.put(f"{folder}/ms-playwright/chromium_headless_shell-1187/shell")
                self.assertTrue(visual.available(), (system, folder))
            self.on("linux", PLAYWRIGHT_BROWSERS_PATH=str(self.root / "own"))
            self.assertFalse(visual.available())
            self.put("own/chromium-1187/chrome")
            self.assertTrue(visual.available())


class Refused(Exception):
    """What the vendors' SDKs raise: the HTTP status and the body as text."""

    def __init__(self, status, text):
        super().__init__(f"Error code: {status} - {text}")
        self.status_code = status


class AccountTests(Helpers):
    # The real wording; the request ID holds "529", which alone made a rejected key look like a busy service.
    CASES = [(401, "{'type': 'error', 'error': {'type': 'authentication_error', 'message': 'invalid x-api-key'}, 'request_id': 'req_529'}", "key"),
             (403, "{'type': 'error', 'error': {'type': 'permission_error', 'message': 'Your API key does not have permission'}}", "key"),
             (400, "{'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'Your credit balance is too low to access the Anthropic API.'}}", "credit"),
             (400, "{'type': 'error', 'error': {'type': 'invalid_request_error', 'message': 'You have reached your specified API usage limits. "
                   "You will regain access on 2027-01-01 at 00:00 UTC.'}}", "credit")]

    def failing(self, status, text):
        client = mock.Mock()
        client.messages.stream.side_effect = Refused(status, text)
        client.responses.create.side_effect = Refused(status, text)
        return client

    def test_a_refused_key_or_account_says_who_can_fix_it_and_is_not_retried(self):
        for status, text, kind in self.CASES:
            sdk = self.failing(status, text)
            client = self.make_client({"claude": AnthropicProvider(api_key="t", client=sdk)})
            run = client.post("/api/v1/runs", json={"goal": "Teach PCA", "provider": "claude"}).get_json()
            client.post(f"/api/v1/runs/{run['id']}/chat", json={"content": "Teach PCA"})
            run = self.wait_settled(client, run["id"])
            self.assertEqual(sdk.messages.stream.call_count, 1, text)  # no automatic retry
            card = run["recovery"]
            self.assertEqual((card["kind"], [a["action"] for a in card["actions"]]), (kind, ["wait", "retry"]))
            words = card["title"] + card["reason"] + card["actions"][0]["label"] + card["actions"][0]["hint"]
            self.assertNotIn("unexpected", words)
            self.assertIn(".env" if kind == "key" else "admin", words)
        self.assertIn("2027-01-01", card["detail"])

    def test_openai_never_repeats_the_key(self):
        for status, text, words in ((401, "{'error': {'message': 'Incorrect API key provided: sk-abc***xyz'}}", "API key rejected"),
                                    (429, "{'error': {'code': 'insufficient_quota'}}", "No credit left")):
            with self.assertRaises(ProviderError) as caught:
                OpenAIProvider(client=self.failing(status, text)).generate(ModelRequest("r", "builder", "s", ()))
            self.assertIn(words, str(caught.exception))
            self.assertNotIn("sk-", str(caught.exception))
            self.assertFalse(healing.retryable(caught.exception) or healing.transient(caught.exception))

    def test_other_errors_are_still_told_apart(self):
        with self.assertRaises(ProviderError) as caught:
            AnthropicProvider(api_key="t", client=self.failing(529, "overloaded")).generate(ModelRequest("r", "builder", "s", ()))
        self.assertTrue(healing.retryable(caught.exception))


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(tempfile.mkdtemp()) / "spend.json"

    def python(self, code, **options):
        return subprocess.Popen([sys.executable, "-c", code, str(self.path)], env={**os.environ, "PYTHONPATH": SRC}, **options)

    def test_copies_of_the_platform_on_the_same_data_keep_one_total(self):
        """Each copy wrote its own total over the other's, so money already spent disappeared from the record."""
        first, second = SpendLedger(self.path, 1.0, 0.5), SpendLedger(self.path, 1.0, 0.5)
        first.add("claude-haiku-5-5", 0.4, "p1")
        second.add("claude-haiku-5-5", 0.2, "p1")
        self.assertEqual(first.snapshot()["total_usd"], 0.6)
        with self.assertRaises(ProviderError):  # the project's budget counts what the other copy spent
            first.check("p1")
        code = ("import sys\nfrom pathlib import Path\nfrom module_platform.providers.anthropic_provider import SpendLedger\n"
                "ledger = SpendLedger(Path(sys.argv[1]), 9)\nfor _ in range(25): ledger.add('m', 0.01, 'p2')")
        for process in [self.python(code) for _ in range(4)]:
            self.assertEqual(process.wait(timeout=60), 0)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual((saved["calls"], round(saved["total_usd"], 6), saved["by_project"]["p2"]), (102, 1.6, 1.0))

    def test_a_crash_leaves_no_stale_lock(self):
        lock = Path(f"{self.path}.lock")
        holder = self.python("import sys, time\nfrom pathlib import Path\nfrom module_platform.files import locked\n"
                             "with locked(Path(sys.argv[1] + '.lock')):\n    print('held', flush=True)\n    time.sleep(60)", stdout=subprocess.PIPE)
        self.addCleanup(holder.stdout.close)
        holder.stdout.readline()
        with locked(lock, timeout=0.1) as held:
            self.assertFalse(held)
        holder.kill()
        holder.wait(timeout=10)
        with locked(lock, timeout=5) as held:
            self.assertTrue(held)

    def test_money_spent_outside_this_copy_is_shown_and_counts_against_the_budget(self):
        ledger = SpendLedger(self.path, 10.0)
        ledger.add("m", 1.5)
        self.assertEqual((ledger.snapshot()["all_usd"], ledger.snapshot()["elsewhere"]), (1.5, []))
        self.path.with_name("spend-elsewhere.json").write_text('[{"label": "Test rounds", "usd": 9}]', encoding="utf-8")
        ledger.add("m", 0.25)
        shown = ledger.snapshot()
        self.assertEqual((shown["total_usd"], shown["all_usd"], shown["elsewhere"]), (1.75, 10.75, [{"label": "Test rounds", "usd": 9.0}]))
        with self.assertRaisesRegex(ProviderError, r"\$10\.75 spent of \$10\.00"):
            ledger.check()

    def test_a_damaged_record_does_not_reset_a_running_total(self):
        ledger = SpendLedger(self.path, 1.0)
        ledger.add("m", 0.4)
        self.path.write_text("{", encoding="utf-8")
        ledger.add("m", 0.4)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["total_usd"], 0.8)

    def test_windows_locks_one_byte_and_swaps_files_again_when_they_are_busy(self):
        calls = []
        fake = types.SimpleNamespace(LK_NBLCK=2, LK_UNLCK=0, locking=lambda _fd, mode, size: calls.append((mode, size)))
        with mock.patch("sys.platform", "win32"), mock.patch.dict("sys.modules", msvcrt=fake):
            with locked(Path(f"{self.path}.lock")) as held:
                self.assertTrue(held)
        self.assertEqual(calls, [(2, 1), (0, 1)])
        real, busy = Path.replace, [PermissionError(), PermissionError()]
        with mock.patch.object(Path, "replace", lambda source, target: (_ for _ in ()).throw(busy.pop()) if busy else real(source, target)):
            replace_file(self.path, "done")
        self.assertEqual([p.name for p in self.path.parent.glob("spend.json*") if p.suffix != ".lock"], ["spend.json"])


class StartTests(Helpers):
    def config(self, **environment):
        root = Path(tempfile.mkdtemp())
        clean = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "OPENAI", "MODULE_FOUNDRY"))}
        with mock.patch.dict("os.environ", {**clean, **environment}, clear=True):
            return api.create_app(data_root=root).test_client().get("/api/v1/config").get_json()

    def test_config_says_when_the_wanted_agents_are_not_the_ones_in_use(self):
        """Without a key the recorded demo ran and ended in a finished module, which looked like success."""
        with mock.patch.object(api, "load_env"):
            missing = self.config(MODULE_FOUNDRY_PROVIDER="claude")
            self.assertEqual((missing["default_provider"], missing["wanted_provider"]), ("replay", "claude"))
            self.assertIn("CLAUDE_API_KEY= in the .env file", missing["notice"])
            self.assertIn("not claude, openai or replay", self.config(MODULE_FOUNDRY_PROVIDER="cluade")["notice"])
            for fine in ({}, {"MODULE_FOUNDRY_PROVIDER": "replay"}, {"MODULE_FOUNDRY_PROVIDER": " Claude", "CLAUDE_API_KEY": "test"}):
                self.assertIsNone(self.config(**fine)["notice"], fine)

    def test_port_in_env_file_is_used(self):
        """PORT was read before .env was loaded, so setting it there did nothing."""
        root = Path(tempfile.mkdtemp())
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        (root / ".env").write_text(f"\ufeffPORT={port}\n", encoding="utf-8")
        environment = {k: v for k, v in os.environ.items() if k != "PORT"}
        with mock.patch.dict("os.environ", environment, clear=True), mock.patch.object(api, "ROOT", root), \
                mock.patch.object(api, "create_app") as create, mock.patch("builtins.print"):
            create.return_value.extensions = {"module_foundry": {"workflow": types.SimpleNamespace(default_provider="replay")}}
            api.main()
        self.assertEqual(create.return_value.run.call_args.kwargs["port"], port)

    def test_a_taken_port_stops_the_start_and_names_the_setting(self):
        from werkzeug.serving import make_server

        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            other.settimeout(0.1)
            port = other.getsockname()[1]
            with mock.patch.dict("os.environ", PORT=str(port)), mock.patch.object(api, "create_app") as create, \
                    mock.patch.object(api, "load_env"), mock.patch("urllib.request.urlopen", side_effect=OSError), self.assertRaises(SystemExit) as stopped:
                api.main()
            create.assert_not_called()  # a second copy must not touch the first one's runs
            self.assertIn(f"Port {port} cannot be used", str(stopped.exception))
            self.assertIn("set PORT in .env", str(stopped.exception))
        self.assertIsNone(api.port_problem(port))
        server = make_server("127.0.0.1", 0, self.make_client({"replay": Tweaked()}).application, threaded=True)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.assertIn("already running", api.port_problem(server.server_port))

    def test_a_port_that_is_no_number_is_explained(self):
        with mock.patch.dict("os.environ", PORT="80a"), self.assertRaises(SystemExit) as stopped:
            api.chosen_port()
        self.assertIn("PORT=80a", str(stopped.exception))

    def test_windows_binds_exclusively_so_two_copies_never_share_a_port(self):
        fake = mock.MagicMock()
        with mock.patch("sys.platform", "win32"), mock.patch.object(socket, "SO_EXCLUSIVEADDRUSE", -5, create=True), \
                mock.patch.object(api.socket, "socket", return_value=fake):
            self.assertIsNone(api.port_problem(8169))
        fake.__enter__().setsockopt.assert_called_once_with(socket.SOL_SOCKET, -5, 1)


if __name__ == "__main__":
    unittest.main()
