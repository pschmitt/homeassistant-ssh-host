# Agent instructions

## Project

Home Assistant integration that stores SSH hosts as devices and shares one
asyncssh connection per host with automations (`ssh_host.execute`) and with
other integrations (`client.py`).

## Working in this repository

- `client.py` and `docs/developers.md` are a public API used by other
  integrations: keep them backwards compatible and update the doc with them.
- Never store or log secrets outside the config entry; diagnostics redact the
  password, passphrase and pasted key.
- Keep `strings.json` and `translations/en.json` identical.
- Before changing CI, check [pschmitt/ci-workflows](https://github.com/pschmitt/ci-workflows).

## Validation

- Run `uvx ruff check .` and `uvx ruff format --check .` for Python changes.
- CI runs Hassfest and the shared Ruff checks.
