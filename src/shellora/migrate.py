"""One-time move from the project's old name (shellmate) to shellora.

Keeps your profiles, keys, recent history and the optional shell integration, so
nobody has to set everything up again after the rename.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import List, Optional

from . import shellhook

LEGACY = "shellmate"
CURRENT = "shellora"


def migrate(home: Optional[Path] = None) -> List[str]:
    """Move old settings and the old shell block. Returns messages describing what changed."""
    home = home or Path.home()
    messages: List[str] = []

    for env, fallback, label in (
        ("XDG_CONFIG_HOME", ".config", "settings"),
        ("XDG_STATE_HOME", ".local/state", "history"),
    ):
        base = Path(os.environ.get(env) or home / fallback)
        old, new = base / LEGACY, base / CURRENT
        if old.is_dir() and not new.exists():
            try:
                shutil.move(str(old), str(new))
                messages.append(f"Moved your {label} from {old} to {new}")
            except OSError:
                continue

    begin, end = f"# >>> {LEGACY} >>>", f"# <<< {LEGACY} <<<"
    replaced = False
    for name in (".bashrc", ".zshrc"):
        rc = home / name
        try:
            text = rc.read_text(encoding="utf-8")
        except OSError:
            continue
        if begin in text and end in text:
            start = text.index(begin)
            stop = text.index(end) + len(end)
            head = text[:start].rstrip("\n")
            rest = text[stop:].lstrip("\n")
            try:
                rc.write_text(head + ("\n" if head.strip() else "") + rest, encoding="utf-8")
                replaced = True
            except OSError:
                continue
    if replaced:
        shellhook.install(home)
        messages.append("Updated the shell integration. Run: source ~/.bashrc  (and: unset -f shellmate)")
    return messages
