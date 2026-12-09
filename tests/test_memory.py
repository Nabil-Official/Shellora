import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

SRC = os.path.join(os.path.dirname(__file__), "..", "src")
sys.path.insert(0, SRC)

from shellora import memory  # noqa: E402


class MemoryUnitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = dict(os.environ)
        os.environ["XDG_STATE_HOME"] = self.tmp.name
        os.environ.pop("SHELLORA_NO_MEMORY", None)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old)
        self.tmp.cleanup()

    def test_roundtrip_and_permissions(self):
        memory.add_turn("zip the photos", "zip -r p.zip photos", "Zips them.", True, 0)
        turns = memory.load_turns()
        self.assertEqual(turns[0]["command"], "zip -r p.zip photos")
        mode = memory.state_dir().joinpath("conversation.json").stat().st_mode & 0o777
        self.assertEqual(oct(mode), "0o600")

    def test_only_recent_turns_survive(self):
        for i in range(10):
            memory.add_turn(f"q{i}", f"cmd{i}", now=1000 + i)
        turns = memory.load_turns(now=1010)
        self.assertEqual(len(turns), memory.MAX_TURNS)
        self.assertEqual(turns[-1]["command"], "cmd9")

    def test_old_turns_expire(self):
        memory.add_turn("old", "old-cmd", now=1000)
        self.assertEqual(memory.load_turns(now=1000 + memory.TTL_SECONDS + 5), [])
        self.assertEqual(len(memory.load_turns(now=1000 + 60)), 1)

    def test_clear(self):
        memory.add_turn("a", "b")
        self.assertTrue(memory.clear())
        self.assertFalse(memory.clear())
        self.assertEqual(memory.load_turns(), [])

    def test_outcomes(self):
        self.assertEqual(memory.outcome({"command": "x", "ran": False}), "shown but not run")
        self.assertEqual(memory.outcome({"command": "x", "ran": True, "exit_code": 0}), "ran, exit 0")
        self.assertEqual(memory.outcome({"command": "x", "ran": True, "exit_code": 2}), "ran, failed with exit 2")
        self.assertEqual(memory.outcome({"command": "", "ran": False}), "no command suggested")

    def test_prompt_masks_secrets_and_is_marked_optional(self):
        memory.add_turn("export key sk-abcdefghijklmnop123456", "echo password=hunter2", "", True, 0)
        text = memory.render_for_prompt(memory.load_turns())
        self.assertIn("only when the new request refers back", text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("sk-abcdefghijklmnop123456", text)

    def test_empty_renders_nothing(self):
        self.assertEqual(memory.render_for_prompt([]), "")

    def test_corrupt_file_is_ignored(self):
        memory.state_dir().mkdir(parents=True, exist_ok=True)
        (memory.state_dir() / "conversation.json").write_text("not json")
        self.assertEqual(memory.load_turns(), [])


class MemoryCliTests(unittest.TestCase):
    """Run the real CLI twice against a mock API and check the second request carries the first."""

    @classmethod
    def setUpClass(cls):
        cls.bodies = []

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                cls.bodies.append(body)
                reply = {"command": "echo step-%d" % len(cls.bodies), "explanation": "x"}
                data = json.dumps({"choices": [{"message": {"content": json.dumps(reply)}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):
                pass

        cls.server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        type(self).bodies.clear()

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, args, stdin=""):
        env = dict(os.environ, PYTHONPATH=SRC, HOME=self.tmp.name, XDG_CONFIG_HOME=self.tmp.name,
                   XDG_STATE_HOME=self.tmp.name, SHELLORA_API_KEY="k", SHELLORA_MODEL="m",
                   SHELLORA_BASE_URL=f"http://127.0.0.1:{self.server.server_address[1]}/v1")
        env.pop("SHELLORA_NO_MEMORY", None)
        return subprocess.run([sys.executable, "-m", "shellora"] + args, input=stdin,
                              capture_output=True, text=True, env=env, timeout=30)

    def system_prompt(self, index):
        return self.bodies[index]["messages"][0]["content"]

    def test_followup_sees_the_previous_exchange(self):
        self.cli(["make a zip of my photos"], "y\n")                  # runs `echo step-1`
        self.cli(["now rename that"], "n\n")
        second = self.system_prompt(1)
        self.assertIn("make a zip of my photos", second)
        self.assertIn("echo step-1", second)
        self.assertIn("ran, exit 0", second)
        self.assertNotIn("Recent activity", self.system_prompt(0))       # first request had nothing to remember

    def test_not_run_is_remembered_as_not_run(self):
        self.cli(["first thing"], "n\n")
        self.cli(["second thing"], "n\n")
        self.assertIn("shown but not run", self.system_prompt(1))

    def test_fresh_flag_ignores_memory(self):
        self.cli(["remember me"], "n\n")
        self.cli(["--fresh", "something else"], "n\n")
        self.assertNotIn("remember me", self.system_prompt(1))

    def test_env_switch_turns_memory_off(self):
        self.cli(["remember me"], "n\n")
        env = dict(os.environ, SHELLORA_NO_MEMORY="1", PYTHONPATH=SRC, HOME=self.tmp.name,
                   XDG_CONFIG_HOME=self.tmp.name, XDG_STATE_HOME=self.tmp.name, SHELLORA_API_KEY="k",
                   SHELLORA_MODEL="m", SHELLORA_BASE_URL=f"http://127.0.0.1:{self.server.server_address[1]}/v1")
        subprocess.run([sys.executable, "-m", "shellora", "another"], input="n\n", capture_output=True,
                       text=True, env=env, timeout=30)
        self.assertNotIn("remember me", self.system_prompt(1))

    def test_forget_and_recent(self):
        self.cli(["remember me"], "n\n")
        out = self.cli(["recent"])
        self.assertIn("remember me", out.stdout)
        self.assertIn("forget", out.stdout)
        self.assertIn("Forgot", self.cli(["forget"]).stdout)
        self.assertIn("Nothing remembered", self.cli(["recent"]).stdout)
        self.cli(["after forgetting"], "n\n")
        self.assertNotIn("remember me", self.system_prompt(1))

    def test_interactive_mode_remembers_between_lines(self):
        self.cli([], "first line request\nn\nsecond line request\nn\nexit\n")   # each request asks "Run it?"
        self.assertEqual(len(self.bodies), 2)
        self.assertIn("first line request", self.system_prompt(1))

    def test_direct_run_is_remembered(self):
        self.cli(["run", "echo", "typed-by-hand"])
        self.cli(["and again"], "n\n")
        self.assertIn("echo typed-by-hand", self.system_prompt(0))
        self.assertIn("ran a command directly", self.system_prompt(0))


class CreditTests(unittest.TestCase):
    def run_cli(self, args):
        env = dict(os.environ, PYTHONPATH=SRC)
        return subprocess.run([sys.executable, "-m", "shellora"] + args, capture_output=True, text=True,
                              env=env, timeout=30)

    def test_version_and_help_credit_the_author(self):
        self.assertIn("Nabil Rahman", self.run_cli(["--version"]).stdout)
        self.assertIn("Created by Nabil Rahman", self.run_cli(["--help"]).stdout)


if __name__ == "__main__":
    unittest.main()
