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

from shellora import cli, config, state  # noqa: E402

REPLY = json.dumps({"command": "echo from-%s", "explanation": "x"})


def make_server(name, status=200, message="limit reached"):
    hits = []

    class H(BaseHTTPRequestHandler):
        def _send(self, code, obj):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length", 0)))
            hits.append(1)
            if status == 200:
                self._send(200, {"choices": [{"message": {"content": REPLY % name}}]})
            else:
                self._send(status, {"error": {"message": message}})

        def do_GET(self):
            self._send(200, {"data": [{"id": "m1"}]})

        def log_message(self, *a):
            pass

    server = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, hits


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = dict(os.environ)
        for key in list(os.environ):
            if key.startswith("SHELLORA_"):
                del os.environ[key]
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        os.environ["XDG_STATE_HOME"] = self.tmp.name
        os.environ["HOME"] = self.tmp.name
        self.servers = []

    def tearDown(self):
        for s in self.servers:
            s.shutdown()
            s.server_close()
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def server(self, name, status=200, message="limit reached"):
        s, hits = make_server(name, status, message)
        self.servers.append(s)
        return f"http://127.0.0.1:{s.server_address[1]}/v1", hits

    def run_cli(self, args, stdin=""):
        env = dict(os.environ, PYTHONPATH=SRC)
        return subprocess.run([sys.executable, "-m", "shellora"] + args, input=stdin,
                              capture_output=True, text=True, env=env, timeout=30)


class ConfigTests(Base):
    def test_old_flat_config_is_migrated(self):
        config.config_dir().mkdir(parents=True)
        config.config_file().write_text(json.dumps(
            {"base_url": "https://x.example/v1", "model": "old-m", "api_key": "k1", "language": "Bangla"}))
        raw = config.load_raw()
        self.assertEqual(raw["active"], "default")
        self.assertEqual(raw["profiles"]["default"]["model"], "old-m")
        self.assertEqual(raw["language"], "Bangla")
        cfg = config.load()
        self.assertEqual((cfg["profile"], cfg["api_key"], cfg["language"]), ("default", "k1", "Bangla"))

    def test_profile_lifecycle(self):
        config.upsert_profile("groq", "https://g/v1", "gm", "gk")
        self.assertEqual(config.load_raw()["active"], "groq")          # first profile becomes active
        config.upsert_profile("gemini", "https://m/v1", "mm", "mk", add_to_fallback=True)
        raw = config.load_raw()
        self.assertEqual((raw["active"], raw["fallback"]), ("groq", ["gemini"]))
        config.set_active("gemini")
        self.assertEqual(config.load()["profile"], "gemini")
        config.remove_profile("gemini")
        raw = config.load_raw()
        self.assertEqual((raw["active"], raw["fallback"]), ("groq", []))
        with self.assertRaises(config.ProfileError):
            config.set_active("nope")

    def test_unknown_profile_raises(self):
        config.upsert_profile("groq", "https://g/v1", "gm", "gk")
        with self.assertRaises(config.ProfileError):
            config.load("missing")

    def test_env_applies_to_active_profile_only(self):
        config.upsert_profile("a", "https://a/v1", "am", "ak")
        config.upsert_profile("b", "https://b/v1", "bm", "bk", add_to_fallback=True)
        os.environ["SHELLORA_MODEL"] = "forced"
        first = config.load()
        self.assertEqual(first["model"], "forced")
        chain = config.fallback_chain(first)
        self.assertEqual([c["profile"] for c in chain], ["a", "b"])
        self.assertEqual(chain[1]["model"], "bm")                       # backups ignore env overrides

    def test_chain_skips_profiles_without_a_key(self):
        config.upsert_profile("a", "https://a/v1", "m", "ak")
        config.upsert_profile("nokey", "https://n/v1", "m", "", add_to_fallback=True)
        config.upsert_profile("local", "http://localhost:11434/v1", "m", "", add_to_fallback=True)
        names = [c["profile"] for c in config.fallback_chain(config.load("a"))]
        self.assertEqual(names, ["a", "local"])

    def test_set_model_never_stores_env_key(self):
        os.environ["SHELLORA_API_KEY"] = "secret-env-key"
        config.set_profile_model("default", "new-model")
        self.assertNotIn("secret-env-key", config.config_file().read_text())


class FailoverTests(Base):
    def setup_two(self, first_status):
        url1, hits1 = self.server("one", first_status)
        url2, hits2 = self.server("two", 200)
        config.upsert_profile("one", url1, "m", "k1")
        config.upsert_profile("two", url2, "m", "k2", add_to_fallback=True)
        return hits1, hits2

    def test_rate_limit_switches_to_backup_then_skips_it_next_time(self):
        hits1, hits2 = self.setup_two(429)
        cfg = config.load()
        text = cli._chat_text(cfg, [{"role": "user", "content": "hi"}])
        self.assertIn("from-two", text)
        self.assertEqual((len(hits1), len(hits2)), (1, 1))
        self.assertTrue(state.in_cooldown("one"))
        cli._chat_text(cfg, [{"role": "user", "content": "again"}])
        self.assertEqual(len(hits1), 1)          # the limited profile is skipped while it cools down
        self.assertEqual(len(hits2), 2)

    def test_no_credits_is_reported_clearly_and_cools_down_longer(self):
        url1, _ = self.server("one", 429, "You have no credits remaining. Add credits to continue.")
        url2, _ = self.server("two", 200)
        config.upsert_profile("one", url1, "m", "k1")
        config.upsert_profile("two", url2, "m", "k2", add_to_fallback=True)
        self.assertIn("from-two", cli._chat_text(config.load(), [{"role": "user", "content": "hi"}]))
        self.assertGreater(state.cooldown_left("one"), 600)

    def test_server_error_switches_too(self):
        hits1, hits2 = self.setup_two(503)
        self.assertIn("from-two", cli._chat_text(config.load(), [{"role": "user", "content": "hi"}]))

    def test_rejected_key_also_switches(self):
        hits1, hits2 = self.setup_two(401)
        self.assertIn("from-two", cli._chat_text(config.load(), [{"role": "user", "content": "hi"}]))

    def test_all_failed_returns_none(self):
        url1, _ = self.server("one", 429)
        url2, _ = self.server("two", 500)
        config.upsert_profile("one", url1, "m", "k1")
        config.upsert_profile("two", url2, "m", "k2", add_to_fallback=True)
        self.assertIsNone(cli._chat_text(config.load(), [{"role": "user", "content": "hi"}]))

    def test_no_backup_means_no_switching(self):
        url1, hits1 = self.server("one", 429)
        url2, hits2 = self.server("two", 200)
        config.upsert_profile("one", url1, "m", "k1")
        config.upsert_profile("two", url2, "m", "k2")           # saved, but not a backup
        self.assertIsNone(cli._chat_text(config.load(), [{"role": "user", "content": "hi"}]))
        self.assertEqual(len(hits2), 0)


class CliTests(Base):
    def test_profile_commands_end_to_end(self):
        url1, hits1 = self.server("one")
        url2, hits2 = self.server("two")
        config.upsert_profile("one", url1, "m1", "k1")
        config.upsert_profile("two", url2, "m2", "k2")

        listing = self.run_cli(["profile"])
        self.assertIn("one", listing.stdout)
        self.assertIn("two", listing.stdout)
        self.assertIn("Backup order: none", listing.stdout)

        self.assertEqual(self.run_cli(["fallback", "two"]).returncode, 0)
        self.assertIn("Backup order: two", self.run_cli(["profile"]).stdout)
        self.assertEqual(self.run_cli(["fallback", "ghost"]).returncode, 1)

        self.assertEqual(self.run_cli(["use", "two"]).returncode, 0)
        out = self.run_cli(["-n", "say hi"])
        self.assertIn("from-two", out.stdout)
        self.assertEqual((len(hits1), len(hits2)), (0, 1))

        out = self.run_cli(["-n", "-p", "one", "say hi"])            # one-off profile
        self.assertIn("from-one", out.stdout)

        bad = self.run_cli(["-n", "-p", "nope", "say hi"])
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("No profile named 'nope'", bad.stderr)

    def test_env_profile_variable(self):
        url1, _ = self.server("one")
        url2, _ = self.server("two")
        config.upsert_profile("one", url1, "m1", "k1")
        config.upsert_profile("two", url2, "m2", "k2")
        os.environ["SHELLORA_PROFILE"] = "two"
        self.assertIn("from-two", self.run_cli(["-n", "hi"]).stdout)

    def test_remove_profile_needs_confirmation(self):
        url1, _ = self.server("one")
        config.upsert_profile("one", url1, "m1", "k1")
        self.run_cli(["profile", "remove", "one"], stdin="n\n")
        self.assertIn("one", config.load_raw()["profiles"])
        self.run_cli(["profile", "remove", "one"], stdin="y\n")
        self.assertNotIn("one", config.load_raw()["profiles"])

    def test_doctor_reports_each_profile(self):
        good, _ = self.server("one")
        bad, _ = self.server("two", 401)
        config.upsert_profile("one", good, "m1", "k1")
        config.upsert_profile("two", bad, "m2", "k2")
        out = self.run_cli(["doctor"])
        self.assertNotEqual(out.returncode, 0)
        self.assertIn("one: m1 works", out.stdout)
        self.assertIn("two: the key was rejected", out.stderr)

    def test_doctor_all_good(self):
        good, _ = self.server("one")
        config.upsert_profile("one", good, "m1", "k1")
        out = self.run_cli(["doctor"])
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("Everything looks good", out.stdout)

    def test_help_has_examples(self):
        out = self.run_cli(["--help"])
        self.assertIn("examples:", out.stdout)
        self.assertIn("fallback", out.stdout)
        self.assertEqual(self.run_cli(["help"]).returncode, 0)

    def test_config_shows_profile(self):
        url1, _ = self.server("one")
        config.upsert_profile("one", url1, "m1", "k1")
        out = self.run_cli(["config"])
        self.assertIn("one", out.stdout)
        self.assertNotIn("k1", out.stdout)


class InteractiveTests(Base):
    def test_shortcuts_inside_interactive_mode(self):
        url1, hits = self.server("one")
        config.upsert_profile("one", url1, "m1", "k1")
        out = self.run_cli([], stdin="help\nprofile\nexit\n")
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertIn("examples:", out.stdout)
        self.assertEqual(len(hits), 0)                                   # shortcuts made no API call


if __name__ == "__main__":
    unittest.main()
