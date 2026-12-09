"""Configuration with named profiles, backup order and environment-variable overrides."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

DEFAULT_URL = "https://api.openai.com/v1"
DEFAULT_MODEL = "gpt-4o-mini"

# Presets offered by `shellora setup`. Model names change often, which is why
# setup asks the provider for its current model list and tests the one you pick.
PROVIDERS = [
    ("OpenAI", "https://api.openai.com/v1", "gpt-4o-mini", True),
    ("Groq", "https://api.groq.com/openai/v1", "llama-3.3-70b-versatile", True),
    ("OpenRouter", "https://openrouter.ai/api/v1", "nvidia/nemotron-3.5-lightning:free", True),
    ("Google Gemini", "https://generativelanguage.googleapis.com/v1beta/openai", "gemini-3.5-flash-lite", True),
    ("Ollama (local, no key)", "http://localhost:11434/v1", "llama3.2", False),
    ("Custom OpenAI-compatible", "", "", True),
]
PROVIDER_SLUGS = ["openai", "groq", "openrouter", "gemini", "ollama", "custom"]

NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,24}$")


class ProfileError(ValueError):
    """Raised when a requested profile does not exist."""


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "shellora"


def config_file() -> Path:
    return config_dir() / "config.json"


def validate_url(url: str) -> bool:
    parsed = urlparse(url)
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def is_local(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1") or host.endswith(".local")


# ---------------------------------------------------------------- file format


def _clean_profile(p: object) -> Dict[str, str]:
    data = p if isinstance(p, dict) else {}
    return {
        "base_url": str(data.get("base_url") or DEFAULT_URL),
        "model": str(data.get("model") or DEFAULT_MODEL),
        "api_key": str(data.get("api_key") or ""),
    }


def _normalize(data: object) -> Dict[str, object]:
    """Accept the current format and the older flat (single provider) format."""
    raw: Dict[str, object] = {
        "active": "default",
        "profiles": {},
        "fallback": [],
        "language": "English",
        "share_cwd": True,
    }
    if not isinstance(data, dict):
        return raw
    profiles: Dict[str, Dict[str, str]] = {}
    if isinstance(data.get("profiles"), dict):
        for name, prof in data["profiles"].items():
            if NAME_RE.match(str(name)) and isinstance(prof, dict):
                profiles[str(name)] = _clean_profile(prof)
        if isinstance(data.get("active"), str):
            raw["active"] = data["active"]
    elif any(k in data for k in ("base_url", "model", "api_key")):
        profiles["default"] = _clean_profile(data)  # migrate the old single-provider file
    raw["profiles"] = profiles
    for key in ("language", "share_cwd"):
        if key in data:
            raw[key] = data[key]
    if isinstance(data.get("fallback"), list):
        raw["fallback"] = [str(x) for x in data["fallback"]]
    if profiles and raw["active"] not in profiles:
        raw["active"] = next(iter(profiles))
    return raw


def load_raw() -> Dict[str, object]:
    try:
        data = json.loads(config_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    return _normalize(data)


def save_raw(raw: Dict[str, object]) -> Path:
    """Write the config with owner-only permissions (it holds API keys)."""
    directory = config_dir()
    directory.mkdir(parents=True, exist_ok=True)
    path = config_file()
    path.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    try:
        os.chmod(directory, 0o700)
        os.chmod(path, 0o600)
    except OSError:
        pass
    return path


# ---------------------------------------------------------------- resolving a profile

_ENV = (
    ("SHELLORA_BASE_URL", "base_url"),
    ("SHELLORA_MODEL", "model"),
    ("SHELLORA_API_KEY", "api_key"),
    ("SHELLORA_LANG", "language"),
)


def env_overrides() -> Dict[str, str]:
    """Return {setting: env var name} for settings currently set by environment variables."""
    return {key: env for env, key in _ENV if os.environ.get(env)}


def resolve(raw: Dict[str, object], name: str, apply_env: bool = False) -> Dict[str, object]:
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    cfg: Dict[str, object] = dict(_clean_profile(profiles.get(name)))
    cfg["language"] = str(raw.get("language") or "English")
    cfg["share_cwd"] = bool(raw.get("share_cwd", True))
    cfg["profile"] = name
    if apply_env:
        for env, key in _ENV:
            if os.environ.get(env):
                cfg[key] = os.environ[env]
        if os.environ.get("SHELLORA_NO_CWD"):
            cfg["share_cwd"] = False
    return cfg


def load(name: Optional[str] = None) -> Dict[str, object]:
    """Return the settings of one profile (default: the active one), with env overrides applied."""
    raw = load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    asked = name or os.environ.get("SHELLORA_PROFILE")
    chosen = asked or str(raw["active"])
    if chosen not in profiles and (profiles or asked):
        if profiles:
            raise ProfileError(f"No profile named '{chosen}'. Available: {', '.join(profiles)}")
        raise ProfileError(f"No profile named '{chosen}'. No profiles exist yet: run `shellora setup`.")
    return resolve(raw, chosen, apply_env=True)


def fallback_chain(first: Dict[str, object]) -> List[Dict[str, object]]:
    """`first` followed by the usable backup profiles, in the saved order."""
    raw = load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    chain = [first]
    for name in raw["fallback"]:  # type: ignore[union-attr]
        if name == first.get("profile") or name not in profiles:
            continue
        cfg = resolve(raw, name, apply_env=False)
        if cfg["api_key"] or is_local(str(cfg["base_url"])):
            chain.append(cfg)
    return chain


# ---------------------------------------------------------------- editing helpers


def upsert_profile(
    name: str,
    base_url: str,
    model: str,
    api_key: str,
    make_active: bool = False,
    add_to_fallback: bool = False,
) -> Path:
    raw = load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    had_active = raw["active"] in profiles
    profiles[name] = {"base_url": base_url, "model": model, "api_key": api_key}
    if make_active or not had_active:
        raw["active"] = name
    fallback: List[str] = raw["fallback"]  # type: ignore[assignment]
    if add_to_fallback and name != raw["active"] and name not in fallback:
        fallback.append(name)
    return save_raw(raw)


def set_language(language: str) -> None:
    raw = load_raw()
    raw["language"] = language
    save_raw(raw)


def set_active(name: str) -> None:
    raw = load_raw()
    if name not in raw["profiles"]:  # type: ignore[operator]
        raise ProfileError(f"No profile named '{name}'.")
    raw["active"] = name
    save_raw(raw)


def remove_profile(name: str) -> None:
    raw = load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    if name not in profiles:
        raise ProfileError(f"No profile named '{name}'.")
    del profiles[name]
    raw["fallback"] = [n for n in raw["fallback"] if n != name]  # type: ignore[union-attr]
    if raw["active"] == name:
        raw["active"] = next(iter(profiles), "default")
    save_raw(raw)


def set_fallback(names: List[str]) -> None:
    raw = load_raw()
    profiles = raw["profiles"]
    for name in names:
        if name not in profiles:  # type: ignore[operator]
            raise ProfileError(f"No profile named '{name}'.")
    raw["fallback"] = list(dict.fromkeys(names))
    save_raw(raw)


def set_profile_model(name: str, model: str) -> None:
    """Change one profile's model. Never writes environment-provided keys to disk."""
    raw = load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    profile = profiles.setdefault(name, {"base_url": DEFAULT_URL, "model": model, "api_key": ""})
    profile["model"] = model
    save_raw(raw)
