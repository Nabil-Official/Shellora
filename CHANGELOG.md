# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/) and the project uses
[Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-09

First public release.

### Added
- Ask in plain language (any language your model understands), review the command, then confirm to run it.
- Rule-based risk analysis: `SAFE`, `CAUTION` and `DANGER`, with a typed `yes` required for dangerous commands.
- Impact preview: shows which files a command would delete, overwrite or change, without modifying anything.
- Conversation memory for follow-up requests (30 minutes, last 6 exchanges), with `recent`, `forget` and `--fresh`.
- `explain` (break a command into parts), `run` and `fix` (repair the last failed command).
- Provider profiles with a backup order that switches automatically on rate limits, outages or rejected keys.
- Support for OpenAI, Groq, OpenRouter, Google Gemini, Ollama and any OpenAI-compatible endpoint.
- Guided `setup` that lists the provider's models and tests the one you pick before saving it.
- `doctor` to check every profile, and first-run guided setup.
- Optional shell integration so `cd` inside a command moves your terminal (`init --install` / `--uninstall`).
- Secret masking before text is sent to a provider; owner-only permissions for config and state files.
