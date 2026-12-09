"""End-to-end tests: run the real CLI against a local mock OpenAI-style server."""

import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

SRC = os.path.join(os.path.dirname(__file__), "..", "src")


class Handler(BaseHTTPRequestHandler):
    reply = ""
    status = 200
    error_body = None
    reject_temperature = False
    last_body = None
    last_auth = None

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        Handler.last_body = json.loads(self.rfile.read(length))
        Handler.last_auth = self.headers.get("Authorization")
        status = Handler.status
        if Handler.reject_temperature and "temperature" in Handler.last_body:
            status, body = 400, {"error": {"message": "Unsupported value: 'temperature' does not support 0.2"}}
        elif status >= 400 and Handler.error_body is not None:
            body = Handler.error_body
        else:
            body = {"choices": [{"message": {"content": Handler.reply}}]}
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        Handler.last_auth = self.headers.get("Authorization")
        payload = json.dumps({"data": [
            {"id": "models/gemini-flash"}, {"id": "whisper-large-v3"},
            {"id": "llama-small"}, {"id": "text-embedding-3"},
        ]}).encode()
        self.send_response(Handler.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *args):
        pass


class E2ETests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = HTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def run_cli(self, args, stdin, reply, status=200, home=None):
        Handler.reply = json.dumps(reply) if isinstance(reply, dict) else reply
        Handler.status = status
        holder = tempfile.TemporaryDirectory() if home is None else None
        tmp = home or holder.name
        try:
            env = dict(os.environ)
            env.update(
                PYTHONPATH=SRC,
                XDG_CONFIG_HOME=tmp,
                XDG_STATE_HOME=tmp,
                HOME=tmp,
                SHELLORA_BASE_URL=f"http://127.0.0.1:{self.port}/v1",
                SHELLORA_API_KEY="test-key-123",
                SHELLORA_MODEL="test-model",
            )
            env.pop("NO_COLOR", None)
            proc = subprocess.run(
                [sys.executable, "-m", "shellora"] + args,
                input=stdin, capture_output=True, text=True, env=env, timeout=30,
            )
            return proc, tmp
        finally:
            if holder:
                holder.cleanup()

    def test_confirm_and_run(self):
        proc, _ = self.run_cli(
            ["say hi"], "y\n", {"command": "echo hello-from-test", "explanation": "Prints text."}
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("hello-from-test", proc.stdout)
        self.assertEqual(Handler.last_auth, "Bearer test-key-123")
        self.assertEqual(Handler.last_body["model"], "test-model")
        roles = [m["role"] for m in Handler.last_body["messages"]]
        self.assertEqual(roles, ["system", "user"])
        self.assertEqual(Handler.last_body["messages"][1]["content"], "say hi")

    def test_cancel_does_not_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = os.path.join(tmp, "ran")
            proc, _ = self.run_cli(
                ["make a file"], "n\n", {"command": f"touch {sentinel}", "explanation": "x"}
            )
            self.assertFalse(os.path.exists(sentinel))
            self.assertIn("Nothing was run", proc.stdout)

    def test_no_run_flag(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = os.path.join(tmp, "ran")
            proc, _ = self.run_cli(
                ["-n", "make a file"], "y\n", {"command": f"touch {sentinel}", "explanation": "x"}
            )
            self.assertFalse(os.path.exists(sentinel))
            self.assertIn("touch", proc.stdout)

    def test_danger_requires_typing_yes(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = os.path.join(tmp, "ran")
            reply = {"command": f"touch {sentinel}; rm -rf ~", "explanation": "x"}
            proc, _ = self.run_cli(["wipe everything"], "y\n", reply)  # 'y' is not enough
            self.assertFalse(os.path.exists(sentinel))
            self.assertIn("DANGER", proc.stdout)
            self.assertIn("Nothing was run", proc.stdout)

    def test_yes_flag_only_skips_for_safe(self):
        proc, _ = self.run_cli(
            ["-y", "say hi"], "", {"command": "echo safe-auto", "explanation": "x"}
        )
        self.assertIn("safe-auto", proc.stdout)
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = os.path.join(tmp, "ran")
            proc, _ = self.run_cli(
                ["-y", "remove it"], "", {"command": f"touch {sentinel}; rm {sentinel}.x", "explanation": "x"}
            )
            self.assertFalse(os.path.exists(sentinel))  # caution still asks; stdin empty = cancel

    def test_empty_command_shows_explanation(self):
        proc, _ = self.run_cli(
            ["do something vague"], "", {"command": "", "explanation": "Please be more specific."}
        )
        self.assertIn("Please be more specific.", proc.stdout)

    def test_api_error_is_friendly_and_hides_key(self):
        proc, _ = self.run_cli(["hi"], "", "{}", status=401)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("rejected", proc.stderr)
        self.assertNotIn("test-key-123", proc.stdout + proc.stderr)

    def test_models_command_lists_chat_models_only(self):
        proc, _ = self.run_cli(["models"], "", "{}")
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("gemini-flash", proc.stdout)      # "models/" prefix stripped
        self.assertIn("llama-small", proc.stdout)
        self.assertNotIn("whisper", proc.stdout)         # non-chat models filtered
        self.assertNotIn("embedding", proc.stdout)
        self.assertEqual(Handler.last_auth, "Bearer test-key-123")

    def test_404_points_to_models_command(self):
        proc, _ = self.run_cli(["hi"], "", "{}", status=404)
        self.assertIn("shellora models", proc.stderr)

    def test_temperature_rejected_then_retried_without_it(self):
        Handler.reject_temperature = True
        try:
            proc, _ = self.run_cli(["-n", "date"], "", {"command": "date", "explanation": "x"})
        finally:
            Handler.reject_temperature = False
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("date", proc.stdout)
        self.assertNotIn("temperature", Handler.last_body)

    def test_provider_message_shown_for_quota_errors(self):
        Handler.error_body = {"error": {"message": "Quota exceeded for this plan"}}
        try:
            proc, _ = self.run_cli(["hi"], "", "{}", status=429)
        finally:
            Handler.error_body = None
        self.assertIn("Quota exceeded for this plan", proc.stderr)

    def test_no_credits_message_is_not_called_a_rate_limit(self):
        Handler.error_body = {"error": {"message": "You have no credits remaining. Add credits to continue."}}
        try:
            proc, _ = self.run_cli(["hi"], "", "{}", status=429)
        finally:
            Handler.error_body = None
        self.assertIn("no credits or quota left", proc.stderr)
        self.assertNotIn("Rate limit reached", proc.stderr)

    def test_plain_rate_limit_keeps_its_wording(self):
        Handler.error_body = {"error": {"message": "Too many requests, slow down"}}
        try:
            proc, _ = self.run_cli(["hi"], "", "{}", status=429)
        finally:
            Handler.error_body = None
        self.assertIn("Rate limit reached", proc.stderr)

    def test_provider_message_hidden_for_401(self):
        Handler.error_body = {"error": {"message": "Incorrect API key provided: sk-abc***xyz"}}
        try:
            proc, _ = self.run_cli(["hi"], "", "{}", status=401)
        finally:
            Handler.error_body = None
        self.assertNotIn("sk-abc", proc.stderr + proc.stdout)

    # ---------------- v0.1: explain / fix / run ----------------

    def test_explain_shows_parts_and_never_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            sentinel = os.path.join(tmp, "ran")
            reply = {
                "summary": "Creates a file.",
                "parts": [{"text": "touch", "meaning": "create an empty file"},
                          {"text": sentinel, "meaning": "the file to create"}],
                "warnings": [],
            }
            proc, _ = self.run_cli(["explain", "touch", sentinel], "", reply)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Creates a file.", proc.stdout)
            self.assertIn("create an empty file", proc.stdout)
            self.assertFalse(os.path.exists(sentinel))      # explain must never execute
            self.assertIn("touch", Handler.last_body["messages"][1]["content"])

    def test_explain_accepts_flags_like_tar(self):
        reply = {"summary": "Extracts an archive.", "parts": [{"text": "-xzvf", "meaning": "extract"}], "warnings": []}
        proc, _ = self.run_cli(["explain", "tar", "-xzvf", "a.tar.gz"], "", reply)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("tar -xzvf a.tar.gz", Handler.last_body["messages"][1]["content"])

    def test_run_records_failure_then_fix_uses_it(self):
        with tempfile.TemporaryDirectory() as home:
            proc, _ = self.run_cli(["run", "sh", "-c", "echo boom-message >&2; exit 3"], "", "{}", home=home)
            self.assertEqual(proc.returncode, 3)
            self.assertIn("shellora fix", proc.stderr)
            self.assertIn("boom-message", proc.stdout)       # output is still shown live
            fix_reply = {"command": "echo fixed", "explanation": "The step printed boom."}
            proc, _ = self.run_cli(["fix"], "", fix_reply, home=home)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertIn("Suggested fix", proc.stdout)
            self.assertIn("echo fixed", proc.stdout)
            sent = Handler.last_body["messages"][1]["content"]
            self.assertIn("Exit code: 3", sent)
            self.assertIn("boom-message", sent)

    def test_fix_hides_secrets_in_output(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_cli(["run", "sh", "-c", "echo 'token=abcd1234secret sk-abcdefghijklmnop12345' >&2; exit 1"], "", "{}", home=home)
            self.run_cli(["fix", "-n"], "", {"command": "", "explanation": "x"}, home=home)
            sent = Handler.last_body["messages"][1]["content"]
            self.assertNotIn("abcd1234secret", sent)
            self.assertNotIn("sk-abcdefghijklmnop12345", sent)
            self.assertIn("[REDACTED]", sent)

    def test_fix_nothing_to_fix_after_success(self):
        with tempfile.TemporaryDirectory() as home:
            self.run_cli(["run", "true"], "", "{}", home=home)
            proc, _ = self.run_cli(["fix"], "", "{}", home=home)
            self.assertIn("nothing to fix", proc.stdout.lower())

    def test_fix_without_history_explains_what_to_do(self):
        proc, _ = self.run_cli(["fix"], "", "{}")
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("Nothing to fix yet", proc.stderr)

    def test_fix_from_piped_error_text(self):
        reply = {"command": "pkg install libfoo", "explanation": "A library is missing."}
        proc, _ = self.run_cli(["fix", "-n", "pip", "install", "foo"], "error: libfoo.so not found\n", reply)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        sent = Handler.last_body["messages"][1]["content"]
        self.assertIn("libfoo.so not found", sent)
        self.assertIn("pip install foo", sent)

    def test_ask_run_failure_is_remembered(self):
        with tempfile.TemporaryDirectory() as home:
            proc, _ = self.run_cli(["fail please"], "y\n", {"command": "exit 4", "explanation": "x"}, home=home)
            self.assertEqual(proc.returncode, 4)
            proc, _ = self.run_cli(["fix", "-n"], "", {"command": "echo ok", "explanation": "y"}, home=home)
            self.assertIn("Exit code: 4", Handler.last_body["messages"][1]["content"])

    def test_missing_key_message(self):
        env = dict(os.environ, PYTHONPATH=SRC)
        with tempfile.TemporaryDirectory() as tmp:
            env.update(XDG_CONFIG_HOME=tmp, HOME=tmp)
            for k in ("SHELLORA_API_KEY", "SHELLORA_BASE_URL", "SHELLORA_MODEL"):
                env.pop(k, None)
            proc = subprocess.run(
                [sys.executable, "-m", "shellora", "hello"],
                capture_output=True, text=True, env=env, timeout=30,
            )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("shellora setup", proc.stderr)

    def test_connection_refused_hint_for_local_server(self):
        import socket
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()  # nothing listens on this port now
        env = dict(os.environ, PYTHONPATH=SRC)
        with tempfile.TemporaryDirectory() as tmp:
            env.update(
                XDG_CONFIG_HOME=tmp, HOME=tmp,
                SHELLORA_BASE_URL=f"http://127.0.0.1:{closed_port}/v1",
                SHELLORA_MODEL="m",
            )
            env.pop("SHELLORA_API_KEY", None)
            proc = subprocess.run(
                [sys.executable, "-m", "shellora", "hello"],
                capture_output=True, text=True, env=env, timeout=30,
            )
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn("ollama serve", proc.stderr)


if __name__ == "__main__":
    unittest.main()
