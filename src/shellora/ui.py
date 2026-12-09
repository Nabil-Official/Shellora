"""Tiny terminal UI helpers. No third-party dependencies."""

from __future__ import annotations

import itertools
import os
import shutil
import subprocess
import sys
import textwrap
import threading
import time
from contextlib import contextmanager
from typing import Callable, List, Optional, Tuple


def _color_enabled() -> bool:
    return (
        sys.stdout.isatty()
        and "NO_COLOR" not in os.environ
        and os.environ.get("TERM") != "dumb"
    )


COLOR = _color_enabled()


def _c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if COLOR else text


def bold(t: str) -> str:
    return _c("1", t)


def dim(t: str) -> str:
    return _c("2", t)


def red(t: str) -> str:
    return _c("1;31", t)


def green(t: str) -> str:
    return _c("1;32", t)


def yellow(t: str) -> str:
    return _c("1;33", t)


def cyan(t: str) -> str:
    return _c("1;36", t)


def magenta(t: str) -> str:
    return _c("1;35", t)


def info(msg: str) -> None:
    print(f" {cyan('●')} {msg}")


def ok(msg: str) -> None:
    print(f" {green('✔')} {msg}")


def warn(msg: str) -> None:
    print(f" {yellow('!')} {msg}", file=sys.stderr)


def error(msg: str) -> None:
    print(f" {red('✘')} {msg}", file=sys.stderr)


_BADGES = {
    "safe": ("SAFE", green),
    "caution": ("CAUTION", yellow),
    "danger": ("DANGER", red),
}


def badge(level: str) -> str:
    label, color = _BADGES[level]
    return color(f"[{label}]")


Row = Tuple[str, str, Optional[Callable[[str], str]]]


def box(title: str, rows: List[Row]) -> None:
    """Print a rounded box. Each row is (label, text, color_function)."""
    cols = shutil.get_terminal_size((60, 20)).columns
    width = max(34, min(cols - 2, 76))
    label_w = 10
    print(dim("╭─ ") + magenta(title) + " " + dim("─" * max(2, width - len(title) - 4)))
    for label, text, style in rows:
        lines = textwrap.wrap(text, max(10, width - label_w - 4), break_long_words=True) or [""]
        for i, line in enumerate(lines):
            shown = label if len(label) < label_w else label[: label_w - 2] + "…"
            lab = (shown if i == 0 else "").ljust(label_w)
            body = style(line) if style else line
            print(dim("│ ") + dim(lab) + body)
    print(dim("╰" + "─" * (width - 1)))


@contextmanager
def spinner(message: str):
    """Show a spinner on stderr while the body runs (only on a real terminal)."""
    if not sys.stderr.isatty():
        yield
        return
    stop = threading.Event()

    def run() -> None:
        for ch in itertools.cycle("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"):
            if stop.is_set():
                break
            sys.stderr.write(f"\r {cyan(ch)} {message}")
            sys.stderr.flush()
            time.sleep(0.08)
        sys.stderr.write("\r\033[K")
        sys.stderr.flush()

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    try:
        yield
    finally:
        stop.set()
        thread.join()


_LOGO_LETTERS = {
    "S": ("╔═╗", "╚═╗", "╚═╝"),
    "H": ("╦ ╦", "╠═╣", "╩ ╩"),
    "E": ("╔═╗", "║╣ ", "╚═╝"),
    "L": ("╦  ", "║  ", "╩═╝"),
    "M": ("╔╦╗", "║║║", "╩ ╩"),
    "A": ("╔═╗", "╠═╣", "╩ ╩"),
    "O": ("╔═╗", "║ ║", "╚═╝"),
    "R": ("╦═╗", "╠╦╝", "╩╚═"),
    "T": ("╔╦╗", " ║ ", " ╩ "),
}


def logo_rows(word: str = "SHELLORA") -> List[str]:
    return ["".join(_LOGO_LETTERS[c][row] for c in word) for row in range(3)]


def _gradient(text: str) -> str:
    """Pink -> purple -> cyan, left to right (plain text when colors are off)."""
    if not COLOR:
        return text
    n = max(len(text) - 1, 1)
    out = []
    for i, ch in enumerate(text):
        p = i / n
        if p < 0.5:
            q = p * 2
            r, g, b = int(255 - 133 * q), int(95 - 3 * q), int(158 + 97 * q)
        else:
            q = (p - 0.5) * 2
            r, g, b = int(122 - 122 * q), int(92 + 137 * q), 255
        out.append(f"\033[38;2;{r};{g};{b}m{ch}")
    return "".join(out) + "\033[0m"


def clear_screen() -> None:
    """Clear the terminal completely, including scrollback. Does nothing when output is not a terminal.

    On the real terminal this runs the system `clear` command, which sends exactly what that
    terminal needs (Termux keeps old lines when only ESC[2J is sent). Otherwise it writes the
    standard escape sequence.
    """
    if not sys.stdout.isatty() or os.environ.get("SHELLORA_NO_CLEAR"):
        return
    sys.stdout.flush()
    exe = shutil.which("clear")
    if exe and sys.stdout is sys.__stdout__:
        try:
            subprocess.run([exe], check=False)
            return
        except OSError:
            pass
    sys.stdout.write("\033[H\033[2J\033[3J")
    sys.stdout.flush()


def logo(version: str, clear: bool = True) -> None:
    """Clear the screen (on a real terminal) and show the SHELLORA logo."""
    if clear:
        clear_screen()
    print()
    for row in logo_rows():
        print("  " + _gradient(row))
    print(f"  {dim('ask in plain language, run safely')} {dim('• v' + version)}")
    print(f"  {dim('Created by')} {bold('Nabil Rahman')}\n")


def banner(version: str) -> None:
    print(
        f"\n {magenta('Shellora')} {dim('v' + version)}  "
        f"{dim('• ask in plain language, run safely')}\n"
        f" {dim('Created by')} {bold('Nabil Rahman')}\n"
    )
