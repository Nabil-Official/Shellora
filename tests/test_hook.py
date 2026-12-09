import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from shellora import runner, shellhook  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


class RunnerCwdTests(unittest.TestCase):
    def test_final_directory_is_recorded(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = os.path.join(tmp, "newdir")
            cwd_file = os.path.join(tmp, "cwd.txt")
            old = dict(os.environ)
            try:
                os.environ["SHELLORA_CWD_FILE"] = cwd_file
                code, _ = runner.run_captured(f"mkdir -p {target} && cd {target}")
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(code, 0)
            self.assertEqual(Path(cwd_file).read_text().strip(), os.path.realpath(target))

    def test_exit_code_is_preserved(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = dict(os.environ)
            try:
                os.environ["SHELLORA_CWD_FILE"] = os.path.join(tmp, "cwd.txt")
                code, _ = runner.run_captured("false")
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(code, 1)

    def test_nothing_recorded_without_the_hook(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = dict(os.environ)
            try:
                os.environ.pop("SHELLORA_CWD_FILE", None)
                runner.run_captured("cd /tmp")
            finally:
                os.environ.clear()
                os.environ.update(old)
            self.assertEqual(os.listdir(tmp), [])


class HintTests(unittest.TestCase):
    def run_cd(self, installed):
        with tempfile.TemporaryDirectory() as tmp:
            if installed:
                shellhook.install(Path(tmp))
            env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"), HOME=tmp,
                       XDG_STATE_HOME=tmp, XDG_CONFIG_HOME=tmp)
            env.pop("SHELLORA_CWD_FILE", None)
            proc = subprocess.run([sys.executable, "-m", "shellora", "run", "cd /tmp && true"],
                                  capture_output=True, text=True, env=env, timeout=30)
            return proc.stdout + proc.stderr

    def test_hint_when_not_installed(self):
        self.assertIn("shellora init --install", self.run_cd(False))

    def test_hint_when_installed_but_not_active(self):
        out = self.run_cd(True)
        self.assertIn("source ~/.bashrc", out)
        self.assertNotIn("init --install", out)


class OfferTests(unittest.TestCase):
    """The consent prompt must never run without a terminal, and must respect the answer."""

    def setUp(self):
        from shellora import cli
        self.cli = cli
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = dict(os.environ)
        os.environ["HOME"] = self.tmp.name
        self.old = (cli._yes, cli.sys.stdin, cli.sys.stdout)

    def tearDown(self):
        self.cli._yes, self.cli.sys.stdin, self.cli.sys.stdout = self.old
        os.environ.clear()
        os.environ.update(self.old_env)
        self.tmp.cleanup()

    class FakeTTY:
        def isatty(self):
            return True

        def write(self, *_):
            return 0

        def flush(self):
            pass

    def test_no_prompt_without_a_terminal(self):
        self.cli._yes = lambda *a, **k: self.fail("must not prompt without a terminal")
        self.cli._offer_shell_integration()
        self.assertFalse(shellhook.is_installed(Path(self.tmp.name)))

    def test_yes_installs_and_no_does_not(self):
        self.cli.sys.stdin = self.cli.sys.stdout = self.FakeTTY()
        self.cli._yes = lambda *a, **k: False
        self.cli._offer_shell_integration()
        self.assertFalse(shellhook.is_installed(Path(self.tmp.name)))
        self.cli._yes = lambda *a, **k: True
        self.cli._offer_shell_integration()
        self.assertTrue(shellhook.is_installed(Path(self.tmp.name)))

    def test_no_second_prompt_once_installed(self):
        shellhook.install(Path(self.tmp.name))
        self.cli.sys.stdin = self.cli.sys.stdout = self.FakeTTY()
        self.cli._yes = lambda *a, **k: self.fail("already installed: must not ask again")
        self.cli._offer_shell_integration()


class InstallTests(unittest.TestCase):
    def test_install_is_idempotent_and_keeps_existing_content(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".bashrc").write_text("export FOO=1\n")
            shellhook.install(home)
            shellhook.install(home)
            text = (home / ".bashrc").read_text()
            self.assertEqual(text.count(shellhook.MARK_BEGIN), 1)
            self.assertIn("export FOO=1", text)
            self.assertIn("shellora()", text)

    def test_uninstall_removes_only_our_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            (home / ".bashrc").write_text("export FOO=1\nalias ll='ls -l'\n")
            shellhook.install(home)
            self.assertTrue(shellhook.is_installed(home))
            changed = shellhook.uninstall(home)
            self.assertEqual(changed, [home / ".bashrc"])
            text = (home / ".bashrc").read_text()
            self.assertNotIn("shellora", text)
            self.assertIn("export FOO=1", text)
            self.assertIn("alias ll=", text)
            self.assertFalse(shellhook.is_installed(home))
            self.assertEqual(shellhook.uninstall(home), [])          # nothing left to remove

    def test_is_installed(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            self.assertFalse(shellhook.is_installed(home))
            shellhook.install(home)
            self.assertTrue(shellhook.is_installed(home))

    def test_zshrc_only_if_it_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            shellhook.install(home)
            self.assertFalse((home / ".zshrc").exists())
            (home / ".zshrc").write_text("# zsh\n")
            shellhook.install(home)
            self.assertIn("shellora()", (home / ".zshrc").read_text())


class RealShellTests(unittest.TestCase):
    """Source the generated function in a real bash and check the directory really changes."""

    def test_cd_moves_the_real_shell(self):
        from http.server import BaseHTTPRequestHandler, HTTPServer
        import json

        holder = {}

        class H(BaseHTTPRequestHandler):
            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                body = json.dumps({"choices": [{"message": {"content": json.dumps(
                    {"command": f"mkdir -p {holder['dir']} && cd {holder['dir']}", "explanation": "x"})}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass

        server = HTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                holder["dir"] = os.path.join(tmp, "hd")
                shim_dir = os.path.join(tmp, "bin")
                os.makedirs(shim_dir)
                shim = os.path.join(shim_dir, "shellora")
                with open(shim, "w") as fh:
                    fh.write(f'#!/bin/sh\nexec "{sys.executable}" -m shellora "$@"\n')
                os.chmod(shim, 0o755)
                hook = os.path.join(tmp, "hook.sh")
                Path(hook).write_text(shellhook.FUNCTION + "\n")
                env = dict(os.environ, PYTHONPATH=os.path.join(ROOT, "src"),
                           PATH=shim_dir + os.pathsep + os.environ["PATH"],
                           XDG_CONFIG_HOME=tmp, XDG_STATE_HOME=tmp, HOME=tmp,
                           SHELLORA_BASE_URL=f"http://127.0.0.1:{server.server_address[1]}/v1",
                           SHELLORA_API_KEY="k", SHELLORA_MODEL="m")
                proc = subprocess.run(
                    ["bash", "-c", f'cd /tmp; . {hook}; shellora "make and enter hd"; pwd'],
                    input="y\n", capture_output=True, text=True, env=env, timeout=30)
                last = proc.stdout.strip().splitlines()[-1]   # the prompt text may share this line when stdin is piped
                self.assertTrue(last.endswith(os.path.realpath(holder["dir"])), last + proc.stderr)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
