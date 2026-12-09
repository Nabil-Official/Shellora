
from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from . import __version__, config


class LLMError(RuntimeError):
    """Raised for network or API errors. Never contains the API key."""

    def __init__(self, message: str, status: Optional[int] = None, detail: str = "", quota: bool = False):
        super().__init__(message)
        self.status = status
        self.detail = detail
        self.quota = quota  # True when the account has no credits or quota left (not a short rate limit)


class ParseError(ValueError):
    """Raised when the model reply cannot be turned into a command."""


@dataclass
class Reply:
    command: str
    explanation: str


_HINTS = {
    401: "The API key was rejected. Check that it belongs to the provider in your base URL (see `shellora config`), then run `shellora setup`.",
    403: "Access was denied. Check your key and account permissions.",
    404: "Endpoint or model not found. The model name may be outdated: run `shellora models` to list what your provider offers, then `shellora setup`.",
    429: "Rate limit reached. Wait a bit, or switch provider with `shellora setup`.",
}


def short_reason(exc: "LLMError") -> str:
    """A few words describing why a request failed (used when switching profiles)."""
    status = exc.status
    if status == 429 and exc.quota:
        return "no credits or quota left"
    if status == 429:
        return "rate limit reached"
    if status in (401, 403):
        return "the key was rejected"
    if status == 404:
        return "model or endpoint not found"
    if status is not None and status >= 500:
        return "the provider is having problems"
    if status is not None:
        return f"request failed (HTTP {status})"
    return (str(exc).splitlines() or ["no connection"])[0][:70]


def _error_message(raw: str) -> str:
    """Extract a short human-readable message from a provider error body."""
    try:
        data = json.loads(raw)
        if isinstance(data, list) and data:
            data = data[0]
        err = data.get("error", data) if isinstance(data, dict) else data
        if isinstance(err, dict):
            return str(err.get("message") or "")[:300]
        return str(err)[:300]
    except (ValueError, AttributeError, TypeError):
        return raw.strip()[:300]


def _headers(cfg: Dict[str, object]) -> Dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": f"shellora/{__version__}",
    }
    key = str(cfg.get("api_key") or "")
    if key:
        headers["Authorization"] = "Bearer " + key
    return headers


def _send(req: urllib.request.Request, cfg: Dict[str, object], timeout: int) -> bytes:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(1_000_000)
    except urllib.error.HTTPError as exc:
        try:
            detail = _error_message(exc.read(4000).decode("utf-8", "replace"))
        except Exception:  # noqa: BLE001 - never fail while reporting a failure
            detail = ""
        quota = exc.code == 429 and bool(re.search(r"credit|quota|billing|balance|insufficient", detail, re.I))
        hint = _HINTS.get(exc.code)
        if quota:
            hint = ("Your account has no credits or quota left. Add credits at your provider, "
                    "or use another profile (`shellora setup`).")
        if not hint and exc.code >= 500:
            hint = "The provider is having problems. Try again in a moment."
        msg = f"HTTP {exc.code}. {hint or 'Request failed.'}"
        if detail and exc.code not in (401, 403):   # 401/403 text may echo parts of the key
            msg += f"\n   Provider says: {detail[:200]}"
        raise LLMError(msg, status=exc.code, detail=detail, quota=quota) from None
    except urllib.error.URLError as exc:
        reason = exc.reason
        msg = f"Network error: {reason}"
        if isinstance(reason, ConnectionRefusedError):
            if config.is_local(str(cfg["base_url"])):
                msg += (
                    "\n   Nothing is listening at that address. If you use Ollama, "
                    "start the server in another session with: ollama serve"
                )
            else:
                msg += "\n   The server refused the connection. Check the base URL (shellora setup)."
        raise LLMError(msg) from None
    except TimeoutError:
        raise LLMError("The request timed out.") from None


def chat(cfg: Dict[str, object], messages: List[Dict[str, str]], timeout: int = 60) -> str:
    url = str(cfg["base_url"]).rstrip("/") + "/chat/completions"
    payload: Dict[str, object] = {"model": cfg["model"], "messages": messages, "temperature": 0.2}
    try:
        raw = _post(url, payload, cfg, timeout)
    except LLMError as exc:
        # Some newer models only accept their default temperature: retry without it.
        if exc.status == 400 and "temperature" in exc.detail.lower():
            payload.pop("temperature")
            raw = _post(url, payload, cfg, timeout)
        else:
            raise
    try:
        data = json.loads(raw.decode("utf-8"))
        content = data["choices"][0]["message"]["content"]
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("Unexpected response format from the provider.") from None
    if not isinstance(content, str):
        raise LLMError("The provider returned an empty reply.")
    return content


def _post(url: str, payload: Dict[str, object], cfg: Dict[str, object], timeout: int) -> bytes:
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"), headers=_headers(cfg), method="POST"
    )
    return _send(req, cfg, timeout)


_NON_CHAT = (
    "whisper", "tts", "embed", "guard", "moderation", "dall-e", "image", "audio",
    "transcribe", "rerank", "vision-preview", "imagen", "veo", "aqa", "live",
    "realtime", "robotics", "computer-use", "deep-research", "banana", "learnlm",
    "search-preview", "gpt-3.5-turbo-instruct", "davinci", "babbage", "sora", "lyria",
)


def list_models(cfg: Dict[str, object], timeout: int = 20) -> List[str]:
    """Ask the provider which models it offers (GET {base_url}/models). Chat-capable guesses only."""
    url = str(cfg["base_url"]).rstrip("/") + "/models"
    headers = _headers(cfg)
    headers.pop("Content-Type", None)
    req = urllib.request.Request(url, headers=headers, method="GET")
    raw = _send(req, cfg, timeout)
    try:
        items = json.loads(raw.decode("utf-8"))["data"]
        ids = [str(m["id"]) for m in items if isinstance(m, dict) and "id" in m]
    except (ValueError, KeyError, TypeError):
        raise LLMError("Unexpected response format from the provider.") from None
    clean = []
    for model_id in ids:
        name = model_id[len("models/"):] if model_id.startswith("models/") else model_id
        if any(word in name.lower() for word in _NON_CHAT):
            continue
        clean.append(name)
    return sorted(set(clean))


def _extract_json(text: str, required_key: str):
    """Find a JSON object containing `required_key` in a model reply (plain, fenced, or surrounded by text)."""
    t = (text or "").strip()
    candidates = [t]
    fence = re.search(r"```(?:json)?\s*(.*?)```", t, re.S)
    if fence:
        candidates.append(fence.group(1).strip())
    brace = re.search(r"\{.*\}", t, re.S)
    if brace:
        candidates.append(brace.group(0))
    for cand in candidates:
        try:
            obj = json.loads(cand)
        except ValueError:
            continue
        if isinstance(obj, dict) and required_key in obj:
            return obj
    return None


def parse_reply(text: str) -> Reply:
    t = (text or "").strip()
    if not t:
        raise ParseError("empty reply")
    obj = _extract_json(t, "command")
    if obj is not None:
        return Reply(_clean(obj.get("command")), str(obj.get("explanation") or "").strip())
    code = re.search(r"```(?:bash|sh|shell|zsh)?\s*\n(.*?)```", t, re.S)
    if code:
        return Reply(_clean(code.group(1)), "")
    raise ParseError("The model did not return a usable command.")


@dataclass
class Explanation:
    summary: str
    parts: List[Tuple[str, str]]
    warnings: List[str]


def parse_explanation(text: str) -> Explanation:
    obj = _extract_json(text, "summary")
    if obj is None:
        raise ParseError("The model did not return a usable explanation.")
    parts = []
    for item in obj.get("parts") or []:
        if isinstance(item, dict) and item.get("text"):
            parts.append((str(item["text"]).strip(), str(item.get("meaning") or "").strip()))
    warnings = [str(w).strip() for w in (obj.get("warnings") or []) if str(w).strip()]
    return Explanation(str(obj.get("summary") or "").strip(), parts, warnings)


def _clean(value: object) -> str:
    cmd = str(value or "").strip()
    if cmd.startswith("$ "):
        cmd = cmd[2:].strip()
    return cmd
