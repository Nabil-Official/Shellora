import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import migrate, shellhook  # noqa: E402

OLD_BLOCK = "# >>> shellmate >>>\nshellmate() { command shellmate \"$@\"; }\n# <<< shellmate <<<\n"


class MigrateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.home = Path(self.tmp.name)
        self.old_env = dict(os.environ)
        os.environ["XDG_CONFIG_HOME"] = str(self.home / "cfg")
        os.environ["XDG_STATE_HOME"] = str(self.home / "state")

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    def test_nothing_to_do_is_silent(self):
        self.assertEqual(migrate.migrate(self.home), [])

    def test_settings_and_history_are_moved_with_their_content(self):
        (self.home / "cfg" / "shellmate").mkdir(parents=True)
        (self.home / "cfg" / "shellmate" / "config.json").write_text('{"active": "gemini"}')
        (self.home / "state" / "shellmate").mkdir(parents=True)
        (self.home / "state" / "shellmate" / "last_run.json").write_text("{}")
        messages = migrate.migrate(self.home)
        self.assertEqual(len(messages), 2)
        self.assertEqual((self.home / "cfg" / "shellora" / "config.json").read_text(), '{"active": "gemini"}')
        self.assertTrue((self.home / "state" / "shellora" / "last_run.json").exists())
        self.assertFalse((self.home / "cfg" / "shellmate").exists())
        self.assertEqual(migrate.migrate(self.home), [])                     # second run does nothing

    def test_existing_new_settings_are_never_overwritten(self):
        (self.home / "cfg" / "shellmate").mkdir(parents=True)
        (self.home / "cfg" / "shellmate" / "config.json").write_text("old")
        (self.home / "cfg" / "shellora").mkdir(parents=True)
        (self.home / "cfg" / "shellora" / "config.json").write_text("new")
        migrate.migrate(self.home)
        self.assertEqual((self.home / "cfg" / "shellora" / "config.json").read_text(), "new")
        self.assertTrue((self.home / "cfg" / "shellmate").exists())

    def test_old_shell_block_is_replaced_and_other_content_kept(self):
        (self.home / ".bashrc").write_text("export KEEP=1\n\n" + OLD_BLOCK + "\nalias ll='ls -l'\n")
        messages = migrate.migrate(self.home)
        text = (self.home / ".bashrc").read_text()
        self.assertNotIn("# >>> shellmate >>>", text)
        self.assertEqual(text.count(shellhook.MARK_BEGIN), 1)
        self.assertIn("export KEEP=1", text)
        self.assertIn("alias ll=", text)
        self.assertTrue(any("source ~/.bashrc" in m for m in messages))

    def test_no_shell_block_is_added_when_the_user_never_had_one(self):
        (self.home / ".bashrc").write_text("export KEEP=1\n")
        migrate.migrate(self.home)
        self.assertNotIn("shellora", (self.home / ".bashrc").read_text())


if __name__ == "__main__":
    unittest.main()
