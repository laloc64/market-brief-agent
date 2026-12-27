# Notes for AI coding assistants

Code, tests and docs are written in English. The user guide also has a Spanish version: change `docs/USAGE.md` and `docs/USAGE.es.md` together.

## Non-negotiable rules

- Read-only: open SQLite with a `mode=ro` URI. No free-form SQL, no writes, no order placement.
- The only allowed hosts are `api.anthropic.com`, `api.telegram.org`, `hooks.slack.com` and the SMTP host set in the configuration. Accept a Slack webhook only if it starts with `https://hooks.slack.com/`.
- All math uses `decimal.Decimal`, never `float`. Timestamps are timezone-aware UTC.
- The Claude API key, the Telegram bot token, the Slack webhook and the SMTP password are secrets. They come only from the environment or from `config.toml`, and are saved only in that file (mode 600, folder 700). Never print, log or put them in an error message; show them masked with `config.shown`. `.env` stays in `.gitignore`.
- Failure notices are short: no tracebacks, raw API responses or secrets. Where an error is handled, log it with `logger.debug(..., exc_info=True)`: only `--debug` shows it, in a terminal and with the secrets hidden.
- Tests never touch the network, spend API credits or read the real configuration: use the fake client and the isolated environment in `tests/conftest.py`. Every new secret gets a leak test.

## Design

- Reuse funding-scanner (`annualized_pct`, `CostModel`, `all_opportunities`, hash-chain check, Telegram sender). Never copy its formulas or modify it from here.
- `ReadOnlyStore` must not run the DDL of `SnapshotStore`, and every inherited write method must raise.
- Settings come from environment variables, then `config.toml` (under `XDG_CONFIG_HOME` or `~/.config`), then defaults. Add new ones to `SETTINGS` in `config.py`.
- Delivery channels are subclasses of `Channel` in `channels.py`. They raise only `ChannelError`, with a message that is safe to print.
- Telegram gets the verified report as HTML from `telegram.py`, which copies every figure as written. Send it only if `verify_figures` finds the same total and nothing unverified; otherwise send the original Markdown. Never cut a tag or a table row between messages.
- `schedule` only touches `market-brief.service` and `market-brief.timer` in the user's systemd folder. Tests use the simulated systemd in `tests/test_schedule.py`, never the real one.
- Tools are predefined queries with validated parameters. They return JSON with numbers as text (percentages with 2 decimals).
- Never force tools: use `tool_choice` `auto`, because recent models reject forced tool use.
- The agent loop is limited to 8 turns and a token budget. The default model is `claude-sonnet-5-6`; the `model` setting overrides it.
- Every figure in a report comes from a tool, missing data is stated, and reports never give investment advice.
- If verification fails, save the report as `reports/YYYY-MM-DD.unverified.md`, exit with an error and never send it. `run --send` sends a short notice instead, also when there is no report.

## The verifier belongs to the author

`src/market_brief/verify.py` is written by the repository owner by hand. Do not modify it, and do not change, weaken, skip or xfail `tests/test_verify.py`, without asking the owner first. If one of its tests fails, report it instead of fixing it.

## Before finishing a change

Run `ruff check . && ruff format --check . && pytest`. Do not add a git remote or push unless the owner asks.
