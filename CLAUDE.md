# Notes for AI coding assistants

Code, tests and docs are written in English.

## Non-negotiable rules

- Read-only: open SQLite with a `mode=ro` URI. No free-form SQL, no writes, no order placement.
- No network except the Claude API and, with `--telegram`, the Telegram Bot API.
- All math uses `decimal.Decimal`, never `float`. Timestamps are timezone-aware UTC.
- `ANTHROPIC_API_KEY` comes only from the environment. Never print, log or store it. `.env` stays in `.gitignore`.
- Tests never touch the network or spend API credits: use the fake client in `tests/conftest.py`.

## Design

- Reuse funding-scanner (`annualized_pct`, `CostModel`, `all_opportunities`, hash-chain check, Telegram sender). Never copy its formulas or modify it from here.
- `ReadOnlyStore` must not run the DDL of `SnapshotStore`, and every inherited write method must raise.
- Tools are predefined queries with validated parameters. They return JSON with numbers as text (percentages with 2 decimals).
- Never force tools: use `tool_choice` `auto`, because recent models reject forced tool use.
- The agent loop is limited to 8 turns and a token budget. The default model is `claude-sonnet-5-6`; `MARKET_BRIEF_MODEL` overrides it.
- Every figure in a report comes from a tool, missing data is stated, and reports never give investment advice.
- If verification fails, save the report as `reports/YYYY-MM-DD.unverified.md`, exit with an error and do not send it to Telegram.

## The verifier belongs to the author

`src/market_brief/verify.py` is implemented by the repository owner by hand. Do not implement `verify_figures`, and do not weaken, skip or xfail `tests/test_verify.py` to make it pass.

## Before finishing a change

Run `ruff check . && ruff format --check . && pytest`. Do not add a git remote or push unless the owner asks.

Until the owner implements `verify_figures`, `tests/test_verify.py` is expected to fail. In that case run `pytest --deselect tests/test_verify.py` for everything else, and tell the owner the state of `test_verify.py` without trying to fix it.
