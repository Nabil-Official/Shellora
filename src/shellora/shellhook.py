"""Optional shell integration so that `cd` inside a Shellora command moves your real terminal.

A program can never change the working directory of the shell that started it.
Instead, Shellora writes the final directory to a temporary file, and this small
shell function reads that file after Shellora exits and runs `cd` for you.
"""

from __future__ import annotations

from pathlib import Path
from typing import List

MARK_BEGIN = "# >>> shellora >>>"
MARK_END = "# <<< shellora <<<"

FUNCTION = r'''shellora() {
  local _sm_file _sm_rc _sm_dir
  _sm_file="$(mktemp)" || { command shellora "$@"; return $?; }
  SHELLORA_CWD_FILE="$_sm_file" command shellora "$@"
  _sm_rc=$?
  if [ -s "$_sm_file" ]; then
    _sm_dir="$(cat "$_sm_file")"
    if [ -d "$_sm_dir" ] && [ "$_sm_dir" != "$PWD" ]; then
      cd "$_sm_dir" || true
    fi
  fi
  rm -f "$_sm_file"
  return $_sm_rc
}'''


COMPLETION = (
    '[ -n "$BASH_VERSION" ] && complete -W '
    '"setup profile use fallback models config doctor explain fix run init help forget recent" shellora'
)


def block() -> str:
    return f"{MARK_BEGIN}\n{FUNCTION}\n{COMPLETION}\n{MARK_END}\n"


def _replace_or_append(text: str) -> str:
    new = block()
    if MARK_BEGIN in text and MARK_END in text:
        start = text.index(MARK_BEGIN)
        end = text.index(MARK_END) + len(MARK_END)
        tail = text[end:].lstrip("\n")
        return text[:start] + new + (("\n" + tail) if tail else "")
    sep = "" if (not text or text.endswith("\n")) else "\n"
    return text + sep + ("\n" if text else "") + new


def install(home: Path) -> List[Path]:
    """Add (or refresh) the function in ~/.bashrc and, if present, ~/.zshrc."""
    changed: List[Path] = []
    targets = [home / ".bashrc"]
    if (home / ".zshrc").exists():
        targets.append(home / ".zshrc")
    for rc in targets:
        try:
            text = rc.read_text(encoding="utf-8") if rc.exists() else ""
            rc.write_text(_replace_or_append(text), encoding="utf-8")
            changed.append(rc)
        except OSError:
            continue
    return changed


def is_installed(home: Path) -> bool:
    """True if the integration block is present in ~/.bashrc or ~/.zshrc."""
    for name in (".bashrc", ".zshrc"):
        try:
            if MARK_BEGIN in (home / name).read_text(encoding="utf-8"):
                return True
        except OSError:
            continue
    return False


def uninstall(home: Path) -> List[Path]:
    """Remove the integration block from ~/.bashrc and ~/.zshrc. Other content is left untouched."""
    changed: List[Path] = []
    for name in (".bashrc", ".zshrc"):
        rc = home / name
        try:
            text = rc.read_text(encoding="utf-8")
        except OSError:
            continue
        if MARK_BEGIN not in text or MARK_END not in text:
            continue
        start = text.index(MARK_BEGIN)
        end = text.index(MARK_END) + len(MARK_END)
        remainder = text[:start].rstrip("\n") + ("\n" if text[:start].strip() else "") + text[end:].lstrip("\n")
        try:
            rc.write_text(remainder, encoding="utf-8")
            changed.append(rc)
        except OSError:
            continue
    return changed
