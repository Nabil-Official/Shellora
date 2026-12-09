"""Remember the last command Shellora ran, so `shellora fix` can help with it."""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Dict, Optional


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "shellora"


def _file() -> Path:
    return state_dir() / "last_run.json"


def save_last_run(command: str, exit_code: int, output: str) -> None:
    directory = state_dir()
    try:
        directory.mkdir(parents=True, exist_ok=True)
        data = {"command": command, "exit_code": exit_code, "output": output, "time": int(time.time())}
        _file().write_text(json.dumps(data), encoding="utf-8")
        os.chmod(directory, 0o700)
        os.chmod(_file(), 0o600)
    except OSError:
        pass  # remembering is best effort and must never break a command


def load_last_run() -> Optional[Dict[str, object]]:
    try:
        data = json.loads(_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if isinstance(data, dict) and "command" in data and "exit_code" in data:
        return data
    return None


def _cooldown_file() -> Path:
    return state_dir() / "cooldown.json"


def _read_cooldowns() -> Dict[str, float]:
    try:
        data = json.loads(_cooldown_file().read_text(encoding="utf-8"))
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError):
        return {}


def mark_cooldown(name: str, seconds: int) -> None:
    """Remember that a profile is temporarily unavailable (rate limit, outage)."""
    now = time.time()
    data = {k: v for k, v in _read_cooldowns().items() if v > now}
    data[name] = now + seconds
    try:
        state_dir().mkdir(parents=True, exist_ok=True)
        _cooldown_file().write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def cooldown_left(name: str) -> int:
    left = _read_cooldowns().get(name, 0) - time.time()
    return int(left) + 1 if left > 0 else 0


def in_cooldown(name: str) -> bool:
    return cooldown_left(name) > 0
