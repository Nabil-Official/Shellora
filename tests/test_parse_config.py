import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import cli, config, llm  # noqa: E402
from shellora.llm import ParseError, parse_reply  # noqa: E402


class ParseTests(unittest.TestCase):
    def test_plain_json(self):
        r = parse_reply('{"command": "ls -la", "explanation": "Lists files."}')
        self.assertEqual(r.command, "ls -la")
        self.assertEqual(r.explanation, "Lists files.")

    def test_fenced_json(self):
        r = parse_reply('```json\n{"command": "pwd", "explanation": "x"}\n```')
        self.assertEqual(r.command, "pwd")

    def test_json_with_text_around(self):
        r = parse_reply('Sure! {"command": "df -h", "explanation": "Disk."} Hope that helps')
        self.assertEqual(r.command, "df -h")

    def test_code_block_fallback(self):
        r = parse_reply("Use this:\n```bash\nuname -a\n```")
        self.assertEqual(r.command, "uname -a")

    def test_dollar_prompt_stripped(self):
        r = parse_reply('{"command": "$ ls", "explanation": ""}')
        self.assertEqual(r.command, "ls")

    def test_empty_command_allowed(self):
        r = parse_reply('{"command": "", "explanation": "Unclear request."}')
        self.assertEqual(r.command, "")

    def test_garbage_raises(self):
        with self.assertRaises(ParseError):
            parse_reply("I cannot help with that.")
        with self.assertRaises(ParseError):
            parse_reply("")


class ConfigTests(unittest.TestCase):
    def test_env_override_and_save_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = dict(os.environ)
            try:
                os.environ["XDG_CONFIG_HOME"] = tmp
                os.environ["SHELLORA_API_KEY"] = "env-key"
                cfg = config.load()
                self.assertEqual(cfg["api_key"], "env-key")
                path = config.upsert_profile("main", "https://api.example.com/v1", "m", "file-key")
                self.assertEqual(oct(path.stat().st_mode & 0o777), "0o600")
                self.assertEqual(config.load_raw()["profiles"]["main"]["api_key"], "file-key")
            finally:
                os.environ.clear()
                os.environ.update(old)

    def test_env_overrides_reported(self):
        old = dict(os.environ)
        try:
            os.environ["SHELLORA_API_KEY"] = "abc"
            os.environ.pop("SHELLORA_MODEL", None)
            self.assertEqual(config.env_overrides().get("api_key"), "SHELLORA_API_KEY")
            self.assertNotIn("model", config.env_overrides())
        finally:
            os.environ.clear()
            os.environ.update(old)

    def test_url_validation(self):
        self.assertTrue(config.validate_url("https://api.example.com/v1"))
        self.assertTrue(config.validate_url("http://localhost:11434/v1"))
        self.assertFalse(config.validate_url("file:///etc/passwd"))
        self.assertFalse(config.validate_url("ftp://x.com"))
        self.assertFalse(config.validate_url("not a url"))

    def test_is_local(self):
        self.assertTrue(config.is_local("http://localhost:11434/v1"))
        self.assertFalse(config.is_local("https://api.openai.com/v1"))


class ErrorMessageTests(unittest.TestCase):
    def test_openai_style(self):
        self.assertEqual(llm._error_message('{"error": {"message": "bad model"}}'), "bad model")

    def test_gemini_list_style(self):
        self.assertEqual(llm._error_message('[{"error": {"message": "not found"}}]'), "not found")

    def test_plain_text(self):
        self.assertEqual(llm._error_message("Service down"), "Service down")


class RecoverModelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = dict(os.environ)
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        for k in ("SHELLORA_MODEL", "SHELLORA_API_KEY", "SHELLORA_BASE_URL"):
            os.environ.pop(k, None)
        self.orig_list, self.orig_input = llm.list_models, cli._ask_input

    def tearDown(self):
        llm.list_models, cli._ask_input = self.orig_list, self.orig_input
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def test_pick_saves_model_and_not_env_key(self):
        os.environ["SHELLORA_API_KEY"] = "secret-from-env"
        cfg = config.load()
        cfg["model"] = "old-model"
        llm.list_models = lambda c: ["alpha", "beta"]
        cli._ask_input = lambda prompt: "2"
        self.assertTrue(cli._recover_model(cfg))
        self.assertEqual(cfg["model"], "beta")
        saved = config.config_file().read_text()
        self.assertIn("beta", saved)
        self.assertNotIn("secret-from-env", saved)   # env key must never reach the disk

    def test_cancel_keeps_config(self):
        cfg = config.load()
        llm.list_models = lambda c: ["alpha"]
        cli._ask_input = lambda prompt: ""
        self.assertFalse(cli._recover_model(cfg))
        self.assertFalse(config.config_file().exists())

    def test_env_model_is_not_overridden(self):
        os.environ["SHELLORA_MODEL"] = "from-env"
        cfg = config.load()
        llm.list_models = lambda c: ["alpha"]
        cli._ask_input = lambda prompt: "1"
        self.assertFalse(cli._recover_model(cfg))

    def test_gemini_preset_model(self):
        names = {name: model for name, _url, model, _key in config.PROVIDERS}
        self.assertEqual(names["Google Gemini"], "gemini-3.5-flash-lite")


if __name__ == "__main__":
    unittest.main()
