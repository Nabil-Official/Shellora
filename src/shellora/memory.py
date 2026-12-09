"""Short-term conversation memory, so follow-ups like "now zip that" work.

Only the last few turns from the last half hour are kept, in the local state
folder (owner-only permissions). They are shown to the model as context, with
secrets masked, and only when the new request refers back to them.
"""

from __future__ import annotations

import json
import os
import time
from typing import Dict, List, Optional

from . import privacy
from .state import state_dir

TTL_SECONDS = 30 * 60
MAX_TURNS = 6
_FIELD = 240


def enabled() -> bool:
    return not os.environ.get("SHELLORA_NO_MEMORY")


def _file():
    return state_dir() / "conversation.json"


def _clip(value: object, limit: int = _FIELD) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def load_turns(now: Optional[float] = None) -> List[Dict[str, object]]:
    now = time.time() if now is None else now
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    turns = []
    for item in data:
        try:
            if isinstance(item, dict) and now - float(item.get("time", 0)) <= TTL_SECONDS:
                turns.append(item)
        except (TypeError, ValueError):
            continue
    return turns[-MAX_TURNS:]


def add_turn(
    request: Optional[str],
    command: str,
    explanation: str = "",
    ran: bool = False,
    exit_code: Optional[int] = None,
    now: Optional[float] = None,
) -> None:
    """Remember one exchange. Best effort: it must never break a command."""
    now = time.time() if now is None else now
    turns = load_turns(now)
    turns.append({
        "request": _clip(request) if request else None,
        "command": _clip(command),
        "explanation": _clip(explanation, 160),
        "ran": bool(ran),
        "exit_code": exit_code,
        "time": now,
    })
    try:
        directory = state_dir()
        directory.mkdir(parents=True, exist_ok=True)
        _file().write_text(json.dumps(turns[-MAX_TURNS:]), encoding="utf-8")
        os.chmod(directory, 0o700)
        os.chmod(_file(), 0o600)
    except OSError:
        pass


def clear() -> bool:
    """Forget everything. Returns True if there was something to forget."""
    try:
        _file().unlink()
        return True
    except OSError:
        return False


def outcome(turn: Dict[str, object]) -> str:
    if not turn.get("command"):
        return "no command suggested"
    if not turn.get("ran"):
        return "shown but not run"
    code = turn.get("exit_code")
    return "ran, exit 0" if code in (0, None) else f"ran, failed with exit {code}"


def ago(turn: Dict[str, object], now: Optional[float] = None) -> str:
    now = time.time() if now is None else now
    seconds = max(0, int(now - float(turn.get("time", now))))
    if seconds < 60:
        return "just now"
    return f"{seconds // 60} min ago"


def render_for_prompt(turns: List[Dict[str, object]]) -> str:
    """Text added to the system prompt. Secrets are masked."""
    if not turns:
        return ""
    lines = [
        "",
        "Recent activity in this terminal, oldest first. Use it only when the new request refers back "
        'to it ("that", "it", "again", "the same folder"). Otherwise ignore it.',
    ]
    for i, turn in enumerate(turns, 1):
        who = (
            f'User asked: "{privacy.redact(str(turn["request"]))}"'
            if turn.get("request")
            else "User ran a command directly"
        )
        if turn.get("command"):
            what = f"command: `{privacy.redact(str(turn['command']))}`"
        else:
            what = f"you replied: {privacy.redact(str(turn.get('explanation') or ''))}"
        lines.append(f"{i}. {who} -> {what} ({outcome(turn)})")
    return "\n".join(lines)
