"""Run an approved command and keep the end of its output. Commands are passed as arguments, never interpolated."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from typing import List, Tuple, Union

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
_KEEP = 8000  # characters of output kept in memory


def _shell() -> str:
    return shutil.which("bash") or shutil.which("sh") or "/bin/sh"


def _argv(command: Union[str, List[str]]) -> List[str]:
    if not isinstance(command, str):
        return list(command)
    if os.environ.get("SHELLORA_CWD_FILE"):
        # Shell integration is active: record the final directory so the parent shell can `cd` there.
        command += '\n__sm_rc=$?; pwd -P > "$SHELLORA_CWD_FILE" 2>/dev/null; exit $__sm_rc'
    return [_shell(), "-c", command]


def _exit_code(status: int) -> int:
    if os.WIFEXITED(status):
        return os.WEXITSTATUS(status)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return 1


def _clean(chunks: List[bytes]) -> str:
    text = b"".join(chunks).decode("utf-8", "replace")
    text = _ANSI.sub("", text).replace("\r\n", "\n").replace("\r", "\n")
    return text[-_KEEP:]


def run(command: Union[str, List[str]]) -> int:
    """Run a command and return its exit code (output is not captured)."""
    try:
        return subprocess.call(_argv(command))
    except KeyboardInterrupt:
        return 130
    except OSError as exc:
        print(f"Could not start the command: {exc}")
        return 127


def run_captured(command: Union[str, List[str]]) -> Tuple[int, str]:
    """Run a command, show its output live, and return (exit_code, output_tail)."""
    argv = _argv(command)
    chunks: List[bytes] = []

    # On a real terminal use a pty so colors, progress bars and prompts keep working.
    if sys.stdin.isatty() and sys.stdout.isatty():
        try:
            import pty

            def read(fd: int) -> bytes:
                data = os.read(fd, 4096)
                chunks.append(data)
                return data

            status = pty.spawn(argv, read)
            return _exit_code(status), _clean(chunks)
        except KeyboardInterrupt:
            return 130, _clean(chunks)
        except (ImportError, OSError, ValueError):
            chunks.clear()  # fall through to the pipe method

    try:
        with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
            assert proc.stdout is not None
            try:
                for line in iter(proc.stdout.readline, b""):
                    chunks.append(line)
                    sys.stdout.buffer.write(line)
                    sys.stdout.buffer.flush()
                code = proc.wait()
            except KeyboardInterrupt:
                proc.terminate()
                code = 130
    except OSError as exc:
        print(f"Could not start the command: {exc}")
        return 127, str(exc)
    return code, _clean(chunks)
