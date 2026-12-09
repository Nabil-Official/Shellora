"""Preview what a command would change, without running it.

This module only *looks* at the filesystem. The single subprocess it may start is
`find` with `-delete` swapped for `-print`, so nothing is ever modified.
A preview is best effort: when it cannot be sure, it says so instead of guessing.
"""

from __future__ import annotations

import glob
import os
import re
import stat
import subprocess
import time
from dataclasses import dataclass, field
from typing import List, Optional, Tuple

from . import safety

Row = Tuple[str, str]
Token = Tuple[str, bool]  # (text, was_quoted)

_MAX_ENTRIES = 20000
_BUDGET_SECONDS = 3.0
_WRAPPERS = {"sudo", "doas", "env", "nohup", "time", "command", "nice"}
_DESTRUCTIVE = {"rm", "mv", "chmod", "chown", "chgrp", "shred", "truncate", "dd"}
_FIND_UNSAFE = {"-exec", "-execdir", "-ok", "-okdir", "-fprint", "-fprint0", "-fprintf", "-fls"}


@dataclass
class Impact:
    rows: List[Row] = field(default_factory=list)
    deleted: int = 0  # files and folders a delete would remove


class _Ctx:
    def __init__(self, cwd: str):
        self.cwd = cwd
        self.deadline = time.monotonic() + _BUDGET_SECONDS
        self.incomplete = False

    def expired(self) -> bool:
        if time.monotonic() > self.deadline:
            self.incomplete = True
            return True
        return False


# ---------------------------------------------------------------- small helpers


def _human(n: int) -> str:
    size = float(n)
    for unit in ("B", "KB", "MB"):
        if size < 1024:
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _plural(n: int, word: str) -> str:
    return word if n == 1 else word + "s"


def _names(paths: List[str], limit: int = 5) -> str:
    names = [os.path.basename(p.rstrip("/")) or p for p in paths]
    text = ", ".join(names[:limit])
    return text + (f" (+{len(names) - limit} more)" if len(names) > limit else "")


def _tokenize(text: str) -> List[Token]:
    """Split a command segment into words, remembering which were quoted (quoted globs are not expanded)."""
    tokens: List[Token] = []
    buf: List[str] = []
    quote: Optional[str] = None
    quoted = False
    has = False
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < len(text) and text[i + 1] in '"\\$`':
                buf.append(text[i + 1])
                i += 1
            else:
                buf.append(ch)
        elif ch in "'\"":
            quote, quoted, has = ch, True, True
        elif ch == "\\" and i + 1 < len(text):
            buf.append(text[i + 1])
            quoted = has = True
            i += 1
        elif ch.isspace():
            if has or buf:
                tokens.append(("".join(buf), quoted))
            buf, quoted, has = [], False, False
        else:
            buf.append(ch)
            has = True
        i += 1
    if quote:
        raise ValueError("unbalanced quote")
    if has or buf:
        tokens.append(("".join(buf), quoted))
    return tokens


def _flags(tokens: List[Token]):
    """Return (short flag letters, long flags, positional tokens)."""
    shorts, longs, pos = set(), set(), []
    after = False
    for tok, q in tokens:
        if not after and not q and tok == "--":
            after = True
        elif not after and not q and tok.startswith("--"):
            longs.add(tok.split("=", 1)[0])
        elif not after and not q and tok.startswith("-") and len(tok) > 1 and not tok[1:].isdigit():
            shorts.update(tok[1:])
        else:
            pos.append((tok, q))
    return shorts, longs, pos


def _expand(token: str, quoted: bool, ctx: _Ctx) -> Tuple[List[str], Optional[str]]:
    """Turn a word into absolute paths, like the shell would. Returns (paths, reason_if_unsure)."""
    if "$(" in token or "`" in token:
        return [], "it builds its targets with a command substitution"
    t = token
    if not quoted and t.startswith("~"):
        t = os.path.expanduser(t)
    if "$" in t:
        t = os.path.expandvars(t)
        if "$" in t:
            return [], "it uses a variable that is not set"
    if not quoted and "{" in t and "," in t:
        return [], "it uses {a,b} brace patterns"
    full = t if os.path.isabs(t) else os.path.join(ctx.cwd, t)
    if not quoted and any(c in t for c in "*?["):
        return sorted(glob.glob(full)), None
    return [full], None


def _measure(path: str, recursive: bool, ctx: _Ctx) -> Tuple[int, int, int, bool]:
    """Return (files, folders, bytes, partial) for a path. Never follows symlinks."""
    try:
        st = os.lstat(path)
    except OSError:
        return 0, 0, 0, False
    if not stat.S_ISDIR(st.st_mode):
        return 1, 0, st.st_size, False
    if not recursive:
        return 0, 0, 0, False
    files, dirs, size, seen = 0, 1, 0, 0
    stack = [path]
    while stack:
        if ctx.expired():
            return files, dirs, size, True
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    seen += 1
                    if seen > _MAX_ENTRIES:
                        return files, dirs, size, True
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            dirs += 1
                            stack.append(entry.path)
                        else:
                            files += 1
                            size += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return files, dirs, size, False


def _existing(tokens: List[Token], ctx: _Ctx) -> Tuple[List[str], List[str]]:
    paths: List[str] = []
    problems: List[str] = []
    for tok, q in tokens:
        found, problem = _expand(tok, q, ctx)
        if problem:
            problems.append(problem)
        else:
            paths.extend(p for p in found if os.path.lexists(p))
    return paths, problems


# ---------------------------------------------------------------- per-command previews


def _rm(args: List[Token], ctx: _Ctx, out: Impact) -> None:
    shorts, longs, pos = _flags(args)
    recursive = bool(shorts & {"r", "R"}) or "--recursive" in longs
    paths, problems = _existing(pos, ctx)
    if problems:
        out.rows.append(("Impact", "Cannot preview: " + problems[0] + "."))
    if not paths:
        if not problems:
            out.rows.append(("Impact", "Nothing matches, so nothing would be deleted."))
        return
    files = dirs = size = 0
    partial = False
    skipped: List[str] = []
    for p in paths:
        if os.path.isdir(p) and not os.path.islink(p) and not recursive:
            skipped.append(os.path.basename(p))
            continue
        f, d, b, part = _measure(p, recursive, ctx)
        files, dirs, size, partial = files + f, dirs + d, size + b, partial or part
    if files or dirs:
        plus = "+" if partial else ""
        text = f"Deletes {files}{plus} {_plural(files, 'file')}"
        if dirs:
            text += f" and {dirs}{plus} {_plural(dirs, 'folder')}"
        out.rows.append(("Impact", text + f" ({_human(size)})."))
        out.rows.append(("", "e.g. " + _names(paths)))
        out.deleted += files + dirs
    if skipped:
        out.rows.append(("", "Skipped (folders need -r): " + ", ".join(skipped[:5])))


def _copy_move(cmd: str, args: List[Token], ctx: _Ctx, out: Impact) -> None:
    shorts, longs, pos = _flags(args)
    if len(pos) < 2:
        return
    noclobber = "n" in shorts or "--no-clobber" in longs
    dests, problem = _expand(pos[-1][0], pos[-1][1], ctx)
    if problem or len(dests) != 1:
        return
    dest = dests[0]
    srcs, problems = _existing(pos[:-1], ctx)
    if problems or not srcs:
        return
    conflicts: List[str] = []
    if os.path.isdir(dest):
        conflicts = [os.path.join(dest, os.path.basename(s.rstrip("/"))) for s in srcs]
        conflicts = [c for c in conflicts if os.path.lexists(c)]
    elif len(srcs) == 1 and os.path.lexists(dest):
        conflicts = [dest]
    verb = "Moves" if cmd == "mv" else "Copies"
    if conflicts and not noclobber:
        size = sum(os.lstat(c).st_size for c in conflicts if os.path.isfile(c))
        out.rows.append((
            "Impact",
            f"{verb} {len(srcs)} {_plural(len(srcs), 'item')} and OVERWRITES "
            f"{len(conflicts)} existing {_plural(len(conflicts), 'file')} ({_human(size)}).",
        ))
        out.rows.append(("", "e.g. " + _names(conflicts)))
    elif len(srcs) > 1:
        out.rows.append(("Impact", f"{verb} {len(srcs)} items into {dest}."))


def _redirects(tokens: List[Token], ctx: _Ctx, out: Impact) -> None:
    for i, (tok, q) in enumerate(tokens):
        if q:
            continue
        m = re.match(r"^(\d*|&)(>>?)(.*)$", tok)
        if not m or m.group(2) != ">":
            continue
        target = m.group(3) or (tokens[i + 1][0] if i + 1 < len(tokens) else "")
        if not target or target.startswith("&") or target.startswith("/dev/"):
            continue
        found, problem = _expand(target, False, ctx)
        if problem or len(found) != 1:
            continue
        path = found[0]
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            out.rows.append(("Impact", f"Overwrites {path} ({_human(os.path.getsize(path))}); its current content is lost."))


def _chmod(args: List[Token], ctx: _Ctx, out: Impact) -> None:
    shorts, longs, pos = _flags(args)
    if not ("R" in shorts or "--recursive" in longs) or len(pos) < 2:
        return
    files = dirs = 0
    partial = False
    paths, _problems = _existing(pos[1:], ctx)
    for p in paths:
        f, d, _b, part = _measure(p, True, ctx)
        files, dirs, partial = files + f, dirs + d, partial or part
    if files or dirs:
        plus = "+" if partial else ""
        out.rows.append((
            "Impact",
            f"Changes permissions or ownership on {files}{plus} {_plural(files, 'file')} "
            f"and {dirs}{plus} {_plural(dirs, 'folder')}.",
        ))


def _sed(args: List[Token], ctx: _Ctx, out: Impact) -> None:
    shorts, longs, pos = _flags(args)
    in_place = "i" in shorts or "--in-place" in longs or any(t.startswith("-i") for t, _ in args)
    if not in_place:
        return
    script_given = bool(shorts & {"e", "f"}) or "--expression" in longs or "--file" in longs
    candidates = pos if script_given else pos[1:]
    paths, _problems = _existing(candidates, ctx)
    files = [p for p in paths if os.path.isfile(p)]
    if files:
        backup = any(t.startswith("-i") and len(t) > 2 for t, _ in args) or any(l.startswith("--in-place") for l in longs)
        note = "" if backup else " No backup is kept."
        out.rows.append(("Impact", f"Edits {len(files)} {_plural(len(files), 'file')} in place: {_names(files)}.{note}"))


def _tee(args: List[Token], ctx: _Ctx, out: Impact) -> None:
    shorts, longs, pos = _flags(args)
    if "a" in shorts or "--append" in longs:
        return
    paths, _problems = _existing(pos, ctx)
    files = [p for p in paths if os.path.isfile(p) and os.path.getsize(p) > 0]
    if files:
        out.rows.append(("Impact", f"Overwrites {_names(files)}; the current content is lost."))


def _find(args: List[Token], ctx: _Ctx, out: Impact) -> None:
    words = [t for t, _q in args]
    for i, w in enumerate(words):
        if w in ("-exec", "-execdir", "-ok", "-okdir") and i + 1 < len(words):
            runner_cmd = os.path.basename(words[i + 1])
            if runner_cmd in _DESTRUCTIVE:
                out.rows.append((
                    "Impact",
                    f"Cannot preview: find will run `{runner_cmd}` on every match. "
                    "Run the same find without -exec first to see the list.",
                ))
                return
    if "-delete" not in words:
        return
    if any(w in _FIND_UNSAFE for w in words):
        out.rows.append(("Impact", "Cannot preview: this find also runs commands (-exec)."))
        return
    argv = ["find"]
    for tok, q in args:
        if tok == "-delete":
            argv.append("-print")
            continue
        if not q and tok.startswith("~"):
            tok = os.path.expanduser(tok)
        if not q and any(c in tok for c in "*?[") and not tok.startswith("-"):
            pass  # a glob handed to find itself (e.g. -name pattern) is correct as is
        argv.append(tok)
    try:
        proc = subprocess.run(argv, cwd=ctx.cwd, capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        out.rows.append(("Impact", "Cannot preview: find did not finish in time."))
        return
    found = [line for line in proc.stdout.splitlines() if line][: _MAX_ENTRIES]
    if not found:
        out.rows.append(("Impact", "find matches nothing, so nothing would be deleted."))
        return
    out.rows.append(("Impact", f"find -delete would remove {len(found)} {_plural(len(found), 'item')}."))
    out.rows.append(("", "e.g. " + _names(found)))
    out.deleted += len(found)


# ---------------------------------------------------------------- entry point


def preview(command: str, cwd: Optional[str] = None) -> Impact:
    """Describe what `command` would change. Never raises and never modifies anything."""
    out = Impact()
    ctx = _Ctx(cwd or os.getcwd())
    try:
        for _sep, text in safety.split_segments(command):
            if ctx.expired():
                break
            try:
                tokens = _tokenize(text)
            except ValueError:
                continue
            while tokens and (
                tokens[0][0] in _WRAPPERS or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0][0])
            ):
                tokens = tokens[1:]
            if not tokens:
                continue
            cmd = os.path.basename(tokens[0][0])
            args = tokens[1:]
            _redirects(tokens, ctx, out)
            if cmd == "cd":
                target = args[0] if args else ("~", False)
                found, problem = _expand(target[0], target[1], ctx)
                if not problem and found and os.path.isdir(found[0]):
                    ctx.cwd = os.path.realpath(found[0])
            elif cmd == "rm":
                _rm(args, ctx, out)
            elif cmd in ("mv", "cp"):
                _copy_move(cmd, args, ctx, out)
            elif cmd in ("chmod", "chown", "chgrp"):
                _chmod(args, ctx, out)
            elif cmd == "sed":
                _sed(args, ctx, out)
            elif cmd == "tee":
                _tee(args, ctx, out)
            elif cmd == "find":
                _find(args, ctx, out)
    except Exception:  # noqa: BLE001 - a preview must never break the tool
        return out
    if ctx.incomplete:
        out.rows.append(("", "(The preview stopped early because the folder is very large.)"))
    return out
