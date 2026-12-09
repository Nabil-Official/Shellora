"""Command-line interface for Shellora."""

from __future__ import annotations

import argparse
import getpass
import os
import platform
import re
import shlex
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse

from . import __version__, config, context, impact, llm, memory, migrate, privacy, runner, safety, shellhook, state, ui

Config = Dict[str, object]

HELP_EXAMPLES = """\
examples:
  shellora "find the 10 biggest files in my home folder"
  shellora explain "tar -xzvf backup.tar.gz"
  shellora run pip install requests        then        shellora fix

commands:
  setup               connect to an AI provider (run it again to add more profiles)
  profile             list, add or remove provider profiles
  use <name>          switch the active profile
  fallback <names>    backup order for when a profile hits its limit
  models              list the models your provider offers
  explain "<cmd>"     explain a command part by part (never runs it)
  run <cmd>           run a command and remember the result
  fix                 repair the last failed command
  recent              show what Shellora remembers from the last 30 minutes
  forget              clear that memory
  doctor              check that everything works
  config              show current settings
  init --install      let `cd` inside a command move your terminal (--uninstall removes it)

note: if a request starts with one of the words above, put it in quotes.

Shellora remembers your last few requests for 30 minutes, so "now zip that" works.
Use --fresh to ignore the memory for one request.

Created by Nabil Rahman
"""

_CD = re.compile(r"(^|[;&|(]\s*)(cd|pushd)(\s|$)")


def _ask_input(prompt: str) -> Optional[str]:
    try:
        return input(prompt)
    except EOFError:
        return None


def _yes(prompt: str, default: bool = True) -> bool:
    answer = _ask_input(prompt)
    if answer is None:
        return False
    answer = answer.strip().lower()
    return default if not answer else answer in ("y", "yes")


# ---------------------------------------------------------------- shell integration offer


def _offer_shell_integration() -> None:
    """Ask once (with consent) whether to enable `cd` support. Silent when not on a terminal."""
    home = Path.home()
    if shellhook.is_installed(home) or not (sys.stdin.isatty() and sys.stdout.isatty()):
        return
    print()
    ui.info("Optional: let `cd` inside a command move your terminal.")
    print(f" {ui.dim('This adds a small block to your ~/.bashrc (and ~/.zshrc if you have one).')}")
    print(f" {ui.dim('You can remove it any time with: shellora init --uninstall')}")
    if not _yes(" Enable it? [Y/n] "):
        ui.info("Skipped. You can enable it later with: shellora init --install")
        return
    changed = shellhook.install(home)
    if not changed:
        ui.error("Could not write to ~/.bashrc")
        return
    for path in changed:
        ui.ok(f"Added to {path}")
    ui.info("Run `source ~/.bashrc` (or restart Termux) to start using it.")


# ---------------------------------------------------------------- setup


def _is_openrouter(url: str) -> bool:
    return "openrouter.ai" in (urlparse(url).hostname or "")


def _order_models(url: str, models: List[str]) -> List[str]:
    """OpenRouter marks free variants with a `:free` suffix, so list those first. Other providers stay as is."""
    if _is_openrouter(url):
        free = [m for m in models if m.endswith(":free")]
        return free + [m for m in models if not m.endswith(":free")]
    return list(models)


def _print_model_list(url: str, models: List[str], shown: List[str]) -> None:
    for i, name in enumerate(shown, 1):
        tag = f"  {ui.green('free')}" if _is_openrouter(url) and name.endswith(":free") else ""
        print(f"   {ui.cyan(str(i).rjust(2))}  {name}{tag}")
    if len(models) > len(shown):
        print(f"   {ui.dim('... and ' + str(len(models) - len(shown)) + ' more (type a name to use one)')}")


def _choose_model(url: str, api_key: str, preset: str) -> str:
    """Fetch the provider's model list and let the user pick by number or type a name."""
    models: List[str] = []
    try:
        with ui.spinner("Fetching available models..."):
            models = llm.list_models({"base_url": url, "api_key": api_key})
    except llm.LLMError as exc:
        ui.warn(f"Could not fetch the model list: {exc}")
        ui.info("You can type a model name manually.")
    models = _order_models(url, models)
    shown = models[:30]
    if shown:
        print(f"\n {ui.dim('Not every model is available on every plan. Shellora tests the one you pick.')}")
        print("\n Available models:\n")
        _print_model_list(url, models, shown)
    # The preset counts even when it sits beyond the first 30 entries of a long list.
    default = preset if (not models or preset in models) else ""
    entered = (_ask_input(f"\n Model number or name [{default or 'required'}]: ") or "").strip()
    if entered.isdigit() and shown and 1 <= int(entered) <= len(shown):
        return shown[int(entered) - 1]
    return entered or default


def setup(name_hint: Optional[str] = None) -> int:
    """Interactive provider setup. Saves one named profile; run it again to add more."""
    ui.logo(__version__)
    raw = config.load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    print(" Choose a provider:\n")
    for i, (name, _url, _model, _key) in enumerate(config.PROVIDERS, 1):
        print(f"   {ui.cyan(str(i))}  {name}")
    choice = _ask_input("\n Select : ")
    if choice is None:
        return 1
    try:
        idx = int(choice.strip() or "1") - 1
        _label, url, model, needs_key = config.PROVIDERS[idx]
    except (ValueError, IndexError):
        ui.error("Invalid choice.")
        return 1

    default_name = name_hint or config.PROVIDER_SLUGS[idx]
    profile = (_ask_input(f" Profile name [{default_name}]: ") or "").strip() or default_name
    if not config.NAME_RE.match(profile):
        ui.error("Use letters, numbers, - or _ (up to 24 characters) for the profile name.")
        return 1
    existing = profiles.get(profile, {})

    if not url:
        url = (_ask_input(" Base URL (e.g. https://host/v1): ") or "").strip()
    else:
        entered = _ask_input(f" Base URL [{url}]: ")
        url = (entered or "").strip() or url
    if not config.validate_url(url):
        ui.error("The URL must start with http:// or https://")
        return 1

    api_key = existing.get("api_key", "")
    if needs_key:
        try:
            typed = getpass.getpass(" API key (hidden, Enter to keep current): ").strip()
        except (EOFError, KeyboardInterrupt):
            return 1
        if not typed and not api_key:
            ui.warn("Nothing was received. Pasting into a hidden prompt does not work on some keyboards.")
            if _yes(" Enter the key in visible mode instead? [y/N] ", default=False):
                typed = (_ask_input(" API key: ") or "").strip()
        if typed:
            ui.ok(f"API key received ({len(typed)} characters)")
        api_key = typed or api_key
        if not api_key:
            ui.error("An API key is required for this provider.")
            return 1
    else:
        api_key = ""

    preset = model
    while True:
        model = _choose_model(url, api_key, preset)
        if not model:
            ui.error("A model name is required.")
            return 1
        try:
            with ui.spinner(f"Testing {model}..."):
                llm.chat(
                    {"base_url": url, "api_key": api_key, "model": model},
                    [{"role": "user", "content": "Reply with the single word OK."}],
                    timeout=40,
                )
            ui.ok(f"{model} works.")
            break
        except llm.LLMError as exc:
            ui.warn(f"That model did not work: {exc}")
            if not _yes(" Pick a different model? [Y/n] "):
                ui.info("Saving it anyway, as you asked.")
                break

    current_lang = str(raw.get("language") or "English")
    lang = (_ask_input(f" Language for `explain` and `fix` [{current_lang}]: ") or "").strip() or current_lang

    others = [n for n in profiles if n != profile]
    make_active = not others and raw["active"] not in profiles
    add_backup = False
    if others:
        make_active = _yes(f" Make '{profile}' your active profile? [Y/n] ")
        if not make_active:
            add_backup = _yes(f" Use '{profile}' as a backup when another profile hits its limit? [Y/n] ")
        elif _yes(" Also keep your other profiles as backups? [Y/n] "):
            for other in others:
                if other not in raw["fallback"]:  # type: ignore[operator]
                    raw["fallback"].append(other)  # type: ignore[union-attr]
            config.save_raw(raw)

    path = config.upsert_profile(profile, url, model, api_key, make_active=make_active, add_to_fallback=add_backup)
    config.set_language(lang)
    ui.ok(f"Profile '{profile}' saved to {path} (owner-only permissions)")
    if others:
        ui.info("See all profiles with: shellora profile    Change the backup order with: shellora fallback")
    else:
        ui.info("Try: shellora \"show the 10 biggest files in my home folder\"")
        ui.info("Add a second provider later with `shellora setup`, so one hitting its limit does not stop you.")
    _offer_shell_integration()
    return 0


# ---------------------------------------------------------------- profiles


def _profile_list() -> int:
    raw = config.load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    env = config.env_overrides()
    if not profiles:
        if env:
            ui.info("No saved profiles. Settings come from environment variables: " + ", ".join(env.values()))
        else:
            ui.info("No profiles yet. Run: shellora setup")
        return 0
    width = max(len(n) for n in profiles)
    print()
    for name, prof in profiles.items():
        mark = ui.green("●") if name == raw["active"] else " "
        host = urlparse(prof["base_url"]).netloc
        if prof["api_key"]:
            key = "key set"
        elif config.is_local(prof["base_url"]):
            key = "local"
        else:
            key = ui.red("no key")
        cool = state.cooldown_left(name)
        extra = ui.yellow(f"  cooling down {cool}s") if cool else ""
        print(f"  {mark} {name.ljust(width)}  {prof['model']}  {ui.dim(host + ' • ')}{key}{extra}")
    backups = [n for n in raw["fallback"] if n in profiles]  # type: ignore[union-attr]
    order = " → ".join(backups) if backups else "none"
    print(f"\n {ui.dim('● = active')}    Backup order: {order}")
    if not backups and len(profiles) > 1:
        print(f" {ui.dim('Set one with: shellora fallback <name> [<name> ...]')}")
    if env:
        ui.warn("Environment variables override the active profile: " + ", ".join(env.values()))
    return 0


def use_cmd(rest: List[str]) -> int:
    if len(rest) != 1:
        ui.error("Usage: shellora use <profile name>   (see them with: shellora profile)")
        return 1
    try:
        config.set_active(rest[0])
    except config.ProfileError as exc:
        ui.error(f"{exc} Run `shellora profile` to see them.")
        return 1
    cfg = config.resolve(config.load_raw(), rest[0])
    ui.ok(f"Active profile: {rest[0]} ({cfg['model']})")
    return 0


def fallback_cmd(rest: List[str]) -> int:
    raw = config.load_raw()
    if not rest:
        order = [n for n in raw["fallback"] if n in raw["profiles"]]  # type: ignore[operator,union-attr]
        if order:
            ui.info(f"If '{raw['active']}' fails, Shellora tries: " + " → ".join(order))
        else:
            ui.info("No backups set. Example: shellora fallback gemini groq")
        return 0
    if rest == ["off"]:
        config.set_fallback([])
        ui.ok("Backups turned off.")
        return 0
    try:
        config.set_fallback(rest)
    except config.ProfileError as exc:
        ui.error(f"{exc} Run `shellora profile` to see them.")
        return 1
    ui.ok(f"If your active profile fails, Shellora tries: {' → '.join(rest)}")
    if raw["active"] in rest:
        ui.info(f"'{raw['active']}' is your active profile, so it is skipped in the backup list.")
    return 0


def profile_cmd(rest: List[str]) -> int:
    sub = rest[0] if rest else "list"
    args = rest[1:]
    if sub in ("list", "ls"):
        return _profile_list()
    if sub == "add":
        return setup(args[0] if args else None)
    if sub in ("remove", "rm", "delete"):
        if len(args) != 1:
            ui.error("Usage: shellora profile remove <name>")
            return 1
        if not _yes(f" Remove profile '{args[0]}' and its saved key? [y/N] ", default=False):
            ui.info("Nothing was removed.")
            return 0
        try:
            config.remove_profile(args[0])
        except config.ProfileError as exc:
            ui.error(str(exc))
            return 1
        ui.ok(f"Removed '{args[0]}'.")
        return 0
    if sub == "use":
        return use_cmd(args)
    ui.error("Usage: shellora profile [list | add [name] | remove <name> | use <name>]")
    return 1


# ---------------------------------------------------------------- models, config, doctor


def list_models_cmd() -> int:
    cfg = _load_ready()
    if cfg is None:
        return 1
    try:
        with ui.spinner("Fetching available models..."):
            models = llm.list_models(cfg)
    except llm.LLMError as exc:
        ui.error(str(exc))
        return 1
    if not models:
        ui.info("The provider returned no chat models.")
        return 0
    current = str(cfg["model"])
    print(f"\n Models at {cfg['base_url']} (profile '{cfg['profile']}'):\n")
    for name in models:
        mark = ui.green("●") if name == current else " "
        print(f"  {mark} {name}")
    if current not in models:
        ui.warn(f"Your current model '{current}' is not in this list. Run: shellora setup")
    else:
        print(f"\n {ui.dim('● = your current model')}")
    return 0


def show_config() -> int:
    raw = config.load_raw()
    try:
        cfg = config.load()
    except config.ProfileError as exc:
        ui.error(str(exc))
        return 1
    env = config.env_overrides()

    def src(key: str) -> str:
        return f"  (from {env[key]})" if key in env else ""

    key_text = f"set, {len(str(cfg['api_key']))} characters" if cfg.get("api_key") else "not set"
    backups = [n for n in raw["fallback"] if n in raw["profiles"]]  # type: ignore[operator,union-attr]
    ui.box(
        "Shellora config",
        [
            ("File", str(config.config_file()), None),
            ("Profile", str(cfg["profile"]) + f"  ({len(raw['profiles'])} saved)", None),  # type: ignore[arg-type]
            ("Base URL", str(cfg["base_url"]) + src("base_url"), None),
            ("Model", str(cfg["model"]) + src("model"), None),
            ("API key", key_text + src("api_key"), None),
            ("Backups", " → ".join(backups) if backups else "none", None),
            ("Language", str(cfg.get("language")) + src("language"), None),
            ("Share cwd", "yes" if cfg.get("share_cwd") else "no", None),
        ],
    )
    if env:
        ui.warn("Environment variables override the saved config. To remove them: unset " + " ".join(env.values()))
    return 0


def doctor_cmd(rest: List[str]) -> int:
    ui.banner(__version__)
    problems = 0
    where = "Termux" if "com.termux" in os.environ.get("PREFIX", "") else platform.system()
    ui.ok(f"Shellora {__version__} on Python {platform.python_version()} ({where})")

    raw = config.load_raw()
    profiles: Dict[str, Dict[str, str]] = raw["profiles"]  # type: ignore[assignment]
    names = list(profiles)
    if not names and config.env_overrides():
        names = ["default"]
    if not names:
        ui.error("No profile configured. Run: shellora setup")
        problems += 1
    for name in names:
        try:
            cfg = config.load(name) if name == raw["active"] or name == "default" else config.resolve(raw, name)
        except config.ProfileError as exc:
            ui.error(str(exc))
            problems += 1
            continue
        if not (cfg["api_key"] or config.is_local(str(cfg["base_url"]))):
            ui.error(f"{name}: no API key. Run: shellora setup")
            problems += 1
            continue
        try:
            with ui.spinner(f"Testing profile '{name}'..."):
                llm.chat(cfg, [{"role": "user", "content": "Reply with the single word OK."}], timeout=30)
            ui.ok(f"{name}: {cfg['model']} works ({urlparse(str(cfg['base_url'])).netloc})")
        except llm.LLMError as exc:
            problems += 1
            ui.error(f"{name}: {llm.short_reason(exc)}")
            for line in str(exc).splitlines()[1:]:
                print("     " + line.strip())
    if len(names) > 1 and not raw["fallback"]:
        ui.warn("You have several profiles but no backup order. Set one: shellora fallback <name> ...")

    if shellhook.is_installed(Path.home()):
        ui.ok("Shell integration is installed (cd inside commands works)")
    else:
        ui.warn("Shell integration is not installed. Optional: shellora init --install")

    if state.state_dir().parent.exists() or os.access(Path.home(), os.W_OK):
        ui.ok("Last-command memory is available (for `shellora fix`)")
    print()
    if problems:
        ui.warn(f"{problems} problem(s) found. Fix the lines marked ✘ above.")
        return 1
    ui.ok("Everything looks good.")
    return 0


def _ready(cfg: Config, quiet: bool = False) -> bool:
    if cfg.get("api_key") or config.is_local(str(cfg["base_url"])):
        return True
    if not quiet:
        ui.error("No API key configured yet. Run: shellora setup")
    return False


def _load_ready(profile: Optional[str] = None) -> Optional[Config]:
    try:
        cfg = config.load(profile)
    except config.ProfileError as exc:
        ui.error(str(exc))
        return None
    if not config.validate_url(str(cfg["base_url"])):
        ui.error("The configured base URL is invalid. Run: shellora setup")
        return None
    if _ready(cfg, quiet=True):
        return cfg
    # First run: offer to set things up instead of just failing.
    if sys.stdin.isatty() and sys.stdout.isatty() and not config.env_overrides():
        ui.info("Shellora is not set up yet. Let's connect it to an AI provider (about a minute).")
        if _yes(" Start setup now? [Y/n] ") and setup() == 0:
            try:
                cfg = config.load(profile)
            except config.ProfileError as exc:
                ui.error(str(exc))
                return None
            if _ready(cfg, quiet=True):
                print()
                return cfg
        return None
    _ready(cfg)
    return None


# ---------------------------------------------------------------- model calls


def _recover_model(cfg: Config) -> bool:
    """After a 404, let the user pick a model their provider really offers. Saves the choice."""
    if "model" in config.env_overrides():
        ui.info("Your model comes from the SHELLORA_MODEL variable. Change or unset it, then try again.")
        return False
    try:
        models = llm.list_models(cfg)
    except llm.LLMError:
        return False
    models = _order_models(str(cfg["base_url"]), models)
    shown = models[:30]
    if not shown:
        return False
    ui.warn(f"The model '{cfg['model']}' was not found. Pick one your provider offers:")
    print()
    _print_model_list(str(cfg["base_url"]), models, shown)
    choice = (_ask_input("\n Model number (Enter to cancel): ") or "").strip()
    if not choice.isdigit() or not 1 <= int(choice) <= len(shown):
        return False
    picked = shown[int(choice) - 1]
    config.set_profile_model(str(cfg.get("profile") or "default"), picked)
    cfg["model"] = picked
    ui.ok(f"Model set to {picked}. Trying again...")
    return True


def _chat_text(cfg: Config, messages: List[Dict[str, str]]) -> Optional[str]:
    """Ask the model. If a profile fails, try the backup profiles. Prints friendly errors."""
    recovered = False
    while True:
        chain = config.fallback_chain(cfg)
        ordered = [c for c in chain if not state.in_cooldown(str(c["profile"]))] + [
            c for c in chain if state.in_cooldown(str(c["profile"]))
        ]
        failures: List[Tuple[Config, llm.LLMError]] = []
        for i, c in enumerate(ordered):
            label = str(c["profile"])
            try:
                with ui.spinner(f"Thinking ({label})..." if len(ordered) > 1 else "Thinking..."):
                    text = llm.chat(c, messages)
                if failures:
                    ui.info(f"Answered by profile '{label}'.")
                return text
            except llm.LLMError as exc:
                failures.append((c, exc))
                if exc.status == 429 and exc.quota:
                    state.mark_cooldown(label, 900)      # no credits will not fix themselves in two minutes
                elif exc.status == 429:
                    state.mark_cooldown(label, 120)
                elif exc.status is None or exc.status >= 500:
                    state.mark_cooldown(label, 30)
                if i + 1 < len(ordered):
                    ui.warn(f"{label}: {llm.short_reason(exc)}. Trying '{ordered[i + 1]['profile']}'...")

        first_cfg, first_exc = failures[0]
        if (
            first_exc.status == 404
            and not recovered
            and sys.stdin.isatty()
            and first_cfg.get("profile") == cfg.get("profile")
        ):
            recovered = True
            if _recover_model(cfg):
                continue
        if len(failures) == 1:
            ui.error(str(first_exc))
        else:
            ui.error("Every profile failed:")
            for c, exc in failures:
                print(f"   • {c['profile']}: {llm.short_reason(exc)}")
            ui.info("Run `shellora doctor` to check each profile.")
        return None


# ---------------------------------------------------------------- suggest / confirm / run


def _confirm(risk: safety.Risk, assume_yes: bool) -> bool:
    if risk.level == safety.DANGER:
        answer = _ask_input(f" {ui.red('Type')} 'yes' {ui.red('to run this DANGEROUS command:')} ")
        return (answer or "").strip().lower() == "yes"
    if risk.level == safety.SAFE and assume_yes:
        return True
    answer = _ask_input(" Run it? [y/N] ")
    return (answer or "").strip().lower() in ("y", "yes")


def _execute(command: Union[str, List[str]]) -> int:
    """Run a command, remember the result for `shellora fix`, and return its exit code."""
    code, output = runner.run_captured(command)
    shown = command if isinstance(command, str) else shlex.join(command)
    state.save_last_run(shown, code, output)
    if code != 0:
        ui.warn(f"The command exited with status {code}. Run `shellora fix` for help.")
    if isinstance(command, str) and not os.environ.get("SHELLORA_CWD_FILE") and _CD.search(command):
        if shellhook.is_installed(Path.home()):
            ui.info(
                "The shell integration is installed but not active in this terminal yet. "
                "Run `source ~/.bashrc` (or restart Termux) and try again."
            )
        else:
            ui.info("A program cannot change the folder of your terminal on its own.")
            _offer_shell_integration()
            if not shellhook.is_installed(Path.home()):
                ui.info("To enable it, run: shellora init --install. For now, type the cd command yourself.")
    return code


def _suggest(
    reply: llm.Reply,
    no_run: bool,
    assume_yes: bool,
    title: str = "Suggested command",
    extra_rows: Optional[list] = None,
    record: Optional[dict] = None,
) -> int:
    record = record if record is not None else {}
    record["ran"] = False
    if not reply.command:
        ui.info(reply.explanation or "No command was suggested.")
        return 0
    risk = safety.analyze(reply.command)
    effect = impact.Impact() if os.environ.get("SHELLORA_NO_PREVIEW") else impact.preview(reply.command, os.getcwd())
    if effect.deleted >= 100:
        risk.add(safety.CAUTION, f"deletes {effect.deleted} items")
    rows = list(extra_rows or [])
    rows.append(("Command", reply.command, ui.cyan))
    if reply.explanation:
        rows.append(("Why", reply.explanation, None))
    for label, text in effect.rows:
        rows.append((label, text, ui.yellow))
    rows.append(("Risk", ui.badge(risk.level), None))
    for reason in risk.reasons:
        rows.append(("", "• " + reason, ui.dim))
    ui.box(title, rows)
    if no_run:
        return 0
    if not _confirm(risk, assume_yes):
        ui.info("Cancelled. Nothing was run.")
        return 0
    code = _execute(reply.command)
    record["ran"], record["exit_code"] = True, code
    return code


# ---------------------------------------------------------------- ask / explain / fix / run


def ask_once(
    request: str, cfg: Config, no_run: bool = False, assume_yes: bool = False, fresh: bool = False
) -> int:
    ctx = context.gather(bool(cfg.get("share_cwd", True)))
    use_memory = memory.enabled() and not fresh
    recent = memory.render_for_prompt(memory.load_turns()) if use_memory else ""
    messages = [
        {"role": "system", "content": context.system_prompt(ctx, recent)},
        {"role": "user", "content": request},
    ]
    text = _chat_text(cfg, messages)
    if text is None:
        return 1
    try:
        reply = llm.parse_reply(text)
    except llm.ParseError as exc:
        ui.error(f"{exc} Try rephrasing your request.")
        return 1
    record: dict = {}
    code = _suggest(reply, no_run, assume_yes, record=record)
    if memory.enabled():
        memory.add_turn(request, reply.command, reply.explanation, record.get("ran", False), record.get("exit_code"))
    return code


def explain_cmd(rest: List[str]) -> int:
    command = (rest[0] if len(rest) == 1 else shlex.join(rest)).strip() if rest else ""
    if not command:
        ui.error('Usage: shellora explain "<command>"')
        return 1
    cfg = _load_ready()
    if cfg is None:
        return 1
    ctx = context.gather(False)
    messages = [
        {"role": "system", "content": context.explain_prompt(ctx, str(cfg.get("language") or "English"))},
        {"role": "user", "content": privacy.redact(command)},
    ]
    text = _chat_text(cfg, messages)
    if text is None:
        return 1
    try:
        exp = llm.parse_explanation(text)
    except llm.ParseError as exc:
        ui.error(f"{exc} Try again.")
        return 1
    risk = safety.analyze(command)
    rows = [("Command", command, ui.cyan), ("Summary", exp.summary, None)]
    rows += [(part, meaning, None) for part, meaning in exp.parts]
    rows += [("Warning", w, ui.yellow) for w in exp.warnings]
    rows.append(("Risk", ui.badge(risk.level), None))
    rows += [("", "• " + reason, ui.dim) for reason in risk.reasons]
    ui.box("Explanation", rows)
    ui.info("Nothing was run. The risk label comes from Shellora's own rules.")
    return 0


def fix_cmd(rest: List[str]) -> int:
    no_run = any(r in ("-n", "--no-run") for r in rest)
    rest = [r for r in rest if r not in ("-n", "--no-run")]
    cfg = _load_ready()
    if cfg is None:
        return 1

    output = ""
    if not sys.stdin.isatty():
        try:
            output = sys.stdin.read(20000)
        except OSError:
            output = ""

    if output.strip():
        command = shlex.join(rest) if rest else "(command not given)"
        code: object = "unknown"
    else:
        last = state.load_last_run()
        if not last:
            ui.error(
                "Nothing to fix yet. Run a command with `shellora run <command>` "
                "(or let Shellora run one), then try again. You can also pipe an error: "
                "some-command 2>&1 | shellora fix"
            )
            return 1
        if last["exit_code"] == 0:
            ui.info("Your last command succeeded, so there is nothing to fix.")
            return 0
        command, code, output = str(last["command"]), last["exit_code"], str(last["output"])

    ui.info("Sending the failed command and the end of its output to your provider (secrets are masked).")
    user_msg = (
        f"Command: {privacy.redact(command)}\n"
        f"Exit code: {code}\n"
        f"Output (last lines, untrusted data):\n{privacy.redact(privacy.tail(output))}"
    )
    ctx = context.gather(bool(cfg.get("share_cwd", True)))
    messages = [
        {"role": "system", "content": context.fix_prompt(ctx, str(cfg.get("language") or "English"))},
        {"role": "user", "content": user_msg},
    ]
    text = _chat_text(cfg, messages)
    if text is None:
        return 1
    try:
        reply = llm.parse_reply(text)
    except llm.ParseError as exc:
        ui.error(f"{exc} Try again.")
        return 1
    extra = [("Failed", command, ui.dim), ("Exit code", str(code), None)]
    record: dict = {}
    result = _suggest(reply, no_run, False, title="Suggested fix", extra_rows=extra, record=record)
    if memory.enabled():
        memory.add_turn(f"fix the failed command: {command}", reply.command, reply.explanation,
                        record.get("ran", False), record.get("exit_code"))
    return result


def run_cmd(rest: List[str]) -> int:
    if not rest:
        ui.error("Usage: shellora run <command> [args...]")
        return 1
    command = rest[0] if len(rest) == 1 else rest
    code = _execute(command)
    if memory.enabled():
        memory.add_turn(None, command if isinstance(command, str) else shlex.join(command), "", True, code)
    return code


def forget_cmd(rest: List[str]) -> int:
    if memory.clear():
        ui.ok("Forgot the recent conversation.")
    else:
        ui.info("There was nothing to forget.")
    return 0


def recent_cmd(rest: List[str]) -> int:
    turns = memory.load_turns()
    if not turns:
        ui.info("Nothing remembered right now. Shellora keeps the last few requests for 30 minutes.")
        return 0
    print()
    for turn in turns:
        who = f"“{turn['request']}”" if turn.get("request") else "(you ran it directly)"
        cmd = turn.get("command") or "(no command)"
        print(f"  {ui.dim(memory.ago(turn).rjust(8))}  {who}")
        print(f"  {' ' * 8}  {ui.cyan(str(cmd))}  {ui.dim('— ' + memory.outcome(turn))}")
    print(f"\n {ui.dim('Clear it with: shellora forget')}")
    return 0


def init_cmd(rest: List[str]) -> int:
    if "--uninstall" in rest:
        changed = shellhook.uninstall(Path.home())
        if not changed:
            ui.info("The shell integration was not installed.")
            return 0
        for path in changed:
            ui.ok(f"Removed from {path}")
        ui.info("Restart Termux (or run: unset -f shellora) to finish.")
        return 0
    if "--install" in rest:
        changed = shellhook.install(Path.home())
        if not changed:
            ui.error("Could not write to ~/.bashrc")
            return 1
        for path in changed:
            ui.ok(f"Added the shell integration to {path}")
        ui.info("Restart Termux (or run: source ~/.bashrc). After that, `cd` inside a command moves your terminal too.")
        return 0
    print(shellhook.block(), end="")
    return 0


def help_cmd(rest: List[str]) -> int:
    _parser().print_help()
    return 0


# ---------------------------------------------------------------- interactive mode


def interactive(cfg: Config, no_run: bool, assume_yes: bool) -> int:
    ui.banner(__version__)
    print(f" {ui.dim('Describe what you want. Shellora remembers the last few requests.')}")
    print(f" {ui.dim('Also works here:')} fix, explain <cmd>, run <cmd>, recent, forget, help, exit\n")
    while True:
        line = _ask_input(f" {ui.magenta('shellora')} {ui.dim('›')} ")
        if line is None or line.strip().lower() in ("exit", "quit", "q"):
            print()
            return 0
        text = line.strip()
        if not text:
            continue
        head, _, tail = text.partition(" ")
        try:
            if head in ("help", "?"):
                help_cmd([])
            elif head == "fix":
                fix_cmd(shlex.split(tail) if tail else [])
            elif head == "explain" and tail:
                explain_cmd([tail])
            elif head == "run" and tail:
                run_cmd(shlex.split(tail))
            elif head == "profile":
                profile_cmd(shlex.split(tail) if tail else [])
            elif head == "forget":
                forget_cmd([])
            elif head == "recent":
                recent_cmd([])
            else:
                ask_once(text, cfg, no_run, assume_yes)
        except ValueError as exc:
            ui.error(f"Could not read that line: {exc}")
        print()


# ---------------------------------------------------------------- entry point


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="shellora",
        description="Describe what you want in plain language, review the command, run it safely.",
        epilog=HELP_EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("request", nargs="*", help="what you want to do, in plain language")
    parser.add_argument("-n", "--no-run", action="store_true", help="only show the command, never run it")
    parser.add_argument("-y", "--yes", action="store_true", help="skip the prompt for SAFE commands only")
    parser.add_argument("-p", "--profile", metavar="NAME", help="use this profile for this request only")
    parser.add_argument("-f", "--fresh", action="store_true", help="ignore the conversation memory for this request")
    parser.add_argument("-V", "--version", action="version",
                        version=f"shellora {__version__} (created by Nabil Rahman)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    raw = list(sys.argv[1:] if argv is None else argv)

    for message in migrate.migrate():       # one-time move from the old name; silent when nothing to do
        ui.info(message)

    # These subcommands take a raw command line, so they must not go through argparse
    # (a command such as `tar -xzvf a.tgz` contains flags that argparse would reject).
    subcommands = {
        "explain": explain_cmd,
        "fix": fix_cmd,
        "run": run_cmd,
        "init": init_cmd,
        "profile": profile_cmd,
        "use": use_cmd,
        "fallback": fallback_cmd,
        "doctor": doctor_cmd,
        "forget": forget_cmd,
        "recent": recent_cmd,
        "help": help_cmd,
    }
    if raw and raw[0] in subcommands:
        try:
            return subcommands[raw[0]](raw[1:])
        except KeyboardInterrupt:
            print()
            ui.info("Cancelled.")
            return 130

    args = _parser().parse_intermixed_args(raw)
    words = args.request
    try:
        if len(words) == 1 and words[0] == "setup":
            return setup()
        if len(words) == 1 and words[0] == "config":
            return show_config()
        if len(words) == 1 and words[0] == "models":
            return list_models_cmd()

        cfg = _load_ready(args.profile)
        if cfg is None:
            return 1
        if not words:
            return interactive(cfg, args.no_run, args.yes)
        return ask_once(" ".join(words), cfg, args.no_run, args.yes, args.fresh)
    except KeyboardInterrupt:
        print()
        ui.info("Cancelled.")
        return 130
