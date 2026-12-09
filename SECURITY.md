# Security policy

Shellora asks an AI model for shell commands and can run them on your machine,
so security reports are taken seriously.

## Supported versions

| Version | Supported |
|---|---|
| 1.x | yes |

## Reporting a vulnerability

Please **do not** open a public issue with exploit details.

Use GitHub's private reporting instead: open the **Security** tab of this
repository and choose **Report a vulnerability**. Describe what you found, the
steps to reproduce it, and the version (`shellora --version`).

This is a one-person open-source project, so replies are best effort. Reports are
acknowledged as soon as possible and fixed before details are made public.

## What counts as a security issue

- A command that Shellora labels `SAFE` but that clearly destroys data or runs
  attacker-controlled code (a **safety bypass**).
- Anything that runs a command **without** the confirmation prompt, or that lets
  text from a model, a file or a command's output skip the prompt.
- The **impact preview** modifying files (it must only read).
- An API key being written to a world-readable file, printed, logged, or sent to
  the wrong host.
- Secrets that should be masked before `fix` or conversation memory send text to
  a provider, but are not.
- The shell integration (`init --install` / `--uninstall`) editing anything other
  than its own marked block.

## What is not a vulnerability

- A wrong or unhelpful suggestion from the AI model that you confirmed yourself.
- A risky command the rule-based analyser does not know yet. It is a guard rail,
  not a sandbox. Please still report it as a normal issue, with a test if you can:
  new rules are welcome.
