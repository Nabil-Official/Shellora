"""Rule-based risk analysis for shell commands.

This is a *guard rail*, not a sandbox. It catches common destructive patterns
before a command is run, and it always works together with an explicit
confirmation prompt. It cannot prove a command is safe.
"""

from __future__ import annotations

import os
import re
import shlex
from dataclasses import dataclass, field
from typing import List, Optional, Set, Tuple

SAFE, CAUTION, DANGER = "safe", "caution", "danger"
_ORDER = {SAFE: 0, CAUTION: 1, DANGER: 2}


@dataclass
class Risk:
    items: List[Tuple[str, str]] = field(default_factory=list)

    @property
    def level(self) -> str:
        level = SAFE
        for lvl, _ in self.items:
            if _ORDER[lvl] > _ORDER[level]:
                level = lvl
        return level

    @property
    def reasons(self) -> List[str]:
        return [reason for _, reason in self.items]

    def add(self, level: str, reason: str) -> None:
        if (level, reason) not in self.items:
            self.items.append((level, reason))

    def merge(self, other: "Risk") -> None:
        for level, reason in other.items:
            self.add(level, reason)


# Locations where a recursive delete / chmod would be a disaster.
_PROTECTED = {
    "/", "/*", "~", "~/*", "$HOME", "${HOME}", "$HOME/*", "*", ".", "..", "./*",
    "/data", "/data/*", "/data/data", "/data/data/*", "/data/data/com.termux",
    "/data/data/com.termux/files", "/data/data/com.termux/files/home",
    "/data/data/com.termux/files/usr", "$PREFIX", "$PREFIX/*",
    "/sdcard", "/sdcard/*", "/storage", "/storage/emulated/0",
    "/system", "/usr", "/bin", "/etc", "/home", "/root",
}

_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "command", "exec", "nice", "timeout", "xargs"}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
_DOWNLOADERS = {"curl", "wget", "fetch", "base64", "nc", "ncat", "netcat"}


def _is_protected(target: str) -> bool:
    t = target if target == "/" else target.rstrip("/")
    return t in _PROTECTED


def _flags(args: List[str]):
    """Split args into (short flag letters, long flags, positional args)."""
    shorts: Set[str] = set()
    longs: Set[str] = set()
    pos: List[str] = []
    for a in args:
        if a == "--":
            continue
        if a.startswith("--"):
            longs.add(a.split("=", 1)[0])
        elif a.startswith("-") and len(a) > 1 and not a[1:].isdigit():
            shorts.update(a[1:])
        else:
            pos.append(a)
    return shorts, longs, pos


def _split(command: str) -> List[Tuple[str, str]]:
    """Split on unquoted ; | && || & and newlines. Returns (separator_before, text)."""
    segs: List[Tuple[str, str]] = []
    buf: List[str] = []
    quote: Optional[str] = None
    sep = ""
    i = 0
    n = len(command)
    while i < n:
        ch = command[i]
        nxt = command[i + 1] if i + 1 < n else ""
        prev = command[i - 1] if i else ""
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and nxt:
                buf.append(nxt)
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "\\" and nxt:
            buf.append(ch)
            buf.append(nxt)
            i += 1
        elif ch in ";\n":
            segs.append((sep, "".join(buf)))
            buf, sep = [], ch
        elif ch == "|":
            segs.append((sep, "".join(buf)))
            buf = []
            if nxt == "|":
                sep = "||"
                i += 1
            else:
                sep = "|"
        elif ch == "&":
            if prev == ">" or nxt == ">":  # 2>&1, &>file
                buf.append(ch)
            else:
                segs.append((sep, "".join(buf)))
                buf = []
                if nxt == "&":
                    sep = "&&"
                    i += 1
                else:
                    sep = "&"
        else:
            buf.append(ch)
        i += 1
    segs.append((sep, "".join(buf)))
    return [(s, t.strip()) for s, t in segs if t.strip()]


def split_segments(command: str) -> List[Tuple[str, str]]:
    """Public wrapper: split a command line on unquoted ; | && || & and newlines."""
    return _split(command)


def _strip_wrappers(tokens: List[str], risk: Risk) -> List[str]:
    while tokens:
        tok = tokens[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok):  # VAR=value prefix
            tokens = tokens[1:]
            continue
        if tok in _WRAPPERS:
            if tok in ("sudo", "doas"):
                risk.add(CAUTION, "runs with elevated privileges")
            tokens = tokens[1:]
            while tokens and (tokens[0].startswith("-") or tokens[0].isdigit()):
                tokens = tokens[1:]
            continue
        break
    return tokens


def _check_redirects(tokens: List[str], risk: Risk) -> None:
    for i, tok in enumerate(tokens):
        m = re.match(r"^(\d*|&)(>>?)(.*)$", tok)
        if not m:
            continue
        op = m.group(2)
        target = m.group(3) or (tokens[i + 1] if i + 1 < len(tokens) else "")
        if target.startswith("&") or target in ("/dev/null", "/dev/stdout", "/dev/stderr", "/dev/tty"):
            continue
        if re.match(r"^/dev/(sd|nvme|mmcblk|block|mem|kmem|vd|loop|dm-)", target):
            risk.add(DANGER, "writes directly to a disk or memory device")
        elif op == ">":
            risk.add(CAUTION, "overwrites a file with '>'")


def _analyze_segment(sep: str, text: str, prev_cmd: Optional[str], risk: Risk) -> Optional[str]:
    try:
        tokens = shlex.split(text)
    except ValueError:
        risk.add(CAUTION, "could not fully parse the command")
        return None
    tokens = _strip_wrappers(tokens, risk)
    _check_redirects(tokens, risk)
    if not tokens:
        return None

    cmd = os.path.basename(tokens[0])
    args = tokens[1:]
    shorts, longs, pos = _flags(args)

    if cmd == "rm":
        recursive = bool(shorts & {"r", "R"}) or "--recursive" in longs
        if "--no-preserve-root" in longs:
            risk.add(DANGER, "disables the safety check for deleting '/'")
        if recursive and any(_is_protected(p) for p in pos):
            risk.add(DANGER, "recursively deletes a protected or top-level location")
        elif recursive:
            risk.add(CAUTION, "recursively deletes files and folders")
        else:
            risk.add(CAUTION, "deletes files")
    elif cmd == "dd":
        if any(p.startswith("of=/dev/") and p != "of=/dev/null" for p in pos):
            risk.add(DANGER, "writes raw data to a device")
        else:
            risk.add(CAUTION, "low-level copy tool")
    elif cmd.startswith("mkfs") or cmd in ("wipefs", "mkswap"):
        risk.add(DANGER, "formats or wipes a disk or partition")
    elif cmd in ("fdisk", "parted", "sfdisk", "shred", "truncate"):
        risk.add(CAUTION, "can destroy data on disks or files")
    elif cmd in ("chmod", "chown", "chgrp"):
        recursive = bool(shorts & {"R"}) or "--recursive" in longs
        if recursive and any(_is_protected(p) for p in pos):
            risk.add(DANGER, "changes permissions recursively on a protected location")
        elif recursive:
            risk.add(CAUTION, "changes permissions or ownership recursively")
        else:
            risk.add(CAUTION, "changes permissions or ownership")
    elif cmd == "mv":
        if any(p == "/dev/null" for p in pos):
            risk.add(DANGER, "moves data into /dev/null")
        else:
            risk.add(CAUTION, "moves or overwrites files")
    elif cmd in ("kill", "killall", "pkill"):
        if "-1" in pos:
            risk.add(DANGER, "signals every process")
        else:
            risk.add(CAUTION, "stops running processes")
    elif cmd in ("shutdown", "reboot", "poweroff", "halt"):
        risk.add(CAUTION, "shuts down or restarts the device")
    elif cmd in _SHELLS:
        if sep == "|" and prev_cmd in _DOWNLOADERS:
            risk.add(DANGER, "pipes downloaded content straight into a shell")
        elif "c" in shorts:
            risk.add(CAUTION, "runs nested shell code")
    elif cmd == "eval":
        risk.add(CAUTION, "eval runs dynamically built code")
    elif cmd == "wget":
        risk.add(CAUTION, "downloads files from the internet")
    elif cmd == "curl":
        if shorts & {"o", "O", "J"} or longs & {"--output", "--remote-name"}:
            risk.add(CAUTION, "downloads files from the internet")
        if shorts & {"d", "F", "T"} or longs & {"--data", "--upload-file", "--form"}:
            risk.add(CAUTION, "sends data to a server")
    elif cmd in ("pkg", "apt", "apt-get", "dpkg"):
        sub = pos[0] if pos else ""
        if sub in ("install", "reinstall", "upgrade", "full-upgrade", "add", "-i") or "i" in shorts and cmd == "dpkg":
            risk.add(CAUTION, "installs or updates packages")
        elif sub in ("remove", "uninstall", "purge", "autoremove"):
            risk.add(CAUTION, "removes packages")
    elif cmd in ("pip", "pip3", "npm", "yarn", "pnpm", "gem", "cargo"):
        sub = pos[0] if pos else ""
        if sub in ("install", "add", "i", "update", "upgrade"):
            risk.add(CAUTION, "installs or updates packages")
        elif sub in ("uninstall", "remove", "rm"):
            risk.add(CAUTION, "removes packages")
    elif cmd == "git":
        sub = pos[0] if pos else ""
        if sub == "reset" and "--hard" in longs:
            risk.add(CAUTION, "discards uncommitted changes")
        elif sub == "clean" and "f" in shorts:
            risk.add(CAUTION, "permanently deletes untracked files")
        elif sub == "push" and ("f" in shorts or longs & {"--force", "--force-with-lease"}):
            risk.add(CAUTION, "force-pushes and can overwrite remote history")
    elif cmd == "find":
        if any(a in ("-delete", "-exec", "-execdir") for a in args):
            risk.add(CAUTION, "find will delete files or run commands on them")
    elif cmd == "sed":
        if "i" in shorts or "--in-place" in longs:
            risk.add(CAUTION, "edits files in place")
    elif cmd == "tee":
        if "a" not in shorts:
            risk.add(CAUTION, "overwrites a file")
    elif cmd == "crontab":
        if "r" in shorts:
            risk.add(CAUTION, "removes all scheduled jobs")
    elif cmd in ("nc", "ncat", "netcat"):
        if "e" in shorts or "--exec" in longs:
            risk.add(DANGER, "can hand a shell to a remote machine")
        else:
            risk.add(CAUTION, "opens a raw network connection")
    elif cmd in ("ssh", "scp", "sftp", "rsync"):
        risk.add(CAUTION, "connects to a remote machine")
    elif cmd in ("mount", "umount", "su"):
        risk.add(CAUTION, "changes mounts or switches user")
    elif cmd in ("termux-sms-send", "termux-telephony-call"):
        risk.add(CAUTION, "sends an SMS or places a call")
    elif cmd in ("termux-camera-photo", "termux-microphone-record", "termux-location"):
        risk.add(CAUTION, "uses a private phone sensor")

    return cmd


def analyze(command: str, _depth: int = 0) -> Risk:
    """Return a Risk for the given shell command string."""
    risk = Risk()
    cmd = (command or "").strip()
    if not cmd:
        return risk
    if "\n" in cmd:
        risk.add(CAUTION, "multi-line command")
    if re.search(r":\s*\(\s*\)\s*\{", cmd):
        risk.add(DANGER, "looks like a fork bomb")
    if _depth < 2:
        for m in re.finditer(r"\$\(([^()]*)\)|`([^`]*)`", cmd):
            inner = m.group(1) or m.group(2) or ""
            risk.add(CAUTION, "runs a command inside the command")
            risk.merge(analyze(inner, _depth + 1))
    prev: Optional[str] = None
    for sep, text in _split(cmd):
        prev = _analyze_segment(sep, text, prev, risk)
    return risk
