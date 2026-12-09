import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import privacy, runner, state  # noqa: E402
from shellora.llm import ParseError, parse_explanation, parse_reply  # noqa: E402


class PrivacyTests(unittest.TestCase):
    def test_masks_common_secrets(self):
        samples = [
            "key sk-abcdefghijklmnop123456 here",
            "gsk_abcdefghijklmnopqrstuvwxyz",
            "AIzaSyA1234567890abcdefghijklmnop",
            "ghp_abcdefghijklmnopqrstuv123456",
            "Authorization: Bearer abcdefghijklmnopqrstuvwxyz",
            "password=hunter2",
            "API_KEY: abc123",
            "git clone https://user:pass123@github.com/x/y",
        ]
        for text in samples:
            out = privacy.redact(text)
            self.assertIn("[REDACTED]", out, text)
        self.assertNotIn("hunter2", privacy.redact("password=hunter2"))
        self.assertNotIn("pass123", privacy.redact(samples[-1]))

    def test_leaves_normal_text_alone(self):
        text = "ls: cannot access '/nope': No such file or directory"
        self.assertEqual(privacy.redact(text), text)

    def test_tail_keeps_the_end(self):
        text = "a" * 5000 + "THE-END"
        out = privacy.tail(text, 100)
        self.assertTrue(out.endswith("THE-END"))
        self.assertLessEqual(len(out), 103)


class ParserTests(unittest.TestCase):
    def test_explanation_ok(self):
        e = parse_explanation(
            '```json\n{"summary": "S", "parts": [{"text": "ls", "meaning": "list"}, {"bad": 1}], "warnings": ["w", ""]}\n```'
        )
        self.assertEqual(e.summary, "S")
        self.assertEqual(e.parts, [("ls", "list")])
        self.assertEqual(e.warnings, ["w"])

    def test_explanation_missing_summary(self):
        with self.assertRaises(ParseError):
            parse_explanation('{"command": "ls"}')

    def test_reply_still_works(self):
        self.assertEqual(parse_reply('{"command": "pwd", "explanation": "x"}').command, "pwd")


class StateTests(unittest.TestCase):
    def test_roundtrip_and_permissions(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = dict(os.environ)
            try:
                os.environ["XDG_STATE_HOME"] = tmp
                self.assertIsNone(state.load_last_run())
                state.save_last_run("ls /nope", 2, "ls: cannot access")
                data = state.load_last_run()
                self.assertEqual((data["command"], data["exit_code"]), ("ls /nope", 2))
                mode = state.state_dir().joinpath("last_run.json").stat().st_mode & 0o777
                self.assertEqual(oct(mode), "0o600")
            finally:
                os.environ.clear()
                os.environ.update(old)


class RunnerTests(unittest.TestCase):
    def test_captures_output_and_exit_code(self):
        code, out = runner.run_captured("echo hello; echo oops >&2; exit 5")
        self.assertEqual(code, 5)
        self.assertIn("hello", out)
        self.assertIn("oops", out)

    def test_argv_list_without_shell(self):
        code, out = runner.run_captured(["echo", "a b"])
        self.assertEqual(code, 0)
        self.assertIn("a b", out)

    def test_missing_program(self):
        code, _ = runner.run_captured(["definitely-not-a-real-program-xyz"])
        self.assertEqual(code, 127)


if __name__ == "__main__":
    unittest.main()
