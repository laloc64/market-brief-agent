"""Command line: ``market-brief setup``, ``run`` and ``tools``."""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path

import anthropic
from funding_scanner.alerts import Sender, send_telegram

from .agent import AgentError, ClaudeClient, run_agent
from .config import DEFAULT_DB, Config, ConfigError, load_config
from .db import ReadOnlyStore, StoreError
from .offline import TOP_N, OfflineError, build_offline_report
from .report import add_footer, save_report, split_message
from .tools import BASES, MAX_HOURS, Toolbox
from .verify import verify_figures
from .wizard import is_interactive, run_setup

ClientFactory = Callable[[str], ClaudeClient]

CLAUDE_API = "https://api.anthropic.com"


def make_client(api_key: str) -> ClaudeClient:
    # Both are explicit so the SDK never falls back to other credentials, and never sends the key
    # to the host in ANTHROPIC_BASE_URL.
    return anthropic.Anthropic(api_key=api_key, base_url=CLAUDE_API)


def _hours(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= MAX_HOURS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_HOURS}")
    return int(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="market-brief",
        description="Daily brief on funding rates and open interest, with verified figures.",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--db",
        type=Path,
        help="funding-scanner database, opened read-only "
        f"(default: the one chosen in setup, or {DEFAULT_DB})",
    )
    shared.add_argument(
        "--hours",
        type=_hours,
        default=24,
        help=f"funding history window, 1 to {MAX_HOURS} (default: %(default)s)",
    )

    commands.add_parser(
        "setup",
        help="choose the database, API key, model and channels",
        description="Ask for the database, the Claude API key, the model and where to send the "
        "reports, and save the answers in ~/.config/market-brief/config.toml (or under "
        "XDG_CONFIG_HOME), readable only by you. Run it again to change something. "
        "Environment variables win over the file.",
    )
    run_command = commands.add_parser("run", parents=[shared], help="write the brief")
    run_command.add_argument(
        "--offline", action="store_true", help="use a template instead of the Claude API"
    )
    run_command.add_argument(
        "--out", type=Path, help="report file (default: reports/YYYY-MM-DD.md, UTC date)"
    )
    run_command.add_argument(
        "--telegram", action="store_true", help="also send the brief to Telegram once verified"
    )
    commands.add_parser("tools", parents=[shared], help="print the output of every tool")
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    client_factory: ClientFactory = make_client,
    sender: Sender = send_telegram,
    now: datetime | None = None,
) -> int:
    """Run one command. Returns 0 on success, 1 on failure and 2 on wrong usage."""
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    now = now or datetime.now(UTC)
    try:
        if args.command == "setup":
            if not is_interactive():
                return _fail("setup asks questions, so it needs an interactive terminal", 2)
            return run_setup(env)
        config = load_config(env)
        args.db = args.db or config.db
        if args.command == "tools":
            return _tools(args, now)
        return _run(args, config, client_factory, sender, now)
    except ConfigError as exc:
        return _fail(str(exc), 2)
    except (StoreError, OfflineError, AgentError, OSError) as exc:
        return _fail(str(exc))


def _fail(message: str, code: int = 1) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def _run(
    args: argparse.Namespace,
    config: Config,
    client_factory: ClientFactory,
    sender: Sender,
    now: datetime,
) -> int:
    # Check everything that can be wrong before spending API credits.
    api_key = config["anthropic_api_key"]
    if not args.offline and not api_key:
        return _fail(
            "there is no Claude API key: run `market-brief setup`, set ANTHROPIC_API_KEY, "
            "or use --offline to run without the API",
            2,
        )
    credentials = (config["telegram.bot_token"], config["telegram.chat_id"])
    if args.telegram and not all(credentials):
        return _fail(
            "--telegram needs a bot token and a chat id: run `market-brief setup`, "
            "or set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID",
            2,
        )
    out = args.out or Path("reports") / f"{now:%Y-%m-%d}.md"
    if out.resolve() == args.db.resolve():
        return _fail("--out cannot be the database", 2)

    with ReadOnlyStore(args.db) as store:
        toolbox = Toolbox(store, now)
        if args.offline:
            report, tool_results = build_offline_report(toolbox, args.hours)
        else:
            model = config["model"]
            outcome = run_agent(client_factory(api_key), toolbox, now, args.hours, model)
            report, tool_results = outcome.report, outcome.tool_results
            print(
                f"{model}: {outcome.turns} turns, {outcome.input_tokens} input tokens "
                f"({outcome.cached_tokens} from cache), {outcome.output_tokens} output tokens.",
                file=sys.stderr,
            )

    result = verify_figures(report, tool_results)
    report = add_footer(report, result)
    path = save_report(report, out, result)
    print(f"Report written to {path} (verified figures: {result.verified}/{result.total}).")
    if result.unverified:
        return _fail(f"figures not found in the tool results: {', '.join(result.unverified)}")
    if args.telegram:
        return _send(report, credentials, sender)
    return 0


def _send(report: str, credentials: tuple[str, str], sender: Sender) -> int:
    messages = split_message(report)
    for number, message in enumerate(messages, start=1):
        try:
            sender(*credentials, message)
        except Exception:
            # No details: the error of a failed request can include the URL, which has the token.
            return _fail(
                f"Telegram message {number} of {len(messages)} was not sent "
                "(check the token, the chat id and your connection)"
            )
    print(f"Report sent to Telegram ({len(messages)} messages).")
    return 0


def _tools(args: argparse.Namespace, now: datetime) -> int:
    calls = [
        ("get_latest_snapshot", {}),
        *(("get_funding_history", {"base": base, "hours": args.hours}) for base in BASES),
        ("get_top_opportunities", {"top_n": TOP_N}),
        ("get_data_health", {}),
    ]
    failed = False
    with ReadOnlyStore(args.db) as store:
        toolbox = Toolbox(store, now)
        for name, tool_input in calls:
            result = toolbox.run(name, tool_input)
            print(f"## {name} {json.dumps(tool_input)}")
            if result.is_error:
                failed = True
                print(f"error: {result.content}")
            else:
                print(json.dumps(json.loads(result.content), indent=2))
            print()
    return 1 if failed else 0


def run() -> None:
    sys.exit(main())
