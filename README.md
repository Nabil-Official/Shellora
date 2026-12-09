<div align="center">

<img src="assets/logo.png" width="340" alt="Shellora logo">

**Describe a task in plain language. Review the command. Run it safely.**

A safety-first AI command assistant for Termux and Linux.
Zero dependencies. Works with any OpenAI-compatible API, including local models.

![tests](https://github.com/Nabil-Official/Shellora/actions/workflows/tests.yml/badge.svg)
![version](https://img.shields.io/badge/version-1.0.0-7a5cff?style=for-the-badge)
![python](https://img.shields.io/badge/python-3.9%2B-00e5ff?style=for-the-badge&logo=python&logoColor=black)
![platform](https://img.shields.io/badge/platform-Termux%20%7C%20Linux-ff5f9e?style=for-the-badge)
![deps](https://img.shields.io/badge/dependencies-0-50fa7b?style=for-the-badge)

</div>

---

## What it does

```text
$ shellora "show the 10 biggest files in my home folder"

╭─ Suggested command ─────────────────────────────────────
│ Command  du -ah ~ | sort -rh | head -10
│ Why      Measures every file in your home folder,
│          sorts largest first and shows the top 10.
│ Risk     [SAFE]
╰─────────────────────────────────────────────────────────
 Run it? [y/N]
```

Shellora never runs anything without your approval, and it grades every
command before showing it to you.

<!-- Add a real screenshot from your phone here, then remove these comment marks:
<p align="center"><img src="docs/screenshot.png" width="320" alt="Shellora running in Termux"></p>
-->

## Why Shellora

| | |
|---|---|
| **Safety first** | Every command is analysed and labelled `SAFE`, `CAUTION` or `DANGER` before you see the prompt. |
| **Hard stop on danger** | Dangerous commands (like `rm -rf ~` or `curl ... \| bash`) require you to type `yes`. A plain `y` is not enough. |
| **Termux aware** | Knows it is on Android: suggests `pkg` instead of `apt`, never `sudo`, and flags risky phone actions like sending SMS. |
| **Zero dependencies** | Pure Python standard library. Nothing to compile, nothing to break. |
| **Bring your own provider** | OpenAI, Groq, OpenRouter, Gemini, Ollama (fully local) or any OpenAI-compatible endpoint. |
| **Private by design** | Your API key stays on your device in an owner-only file. Command output is never sent anywhere. |
| **See the impact first** | Before you confirm, Shellora shows what a command would touch: "Deletes 12 files (45 MB)", "OVERWRITES 1 existing file". It only looks, it never changes anything. |
| **Remembers the conversation** | Ask "make a zip of my photos", then "now rename that". The last few requests are remembered for 30 minutes. |
| **Never stuck on a limit** | Save several providers as profiles and set a backup order. Shellora switches automatically. |
| **Learn as you go** | `explain` breaks any command into parts. `fix` finds the cause of a failure and proposes a repair. |
| **Any language** | Ask in English, Bangla or any language your model understands. Explanations follow the language you choose in `setup`. |

## Installation

Requires Python 3.9 or newer.

**Termux** (install Termux from F-Droid or GitHub; the Play Store version is outdated)

```bash
pkg update && pkg install -y python python-pip git
pip install git+https://github.com/Nabil-Official/Shellora
```

**Linux**

```bash
pip install git+https://github.com/Nabil-Official/Shellora
```

macOS and Windows are untested.

Then run the one-time setup (running `shellora` for the first time offers it too):

```bash
shellora setup
```

At the end, setup asks whether to enable `cd` support. It is optional and only
happens if you say yes: it adds a small block to `~/.bashrc` (and `~/.zshrc` if you
have one). Remove it any time with `shellora init --uninstall`.

## Usage

```bash
shellora "find all .jpg files bigger than 5 MB"     # ask once
shellora                                            # interactive mode
shellora -n "list open network connections"         # show the command, never run it
shellora -y "show disk usage"                       # skip the prompt for SAFE commands only
```

### See what a command will do

```text
╭─ Suggested command ─────────────────────────────────────
│ Command  rm *.log
│ Impact   Deletes 3 files (1.2 MB).
│          e.g. app.log, error.log, debug.log
│ Risk     [CAUTION]
│          • deletes files
╰─────────────────────────────────────────────────────────
 Run it? [y/N]
```

The preview understands `rm`, `mv`, `cp`, `>` redirects, `tee`, `sed -i`, `chmod -R`
and `find ... -delete` (shown as a dry run). It expands wildcards like the shell does,
follows `cd dir && ...`, and says "Cannot preview" instead of guessing when a command
uses variables or `$(...)`. Turn it off with `SHELLORA_NO_PREVIEW=1`.

### Follow-up requests

```bash
shellora "make a zip of the photos folder"
shellora "now move that to my downloads"       # "that" is understood
shellora recent                                # what is remembered
shellora forget                                # clear it
shellora --fresh "unrelated question"          # ignore memory for one request
```

Memory lasts 30 minutes and keeps at most 6 exchanges. Turn it off with
`SHELLORA_NO_MEMORY=1`.

### Learn and repair

```bash
shellora explain "tar -xzvf backup.tar.gz -C ~/data"   # what does each part mean? (never runs it)
shellora run pip install somepackage                   # run a command and remember the result
shellora fix                                           # the last command failed: find the cause, get a fix
some-command 2>&1 | shellora fix                       # or pipe any error into it
```

`fix` sends the failed command and the last lines of its output to your provider.
Tokens, passwords, API keys and URL credentials are masked first. The commands
Shellora runs for you are remembered automatically, so after a failure you can
simply run `shellora fix`. A fix is shown with the same risk label and
confirmation as any other command.

### Changing folders (`cd`)

A program can never change the folder of the terminal that started it, so a
command like `mkdir demo && cd demo` would normally leave you where you were.
Run this once to add a tiny shell function that fixes it:

```bash
shellora init --install
```

Restart your terminal (or run `source ~/.bashrc`) afterwards. Undo it with `shellora init --uninstall`. From then on, any `cd` inside a command that
Shellora runs also moves your real terminal.

### Profiles and automatic backups

Add more than one provider and Shellora switches by itself when one hits its limit:

```bash
shellora setup                 # run it again for each provider: groq, gemini, ollama ...
shellora profile               # list profiles, see which is active and the backup order
shellora use gemini            # change the active profile
shellora fallback groq ollama  # if the active one fails, try these in order
shellora -p groq "show disk usage"   # use one profile for a single request
```

```text
 ! gemini: rate limit reached. Trying 'groq'...
 ● Answered by profile 'groq'.
```

A profile that hits a rate limit is skipped for a couple of minutes. Shellora
also moves on when a provider is down, times out or rejects a key. This does not
raise anyone's quota: it simply lets you use several free tiers. Your request is
only ever sent to profiles you saved yourself.

### Check everything

```bash
shellora doctor     # tests every profile and shows what to fix
```

### Settings

```bash
shellora setup      # provider, key, model (tested before saving) and explanation language
shellora models     # list models your provider offers
shellora config     # show current settings and where each value comes from
```

| Flag | Meaning |
|---|---|
| `-n`, `--no-run` | Only show the suggested command. Nothing is executed. |
| `-y`, `--yes` | Skip the confirmation for `SAFE` commands. `CAUTION` and `DANGER` always ask. |
| `-V`, `--version` | Print the version. |

## How the safety check works

| Level | Examples | What happens |
|---|---|---|
| `SAFE` | `ls`, `du`, `git status`, `pkg update` | Asks `[y/N]` (or runs directly with `-y`) |
| `CAUTION` | `rm file`, `pkg install`, `sudo`, `git push --force`, `cmd > file` | Shows the reasons, asks `[y/N]` |
| `DANGER` | `rm -rf ~`, `dd of=/dev/...`, `chmod -R 777 /`, `curl ... \| sh`, fork bombs | Shows the reasons, requires typing `yes` |

The analyser understands pipes, `&&`, `;`, quoting and command substitution, so
`echo "rm -rf /"` is safe while `ls; rm -rf /` is not.

> **Important:** this is a guard rail, not a sandbox. It is rule-based and can
> miss things. AI models can also be wrong. Always read the command before you
> run it. Commands run with your own user permissions.

## Providers

`shellora setup` has presets for these. You can also enter any
OpenAI-compatible base URL.

| Provider | Base URL | API key |
|---|---|---|
| OpenAI | `https://api.openai.com/v1` | required |
| Groq | `https://api.groq.com/openai/v1` | required |
| OpenRouter | `https://openrouter.ai/api/v1` | required (free `:free` models are listed first and marked) |
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai` | required |
| Ollama (local) | `http://localhost:11434/v1` | not needed |

Model names change often. During `shellora setup` Shellora asks your provider
which models it offers and lets you pick one by number. If a saved model is ever
retired, Shellora notices the "model not found" error, shows the current list and
saves your new choice. You can also run `shellora models` at any time.

Free tiers and limits change too: check your provider's documentation.

You can also configure Shellora with environment variables:
`SHELLORA_API_KEY`, `SHELLORA_BASE_URL`, `SHELLORA_MODEL`.

## Privacy

**Sent to your provider:** your request, a short instruction prompt, your OS and
architecture, your shell name, and the path of your current folder.

**Sent with each request:** your last few requests and commands from the past 30
minutes (so follow-ups work), with secrets masked. Use `--fresh`, `shellora forget`
or `SHELLORA_NO_MEMORY=1` to avoid this.

**Sent only when you use `shellora fix`:** the failed command and the last few
thousand characters of its output, with secrets masked.

**Never sent:** file contents, environment variables, or your shell history.

To stop sharing the current folder path, set `SHELLORA_NO_CWD=1` or
`"share_cwd": false` in the config file. The config file lives at
`~/.config/shellora/config.json` and is created with owner-only permissions. The
result of the last command is kept locally in `~/.local/state/shellora/` (also
owner-only) so that `fix` can use it.

## Development

```bash
git clone https://github.com/Nabil-Official/Shellora
cd Shellora
python -m unittest discover -s tests -v
```

The tests include an end-to-end suite that runs the real CLI against a local
mock API server, so no API key is needed.

## Status and limits

- 1.0.0 is the first public release. It is tested on Termux (Python 3.14) and Linux,
  and the test suite runs on Python 3.9 to 3.14 in GitHub Actions.
- The safety analysis is a guard rail, not a sandbox: it is rule-based and can miss
  things. AI models can also be wrong. Read every command before you run it.
- Commands run with your own user permissions.

## Roadmap

- [x] Ask, review, confirm, run
- [x] Rule-based risk analysis with a hard stop for dangerous commands
- [x] Any OpenAI-compatible provider, including local Ollama
- [x] Impact preview before running a command
- [x] Conversation memory for follow-up requests
- [x] Profiles with automatic backup providers
- [x] `shellora doctor` and first-run guided setup
- [x] `shellora fix`: explain and repair the last failed command
- [x] `shellora explain "<command>"`: break a command down piece by piece
- [ ] History and answer caching
- [ ] Offline fallback for common tasks
- [ ] Multi-step agent mode with per-step approval

## Uninstall

```bash
shellora init --uninstall        # remove the optional shell integration
pip uninstall shellora
rm -rf ~/.config/shellora ~/.local/state/shellora      # your profiles, keys and history
```

## Contributing

Bug reports, new safety rules and provider presets are welcome. See
[CONTRIBUTING.md](CONTRIBUTING.md). Security problems: see [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE) © 2026 Nabil Rahman

---

<div align="center">

Created by **Nabil Rahman** · [NabilTechVerse](https://nabiltechverse.blogspot.com)

</div>
