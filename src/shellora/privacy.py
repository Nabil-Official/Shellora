"""Mask obvious secrets before text is sent to an AI provider."""

from __future__ import annotations

import re
from typing import List, Tuple

_MASK = "[REDACTED]"

_PATTERNS: List[Tuple["re.Pattern[str]", str]] = [
    # well-known token shapes
    (re.compile(r"\b(?:sk|gsk|ghp|gho|ghs|ghu|xox[abprs])[-_][A-Za-z0-9_\-]{16,}"), _MASK),
    (re.compile(r"\bAIza[0-9A-Za-z_\-]{20,}"), _MASK),
    (re.compile(r"\bAKIA[0-9A-Z]{12,}"), _MASK),
    # Authorization headers
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._\-]{16,}"), r"\1 " + _MASK),
    # key=value style secrets
    (re.compile(r"(?i)\b(password|passwd|pwd|token|secret|api[_-]?key|access[_-]?key)\b(\s*[=:]\s*)\S+"),
     r"\1\2" + _MASK),
    # credentials inside URLs
    (re.compile(r"(?i)(https?://)[^/\s:@]+:[^/\s@]+@"), r"\1" + _MASK + "@"),
]


def redact(text: str) -> str:
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def tail(text: str, limit: int = 4000) -> str:
    """Keep only the last `limit` characters (errors are usually at the end)."""
    return text if len(text) <= limit else "..." + text[-limit:]
