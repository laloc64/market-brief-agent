# market-brief-agent

[![CI](https://github.com/laloc64/market-brief-agent/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/laloc64/market-brief-agent/actions/workflows/ci.yml)
[![Python 3.11–3.15](https://img.shields.io/badge/python-3.11%E2%80%933.15-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**LLMs make up numbers in financial reports. This AI agent writes a daily crypto market brief with Claude, and ordinary code blocks the report if any figure does not match the data.**

![A real run: Claude writes the brief and the program verifies 92 of 92 figures. Below, the five steps from the database to the published report.](docs/images/cover.png)

<p align="center">
  <img src="docs/images/telegram-phone.png" height="560" align="top" alt="The daily report in Telegram on a phone: the summary and the first funding lines, with bold headings.">
  <img src="docs/images/telegram.png" height="560" align="top" alt="The same report in Telegram Desktop: the summary, funding by asset and exchange, and open interest.">
</p>
<p align="center"><em>Excerpt from the daily report written by Claude, as it arrives in Telegram on a phone and on a computer.</em></p>

## Results

- **92/92 and 89/89 figures verified** in two real reports written by Claude on 2026-12-26.
- **About $0.04 per report**, [calculated from the tokens of one run](#cost-per-report).
- **531 automated tests**, which also run in CI on Python 3.11 to 3.15.

## How it works

1. **Collect.** [funding-scanner](https://github.com/laloc64/funding-scanner) saves funding rates and open interest from Binance, Bybit, OKX and Hyperliquid in a database.
2. **Query.** Claude chooses which of four fixed tools to call. They return figures already calculated by ordinary code.
3. **Write.** Claude writes the brief on BTC, ETH and SOL, and is told to copy each figure exactly, never to calculate one.
4. **Check.** A program compares every percentage, dollar amount and decimal in the text with what the tools returned.
5. **Deliver.** If they all match, the report is saved and, if you want, sent by Telegram, Slack or email. If one does not, the report is marked as unverified and never sent.

## Why it's safe

- **Read-only.** The database is opened in read-only mode, and the program has no code to place orders.
- **Fixed tools.** Claude can only run four predefined queries with validated inputs. It cannot write its own SQL.
- **Independent verifier.** Ordinary code, not another AI, checks the figures. See [how it works](#how-verification-works) and [what it cannot detect](#limitations).
- **Protected secrets, fixed destinations.** Keys and passwords are never logged or printed in full. The program connects only to the Claude API, Telegram, Slack and your own email server.

**To run it,** go to the [quick start](#quick-start) or the full user guide in [English](docs/USAGE.md) or [Spanish](docs/USAGE.es.md). The rest of this page is the technical detail.

## Example output

A report made with `--offline` from real readings on 2026-12-25. Its summary:

> - Highest annualized funding: 10.95% (BTC on binanceusdm, BTC on hyperliquid).
> - Lowest annualized funding: -5.08% (SOL on bybit).
> - Largest reported open interest: BTC on binanceusdm with $5,749,189,283.

<details>
<summary>Full report</summary>

````markdown
# Funding and open interest brief: 2026-12-25

Created at 19:15 UTC from stored readings, without an AI model.

## Summary

- Highest annualized funding: 10.95% (BTC on binanceusdm, BTC on hyperliquid).
- Lowest annualized funding: -5.08% (SOL on bybit).
- Largest reported open interest: BTC on binanceusdm with $5,749,189,283.

## Data health

- Stored rows: 3951.
- Last reading: 2026-12-25 19:00 UTC, 0.25 hours before this report.
- Hash chain: intact.

## Current funding and open interest

| Asset | Exchange | Funding APR | Paid every | Open interest | Read at |
| --- | --- | --- | --- | --- | --- |
| BTC | binanceusdm | 10.95% | 8 h | $5,749,189,283 | 2026-12-25 19:00 UTC |
| BTC | bybit | 0.92% | 8 h | $3,517,164,636 | 2026-12-25 19:00 UTC |
| BTC | hyperliquid | 10.95% | 1 h | $2,473,834,421 | 2026-12-25 19:00 UTC |
| BTC | okx | 3.43% | 8 h | $1,728,494,775 | 2026-12-25 19:00 UTC |
| ETH | binanceusdm | 2.09% | 8 h | $4,392,755,809 | 2026-12-25 19:00 UTC |
| ETH | bybit | -4.46% | 8 h | $1,317,499,846 | 2026-12-25 19:00 UTC |
| ETH | hyperliquid | 4.44% | 1 h | $1,030,324,207 | 2026-12-25 19:00 UTC |
| ETH | okx | -2.25% | 8 h | $1,103,278,427 | 2026-12-25 19:00 UTC |
| SOL | binanceusdm | 5.80% | 8 h | $594,747,568 | 2026-12-25 19:00 UTC |
| SOL | bybit | -5.08% | 8 h | $342,471,900 | 2026-12-25 19:00 UTC |
| SOL | hyperliquid | 1.74% | 1 h | $299,420,494 | 2026-12-25 19:00 UTC |
| SOL | okx | -2.07% | 8 h | $174,906,937 | 2026-12-25 19:00 UTC |

## Funding over the last 24 hours

| Asset | Exchange | Readings | Average APR | Lowest APR | Highest APR |
| --- | --- | --- | --- | --- | --- |
| BTC | all | 96 | 6.36% | -13.30% | 10.95% |
| BTC | binanceusdm | 24 | 10.01% | 5.72% | 10.95% |
| BTC | bybit | 24 | 5.90% | -0.92% | 10.95% |
| BTC | okx | 24 | 1.27% | -3.69% | 3.43% |
| BTC | hyperliquid | 24 | 8.26% | -13.30% | 10.95% |
| ETH | all | 96 | 2.38% | -17.37% | 10.95% |
| ETH | binanceusdm | 24 | 4.95% | -1.51% | 10.95% |
| ETH | bybit | 24 | 2.87% | -5.58% | 10.95% |
| ETH | okx | 24 | -0.33% | -5.43% | 2.73% |
| ETH | hyperliquid | 24 | 2.04% | -17.37% | 10.95% |
| SOL | all | 96 | 6.15% | -24.12% | 10.95% |
| SOL | binanceusdm | 24 | 9.43% | 3.74% | 10.95% |
| SOL | bybit | 24 | 7.55% | -5.08% | 10.95% |
| SOL | okx | 24 | 3.98% | -2.10% | 10.95% |
| SOL | hyperliquid | 24 | 3.65% | -24.12% | 10.95% |

## Opportunities net of costs

Showing 5 of 11, best net APR first. Costs assume 0.10% per spot fill, 0.05% per perpetual fill and a position held for 30 days. Slippage, margin and liquidation risk are not included.

| Type | Asset | Short perp on | Long leg | Gross APR | Costs | Net APR |
| --- | --- | --- | --- | --- | --- | --- |
| spread | SOL | binanceusdm | bybit | 10.88% | 2.43% | 8.44% |
| spread | BTC | hyperliquid | bybit | 10.03% | 2.43% | 7.60% |
| carry | BTC | binanceusdm | spot | 10.95% | 3.65% | 7.30% |
| carry | BTC | hyperliquid | spot | 10.95% | 3.65% | 7.30% |
| spread | ETH | hyperliquid | bybit | 8.90% | 2.43% | 6.46% |

_Funding rates are a snapshot and change every period; estimates assume the current rate holds. Not financial advice._

Verified figures: 90/90
````

</details>

## Why

Language models write good summaries but can misquote a number, and one wrong figure makes a market report useless. This project separates the two jobs: the model never calculates and never sees the database, only the results of four tools, and a deterministic verifier rejects the report if a figure is not in those results.

It reads the SQLite database of [funding-scanner](https://github.com/laloc64/funding-scanner), which collects readings from Binance, Bybit, OKX and Hyperliquid. Claude decides which predefined queries to run and writes the text; ordinary code does the math and the checking.

## Features

- **Tool-using agent** built on the official Claude API Python SDK, with limits on turns and tokens.
- **Verified figures:** every report ends with `Verified figures: N/N`, and the command fails if any figure has no source.
- **Read-only by construction:** SQLite is opened with `mode=ro`, and there is no free-form SQL and no order placement.
- **Offline mode:** the same data in a fixed template, without an API key or any cost.
- **Data health in every brief:** age of the last reading, missing values and whether funding-scanner's hash chain is intact.
- **Optional delivery by Telegram, Slack and email**, only for verified reports. If there is no report to trust, it sends a short notice instead. Telegram has no headings or tables, so there each table row becomes a short line.

## How verification works

1. While the agent runs, the program keeps the raw result of every successful tool call.
2. `verify_figures` extracts the figures from the finished report: numbers with `%` or the word "percent", with `$` or with decimals.
3. Each figure is normalized (`$5,749,189,283` becomes `5749189283`) and compared by exact decimal value with the numbers in the tool results.
4. The report gets the footer `Verified figures: N/N`.

The comparison is strict on purpose. With `10.95` in the data, `10.9%`, `11%` and `-10.95%` all fail, and so does any abbreviated amount, such as `$5.75B` or `$10.95 billion`, because the tools never return amounts that way. Digits inside a timestamp are not evidence.

If a figure has no match, the report is saved as `reports/YYYY-MM-DD.unverified.md` instead of the normal name, the figures are listed on stderr and the command exits with 1. That report is never sent: `--send` sends a notice that says how many figures failed, without quoting them.

The Telegram version is made from the verified report by ordinary code, which copies every figure as written. It is checked again before sending: `verify_figures` must find the same number of figures and all of them in the data. If not, Telegram gets the original Markdown.

## Architecture

```text
funding.db ──(mode=ro)──> ReadOnlyStore ──> 4 tools ──┬──> agent loop <──> Claude API
                                                      └──> offline template
                                                                 │
          report + tool results ──> verify_figures ──> reports/YYYY-MM-DD.md ──> channels
```

```text
src/market_brief/
  config.py    settings: environment, then config.toml, then defaults
  wizard.py    market-brief setup
  doctor.py    market-brief doctor
  schedule.py  market-brief schedule, with a systemd user timer
  debug.py     tracebacks for --debug, without secrets
  channels.py  where reports are sent: Telegram, Slack and email
  telegram.py  the report in Telegram's HTML, with tables as lines
  db.py        funding-scanner's store, reopened read-only
  tools.py     the four tools: schemas, input validation and execution
  prompts.py   system prompt and daily request
  agent.py     the loop: call Claude, run tools, return results, stop at the limits
  offline.py   the template report
  verify.py    checks each figure against the tool results
  report.py    footer, file names, notices and splitting of long messages
  cli.py       command-line interface
docs/          user guide in English and Spanish
tests/         offline tests with sample data and a fake API client
```

### Tools

| Tool | Returns |
| --- | --- |
| `get_latest_snapshot()` | Latest funding, mark price and open interest per exchange and asset |
| `get_funding_history(base, hours, exchange?)` | Average, minimum and maximum funding APR over up to 168 hours |
| `get_top_opportunities(top_n)` | Best carry and spread positions net of fees, up to 10 |
| `get_data_health()` | Row count, last reading and state of the hash chain |

The tools return JSON with numbers as text, computed with `Decimal`. Annualization, costs, ranking and the hash-chain check are imported from funding-scanner instead of rewritten. A bad call, such as `hours=500` or an unknown tool, goes back to Claude as a tool result with `is_error: true`, so it can correct itself.

### Agent loop

`agent.py` calls `messages.create` and runs the requested tools while `stop_reason` is `tool_use`. It uses `tool_choice: auto`, because recent models reject forced tool calls. The loop stops after 8 turns or 150,000 tokens. If the model is cut off, refuses or reaches a limit, no report is saved. API errors are explained in the program's own words, never with the original answer.

## Cost per report

**About $0.04 per report** with the default model, `claude-sonnet-5-6`. `--offline` costs nothing.

This comes from one real run on 2026-12-26, which took 2 turns and had 92/92 figures verified:

| Tokens | Count | Price per million | Cost |
|---|---:|---:|---:|
| Input, not read from cache | 6,594 | $2.50 | $0.0165 |
| Input, read from cache | 2,225 | $0.10 | $0.0002 |
| Output | 2,191 | $10.00 | $0.0219 |
| **Total** | | | **$0.0386** |

Prices are from Anthropic's [pricing page](https://platform.claude.com/docs/en/about-claude/pricing), read on 2026-12-26. The first row uses the price of writing to the 5-minute cache, because the program does not count cache writes separately. At the normal input price of $2.00, the total would be $0.0353, so the real cost is between the two.

Each run prints the tokens it used. The cost changes with the number of turns and the length of the report.

## Quick start

This is the short version. The [user guide](docs/USAGE.md) ([en español](docs/USAGE.es.md)) covers setup, channels, scheduling and troubleshooting.

Requires Python 3.11 or newer. funding-scanner is not on PyPI, so clone it next to this repository and install it first:

```bash
git clone https://github.com/laloc64/funding-scanner.git ../funding-scanner
python3 -m venv .venv
source .venv/bin/activate
pip install -e ../funding-scanner
pip install -e ".[dev]"

funding-scanner --db ../funding-scanner/funding.db scan      # collect at least one reading
market-brief run --db ../funding-scanner/funding.db --offline
```

To let Claude write the brief, save your settings once and drop the options:

```bash
market-brief setup
market-brief doctor        # check the settings and the database
market-brief run
```

`setup` asks for the database, the Claude API key, the model and, if you want, a Telegram bot, a Slack [incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks) and an email account. It hides secrets while you type them and masks them in its summary.

### Configuration

Each setting comes from the first place that has it: an environment variable, the configuration file, or the default.

| Setting | Environment variable | Default |
| --- | --- | --- |
| `db` | `MARKET_BRIEF_DB` | `../funding-scanner/funding.db` |
| `anthropic_api_key` | `ANTHROPIC_API_KEY` | |
| `model` | `MARKET_BRIEF_MODEL` | `claude-sonnet-5-6` |
| `telegram.bot_token` | `TELEGRAM_BOT_TOKEN` | |
| `telegram.chat_id` | `TELEGRAM_CHAT_ID` | |
| `slack.webhook_url` | `SLACK_WEBHOOK_URL` | |
| `email.host` | `MARKET_BRIEF_SMTP_HOST` | |
| `email.port` | `MARKET_BRIEF_SMTP_PORT` | `587` |
| `email.user` | `MARKET_BRIEF_SMTP_USER` | |
| `email.password` | `MARKET_BRIEF_SMTP_PASSWORD` | |
| `email.from` | `MARKET_BRIEF_EMAIL_FROM` | |
| `email.to` | `MARKET_BRIEF_EMAIL_TO` | |

The file is `~/.config/market-brief/config.toml`, or `market-brief/config.toml` under `XDG_CONFIG_HOME` if that variable is set. **It stores the secrets in plain text**, protected only by its permissions: 600 for the file and 700 for its folder. To keep them out of it, skip those questions and use environment variables; `.env.example` lists them. Secrets are never printed in full or logged, and they are sent only to the service they belong to.

## Commands

| Command | What it does |
| --- | --- |
| `market-brief setup` | Asks for the settings and saves them |
| `market-brief test` | Sends a test message to every configured channel and says which ones worked, without calling Claude |
| `market-brief doctor` | Checks the configuration, its permissions, the database, the API key and the channels, and says how to fix each problem |
| `market-brief run` | Writes the brief to `reports/YYYY-MM-DD.md` (UTC date) |
| `market-brief schedule --time HH:MM` | Runs `run --send` every day at that time; `--status` shows the next run and `--off` removes it |
| `market-brief tools` | Prints the output of every tool, for debugging |

`run` and `tools` accept `--db PATH`, which wins over the configured database, and `--hours N`, the funding history window from 1 to 168 (default 24). `run` also accepts:

| Option | Effect |
| --- | --- |
| `--offline` | Builds the report from a template, without calling the API |
| `--out FILE` | Writes the report somewhere else |
| `--send` | Sends the verified report to every configured channel; if verification fails or there is no report, sends a short notice instead |
| `--telegram` | Sends the verified report only to Telegram, and never a notice |

`run`, `test` and `doctor` accept `--debug`, which prints the full traceback of any error with the secrets hidden. It works only in a terminal, so tracebacks never reach a notice, a channel or a log.

Exit codes: 0 when the report is written, verified and, if asked, sent; 1 when something failed, including one channel; 2 for wrong usage.

## Running on a schedule

On Linux with systemd, one command writes and sends the brief every day at the same local time:

```bash
market-brief schedule --time 08:10
market-brief schedule --status      # next run, and the result of the last one
market-brief schedule --off
```

It installs a user timer that runs `market-brief run --send` with the settings saved by `market-brief setup`; the timer does not see the variables of your terminal. Reports are saved under the folder where you ran the command. If the computer was off at that time, the brief is written when it is on again. The timer needs an open session unless lingering is enabled, and the command says how to enable it.

Choose a time a few minutes after funding-scanner collects its readings. Without systemd, use cron:

```cron
10 8 * * * cd ~/market-brief-agent && .venv/bin/market-brief run --send
```

## Development

```bash
ruff check . && ruff format --check .
pytest
```

The tests use funding-scanner's sample data and a fake API client. They block network connections, so they never spend API credits. CI runs the same checks on Python 3.11 to 3.15.

## Limitations

- **The verifier compares values, not units or meaning.** A figure passes if any tool returned the same number, even for something else: "8% funding" is accepted when a contract pays funding every 8 hours, because the tools returned an 8. "Verified" means that the number exists in the data, not that the sentence around it is right.
- **Plain whole numbers are not checked,** such as "24 readings", and neither are numbers written as words.
- **The text can still be wrong.** The prompt forbids advice, predictions and unsupported causes, but only the figures are checked by code.
- **It is as fresh as the database.** The agent never contacts an exchange, so check the time of the last reading in each report.
- **Some data is missing at the source.** An exchange may not report its open interest; the tools return an empty value instead of an estimate, and the offline report names those pairs.
- **Funding is a snapshot.** Annualized figures assume the current rate holds, and net figures include only trading fees, not slippage, margin or liquidation risk.
- **The hash chain cannot reveal rows deleted from the end** of the database. See funding-scanner's README.

This tool is for research and education. It is not financial advice.

## License

[MIT](LICENSE)
