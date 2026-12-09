# Contributing to Shellora

Thanks for helping! Bug reports, new safety rules, provider presets and
documentation fixes are all welcome.

## Set up

```bash
git clone https://github.com/Nabil-Official/Shellora
cd Shellora
python -m unittest discover -s tests -v
```

There are no dependencies to install: Shellora uses only the Python standard
library, and the tests run against a local mock API server, so no API key is needed.
Please keep it that way.

## Where things live

| Area | File |
|---|---|
| Risk rules (SAFE / CAUTION / DANGER) | `src/shellora/safety.py` |
| Impact preview (read-only) | `src/shellora/impact.py` |
| Conversation memory | `src/shellora/memory.py` |
| Providers, profiles, config | `src/shellora/config.py` |
| API calls and reply parsing | `src/shellora/llm.py` |
| Secret masking | `src/shellora/privacy.py` |
| Commands and prompts | `src/shellora/cli.py`, `src/shellora/context.py` |

## Adding a safety rule

1. Add the rule to `_analyze_segment` in `safety.py` with a short, plain reason.
2. Add examples to `tests/test_safety.py` under the right level, including a
   harmless look-alike that must stay `SAFE`.
3. Run the whole test suite.

Prefer a false `CAUTION` over a missed `DANGER`, but avoid crying wolf: too many
warnings train people to ignore them.

## Adding a provider preset

Add a line to `PROVIDERS` and `PROVIDER_SLUGS` in `config.py`. Only use providers
that speak the OpenAI-compatible `/chat/completions` format. Do not hard-code
claims such as "free" unless the provider's API states it.

## Ground rules

- **Never run anything without confirmation.** The preview and analysis may only read.
- Keep secrets out of logs, error messages and tests. Use obviously fake keys.
- Python 3.9+ compatible code, no third-party dependencies.
- Every behaviour change needs a test.

## Pull requests

Keep them focused, explain *why*, and make sure `python -m unittest discover -s tests`
passes. The GitHub Actions run checks Python 3.9 to 3.14.
