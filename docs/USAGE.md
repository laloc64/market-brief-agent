# User guide

*[Versión en español](USAGE.es.md)*

market-brief writes a daily brief on funding rates and open interest for BTC, ETH and SOL, checks every figure in it, and can send it to you by Telegram, Slack or email. You do not need to edit any file.

1. [Installation](#installation)
2. [Setup](#setup)
3. [Test the channels](#test-the-channels)
4. [Check everything with doctor](#check-everything-with-doctor)
5. [Write and send a brief](#write-and-send-a-brief)
6. [Schedule it every day](#schedule-it-every-day)
7. [Troubleshooting](#troubleshooting)

Every command explains itself with `--help`.

## Installation

You need Python 3.11 or newer and Git. The brief is made from the database of [funding-scanner](https://github.com/laloc64/funding-scanner), so install both, in sibling folders:

```bash
git clone https://github.com/laloc64/funding-scanner.git
git clone https://github.com/laloc64/market-brief-agent.git
cd market-brief-agent
python3 -m venv .venv
source .venv/bin/activate
pip install -e ../funding-scanner
pip install -e .
```

Collect at least one reading, and then [schedule funding-scanner](https://github.com/laloc64/funding-scanner#running-on-a-schedule) to read every hour, because the brief compares the latest reading with the past 24 hours:

```bash
funding-scanner --db ../funding-scanner/funding.db scan
```

In a new terminal, run `source .venv/bin/activate` again before using `market-brief`, or call it by its path: `.venv/bin/market-brief`.

## Setup

```bash
market-brief setup
```

It asks for each setting. Press Enter to accept the value in brackets, or Ctrl+C to leave without saving. Secrets are not shown while you type or paste them.

| Question | What to answer |
| --- | --- |
| Database | The path of `funding.db`. It is only read, never modified |
| Claude API key | Create one in the [Claude Console](https://platform.claude.com/docs/en/get-api-key). Without it you can still use `run --offline` |
| Claude model | Enter keeps the default |
| Telegram | See below |
| Slack | See below |
| Email | See below |

All channels are optional, and you can use several. Run `setup` again to change something. Answering `n` to a channel removes its saved settings.

**Telegram.** Create a bot with [@BotFather](https://t.me/BotFather) and copy its token. Send any message to your bot, open `https://api.telegram.org/bot<TOKEN>/getUpdates` in a private browser window and copy the number in `"chat":{"id":...}`.

**Slack.** Create an [incoming webhook](https://docs.slack.dev/messaging/sending-messages-using-incoming-webhooks) for the channel you want and copy its URL. It must start with `https://hooks.slack.com/`; any other domain is rejected.

**Email.** You need the SMTP server of your provider, its port (587 or 465), your user and a password. Many services do not accept your normal password: create an app password. For Gmail, the server is `smtp.gmail.com`, the user is your full address, and [app passwords](https://support.google.com/accounts/answer/185833) need 2-step verification. The connection is always encrypted.

### Where the settings are saved

In `~/.config/market-brief/config.toml`, or in `market-brief/config.toml` under `XDG_CONFIG_HOME` if you use that variable. The file holds your secrets in plain text and only your user can read it (mode 600, in a folder with mode 700). Do not share it or commit it.

Environment variables win over the file; the README lists [their names](../README.md#configuration). Remember it if a change made with `setup` seems to have no effect.

## Test the channels

```bash
market-brief test
```

It sends a short message to every configured channel. It does not call Claude, so it is free.

```text
✓ Telegram: test message sent
✗ Slack: the webhook does not work any more: create another one in Slack
```

## Check everything with doctor

```bash
market-brief doctor
```

It checks the settings and their permissions, the database and its hash chain, the API key and the channels, without using the network or changing anything:

```text
✓ Configuration: /home/me/.config/market-brief/config.toml
✓ Permissions: only you can read the file
⚠ Database: /home/me/funding-scanner/funding.db, 4275 readings, the last one 3.20 hours ago
    To fix it: check that funding-scanner is still running: it should read every hour
✓ Hash chain: intact
✓ Claude API key: sk-...WXYZ, from config.toml (not tried: that would use the API)
✓ Model: claude-sonnet-5-6, from config.toml
✓ Telegram: settings complete, from config.toml (`market-brief test` sends a message)

1 warning found.
```

`✗` is a problem and makes the command exit with 1. `⚠` is a warning: the last reading is more than 2 hours old. After 24 hours it becomes a problem.

## Write and send a brief

```bash
market-brief run --offline     # free, from a template
market-brief run               # written by Claude, about $0.04
market-brief run --send        # and sent to every configured channel
```

The report is saved as `reports/YYYY-MM-DD.md`, with the UTC date, in the folder where you are. With `--send`:

- A verified report is sent to every channel. If one channel fails, the others still get it.
- Telegram cannot show tables, so there each row is a line, such as `BTC · Binance: -0.07% (24h avg 4.80%, range -0.07% to 9.21%)`. The figures are the same, and the saved file does not change.
- A report with a figure that is not in the data is never sent. It is saved as `YYYY-MM-DD.unverified.md`, and the channels get a short notice.
- If there is no report, for example because the API did not answer, the channels get a short notice with the reason.

## Schedule it every day

On Linux with systemd:

```bash
market-brief schedule --time 08:10    # local time, 24 hours
market-brief schedule --status        # next run, and result of the last one
market-brief schedule --off           # remove it
```

- **Choose a few minutes past the hour.** funding-scanner reads on the hour, so at 08:10 the 08:00 reading is ready.
- **Save every setting with `setup` first.** The timer does not see the variables of your terminal.
- **Reports are saved under the folder where you run the command.** Run it again if you move the project or its `.venv`.
- **If the computer was off at that time,** the brief is written when it is on again.
- **To run it while you are logged out,** and after a restart before you log in, enable lingering once: `loginctl enable-linger`. The command tells you if you need it.

To see what happened in the last runs:

```bash
journalctl --user -u market-brief.service --since "2 days ago"
```

Without systemd, use cron. Run `crontab -e` and add this line, with your own path:

```cron
10 8 * * * cd ~/market-brief-agent && .venv/bin/market-brief run --send
```

## Troubleshooting

Start with `market-brief doctor`, which says how to fix most problems.

| Message or symptom | What to do |
| --- | --- |
| `there is no Claude API key` | Run `market-brief setup`, or use `run --offline` |
| `the Claude API rejected the API key` | The key was deleted or copied badly. Create another one and run `setup` again |
| `the Claude API refused the request: check your credits…` | Add credits or raise your spend limit in the Claude Console |
| `cannot open … for reading` | The path of the database is wrong. Run `setup` again |
| `is not a funding-scanner database` | You chose another file. The right one is usually called `funding.db` |
| The last reading is old | funding-scanner stopped. Run its `scan` command and check its schedule |
| `Hash chain: broken at row …` | Stored data was changed or damaged. Do not trust reports made from that file; restore a copy or start a new database |
| `Permissions: other users…` | Run the `chmod` command that `doctor` prints |
| `config.toml is not valid TOML` | Correct that line, or delete the file and run `setup` again |
| Telegram: `check the chat id` or `cannot write to this chat` | Send a message to your bot first, or add it to the group. Group ids are negative numbers |
| Slack: `there is no such webhook` | The URL is incomplete. Copy it again from Slack |
| Email: `refused the user or the password` | Use an app password instead of your normal one |
| Email: `could not be encrypted` or `could not connect` | Try the other port: 587 or 465 |
| You got "failed verification" | Claude wrote a figure that is not in the data. Open the `.unverified.md` file, or run `market-brief run --send` again |
| Nothing arrived today | Run `market-brief schedule --status` and look at the journal as shown above. Without an internet connection the notice cannot be sent either |
| A change in `setup` has no effect | An environment variable is winning. `doctor` shows where each value comes from |

To see the technical details of an error, add `--debug` to `run`, `test` or `doctor`. It prints the full traceback in your terminal only, with the secrets hidden. Read it before you share it, because it can include paths of your computer.
