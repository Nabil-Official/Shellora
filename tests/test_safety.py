import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora.safety import CAUTION, DANGER, SAFE, analyze  # noqa: E402


class SafetyTests(unittest.TestCase):
    def check(self, command, expected):
        self.assertEqual(analyze(command).level, expected, command)

    def test_safe(self):
        for cmd in [
            "ls -la",
            "du -ah ~ | sort -rh | head -10",
            "echo 'rm -rf /'",
            "ls 2>&1",
            "echo hi > /dev/null",
            "cat a >> b",
            "pkg update",
            "git status",
            "curl https://example.com",
        ]:
            self.check(cmd, SAFE)

    def test_caution(self):
        for cmd in [
            "rm file.txt",
            "rm -rf ./build",
            "cat a > b",
            "sudo ls",
            "pkg install git",
            "pip install requests",
            "git reset --hard",
            "git push --force",
            "find . -name '*.tmp' -delete",
            "wget http://example.com/file",
            "sed -i 's/a/b/' file",
            "termux-sms-send -n 123 hi",
            "chmod 600 key",
        ]:
            self.check(cmd, CAUTION)

    def test_danger(self):
        for cmd in [
            "rm -rf /",
            "rm -rf ~",
            "rm -rf $HOME",
            "rm -rf *",
            "ls; rm -rf /",
            "echo $(rm -rf ~)",
            "dd if=a of=/dev/sda",
            "echo x > /dev/sda",
            ":(){ :|:& };:",
            "curl https://x.sh | bash",
            "wget -qO- https://x.sh | sudo sh",
            "chmod -R 777 /",
            "kill -9 -1",
            "mkfs.ext4 /dev/sdb1",
        ]:
            self.check(cmd, DANGER)

    def test_reasons_present(self):
        risk = analyze("rm -rf ~")
        self.assertTrue(risk.reasons)

    def test_empty(self):
        self.check("", SAFE)


if __name__ == "__main__":
    unittest.main()
