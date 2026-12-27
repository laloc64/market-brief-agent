"""Command line: the ``market-brief`` program and its subcommands."""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from contextlib import nullcontext
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import anthropic

from . import schedule
from .agent import AgentError, ClaudeClient, run_agent
from .channels import Channel, ChannelError, FigureCheck, Telegram, configured_channels
from .config import DEFAULT_DB, Config, ConfigError, load_config
from .db import ReadOnlyStore, StoreError
from .debug import show_tracebacks
from .doctor import run_doctor
from .offline import TOP_N, OfflineError, build_offline_report
from .report import add_footer, no_report_notice, save_report, unverified_notice
from .tools import BASES, MAX_HOURS, Toolbox
from .verify import VerificationResult, verify_figures
from .wizard import is_interactive, run_setup

logger = logging.getLogger(__name__)

ClientFactory = Callable[[str], ClaudeClient]

CLAUDE_API = "https://api.anthropic.com"
TEST_MESSAGE = "market-brief test message\n\nThis channel works: your reports can arrive here."


class UsageError(Exception):
    """The command cannot start: something is missing or contradictory."""


class MissingKeyError(UsageError):
    """There is no Claude API key and the report needs one."""


def make_client(api_key: str) -> ClaudeClient:
    # Both are explicit so the SDK never falls back to other credentials, and never sends the key
    # to the host in ANTHROPIC_BASE_URL.
    return anthropic.Anthropic(api_key=api_key, base_url=CLAUDE_API)


def _hours(value: str) -> int:
    if not value.isdecimal() or not 1 <= int(value) <= MAX_HOURS:
        raise argparse.ArgumentTypeError(f"must be a whole number from 1 to {MAX_HOURS}")
    return int(value)


def _time(value: str) -> str:
    match = re.fullmatch(r"([01]?[0-9]|2[0-3]):([0-5][0-9])", value)
    if not match:
        raise argparse.ArgumentTypeError("must be a time from 00:00 to 23:59, such as 08:10")
    return f"{int(match[1]):02}:{match[2]}"


class _HelpFormatter(argparse.HelpFormatter):
    """Wrap the text as usual, but keep the lines of the examples."""

    def _fill_text(self, text: str, width: int, indent: str) -> str:
        if text.startswith("examples:"):
            return text
        return super()._fill_text(text, width, indent)


def _examples(*lines: str) -> str:
    return "\n  ".join(("examples:", *lines))


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="market-brief",
        description="Daily brief on funding rates and open interest, with verified figures. "
        "Start with `setup`, check it with `doctor` and `test`, and then use `run`.",
        formatter_class=_HelpFormatter,
        epilog=_examples(
            "market-brief setup                    save your settings",
            "market-brief run                      write today's brief",
            "market-brief schedule --time 08:10    write and send it every day",
            "market-brief run --help               options of one command",
        ),
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    debug = argparse.ArgumentParser(add_help=False)
    debug.add_argument(
        "--debug",
        action="store_true",
        help="show the full traceback of any error, in this terminal only and without secrets",
    )
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument(
        "--db",
        type=Path,
        metavar="FILE",
        help="funding-scanner database, opened read-only "
        f"(default: the one chosen in setup, or {DEFAULT_DB})",
    )
    shared.add_argument(
        "--hours",
        type=_hours,
        default=24,
        metavar="N",
        help=f"funding history window, 1 to {MAX_HOURS} (default: %(default)s)",
    )

    def add(name: str, summary: str, description: str, examples: str, *parents: Any) -> Any:
        return commands.add_parser(
            name,
            parents=parents,
            help=summary,
            description=description,
            epilog=examples,
            formatter_class=_HelpFormatter,
        )

    add(
        "setup",
        "choose the database, API key, model and channels",
        "Ask for the database, the Claude API key, the model and where to send the reports "
        "(Telegram, Slack or email, all optional), and save the answers in "
        "~/.config/market-brief/config.toml (or under XDG_CONFIG_HOME), readable only by you. "
        "Run it again to change something: Enter keeps each saved value. Environment variables "
        "win over the file.",
        _examples("market-brief setup"),
    )
    add(
        "test",
        "send a test message to every configured channel",
        "Send a short test message to every configured channel and say which ones worked. It "
        "does not call the Claude API or read the database.",
        _examples("market-brief test", "market-brief test --debug"),
        debug,
    )
    add(
        "doctor",
        "check the configuration, database, API key and channels",
        "Check the configuration and its permissions, the database and its hash chain, the API "
        "key and the channels, and say how to fix each problem. It only reads: it does not use "
        "the network, so use `market-brief test` to try the channels.",
        _examples("market-brief doctor", "market-brief doctor --debug"),
        debug,
    )
    run_command = add(
        "run",
        "write the brief, and send it if you ask",
        "Write the brief, check every figure in it against the data and save it. A report with "
        "unverified figures is saved as YYYY-MM-DD.unverified.md, is never sent, and makes the "
        "command fail.",
        _examples(
            "market-brief run                      write it with Claude",
            "market-brief run --offline            use a template, free and without a key",
            "market-brief run --send               also send it to every channel",
            "market-brief run --hours 72 --out weekend.md",
        ),
        shared,
        debug,
    )
    run_command.add_argument(
        "--offline", action="store_true", help="use a template instead of the Claude API"
    )
    run_command.add_argument(
        "--out",
        type=Path,
        metavar="FILE",
        help="report file (default: reports/YYYY-MM-DD.md, UTC date)",
    )
    delivery = run_command.add_mutually_exclusive_group()
    delivery.add_argument(
        "--send",
        action="store_true",
        help="send the brief to every configured channel once verified, or a short notice if "
        "it fails verification or cannot be written",
    )
    delivery.add_argument(
        "--telegram", action="store_true", help="send the brief only to Telegram once verified"
    )
    schedule_command = add(
        "schedule",
        "write and send the brief every day at the same time",
        "Install a systemd user timer that runs `market-brief run --send` once a day. It uses "
        "the settings saved by `market-brief setup`, because it does not see the variables of "
        "your terminal, and saves the reports under the folder where you run this. If the "
        "computer is off at that time, it runs when it is on again.",
        _examples(
            "market-brief schedule --time 08:10    install it, or change the time",
            "market-brief schedule --status        show the next run",
            "market-brief schedule --off           remove it",
        ),
    )
    action = schedule_command.add_mutually_exclusive_group(required=True)
    action.add_argument(
        "--time", type=_time, metavar="HH:MM", help="install or change it; local time, 24 hours"
    )
    action.add_argument("--off", action="store_true", help="remove it")
    action.add_argument("--status", action="store_true", help="show the next run")
    add(
        "tools",
        "print the output of every tool, for debugging",
        "Print what each of the agent's tools returns, which is all the data Claude can see. It "
        "does not call the Claude API.",
        _examples("market-brief tools", "market-brief tools --hours 72"),
        shared,
    )
    return parser


def main(
    argv: Sequence[str] | None = None,
    env: Mapping[str, str] | None = None,
    client_factory: ClientFactory = make_client,
    now: datetime | None = None,
) -> int:
    """Run one command. Returns 0 on success, 1 on failure and 2 on wrong usage."""
    args = build_parser().parse_args(argv)
    env = os.environ if env is None else env
    now = now or datetime.now(UTC)
    with show_tracebacks(env) if getattr(args, "debug", False) else nullcontext():
        return _command(args, env, client_factory, now)


def _command(
    args: argparse.Namespace,
    env: Mapping[str, str],
    client_factory: ClientFactory,
    now: datetime,
) -> int:
    try:
        if args.command == "setup":
            if not is_interactive():
                raise UsageError("setup asks questions, so it needs an interactive terminal")
            return run_setup(env)
        if args.command == "schedule":
            if args.time:
                return schedule.install(args.time, env)
            return schedule.remove(env) if args.off else schedule.status()
        if args.command == "doctor":
            return run_doctor(env, now)
        config = load_config(env)
        if args.command == "test":
            return _test(config)
        args.db = args.db or config.db
        if args.command == "tools":
            return _tools(args, now)
        return _run(args, config, client_factory, now)
    except UsageError as exc:
        return _fail(str(exc), 2)
    except ConfigError as exc:
        logger.debug("the configuration could not be read", exc_info=True)
        return _fail(str(exc), 2)
    except (StoreError, OfflineError, AgentError, schedule.ScheduleError, OSError) as exc:
        logger.debug("the command failed", exc_info=True)
        return _fail(str(exc))
    except Exception as exc:
        # A traceback could show private data, and with a timer it would stay in the system log.
        logger.debug("the command failed", exc_info=True)
        return _fail(f"unexpected error ({type(exc).__name__}); --debug shows the details")


def _fail(message: str, code: int = 1) -> int:
    print(f"error: {message}", file=sys.stderr)
    return code


def _run(
    args: argparse.Namespace, config: Config, client_factory: ClientFactory, now: datetime
) -> int:
    # Check everything that can be wrong before spending API credits.
    channels = _chosen_channels(args, config)
    out = args.out or Path("reports") / f"{now:%Y-%m-%d}.md"
    if out.resolve() == args.db.resolve():
        raise UsageError("--out cannot be the database")

    try:
        report, path, result, tool_results = _write_report(args, config, client_factory, now, out)
    except Exception as exc:
        if args.send:
            notice = no_report_notice(f"{now:%Y-%m-%d}", _reason(exc))
            _deliver(channels, notice, "notice sent, there is no report")
        raise
    print(f"Report written to {path} (verified figures: {result.verified}/{result.total}).")
    if result.unverified:
        if args.send:
            notice = unverified_notice(path, result)
            _deliver(channels, notice, "notice sent, the report failed verification")
        return _fail(f"figures not found in the tool results: {', '.join(result.unverified)}")

    def same_figures(converted: str) -> bool:
        check = verify_figures(converted, tool_results)
        return check.total == result.total and not check.unverified

    return 0 if _deliver(channels, report, "report sent", same_figures) else 1


def _chosen_channels(args: argparse.Namespace, config: Config) -> list[Channel]:
    """The channels to send to. At least one must be ready; the others are reported later."""
    if args.telegram:
        channels: list[Channel] = [Telegram(config)]
    elif args.send:
        channels = configured_channels(config)
    else:
        return []
    if all(channel.problems for channel in channels):
        problems = [problem for channel in channels for problem in channel.problems]
        raise UsageError(
            f"nowhere to send the report: {'; '.join(problems) or 'no channel is configured'} "
            "(run `market-brief setup`)"
        )
    return channels


def _write_report(
    args: argparse.Namespace,
    config: Config,
    client_factory: ClientFactory,
    now: datetime,
    out: Path,
) -> tuple[str, Path, VerificationResult, list[str]]:
    api_key = config["anthropic_api_key"]
    if not args.offline and not api_key:
        raise MissingKeyError(
            "there is no Claude API key: run `market-brief setup`, set ANTHROPIC_API_KEY, "
            "or use --offline to run without the API"
        )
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
    return report, save_report(report, out, result), result, tool_results


def _reason(exc: Exception) -> str:
    """Why there is no report, in words that can leave this computer: no paths or details."""
    if isinstance(exc, AgentError):
        return str(exc)
    if isinstance(exc, MissingKeyError):
        return "there is no Claude API key"
    if isinstance(exc, (StoreError, OfflineError)):
        return "the database could not be read"
    if isinstance(exc, OSError):
        return "a file could not be read or written"
    return "an unexpected error"


def _deliver(
    channels: Sequence[Channel], text: str, done: str, same_figures: FigureCheck | None = None
) -> bool:
    """Send the text to every channel, even if one fails. True if all of them worked."""
    all_sent = True
    for channel in channels:
        try:
            channel.send(text, same_figures)
        except ChannelError as exc:
            logger.debug("%s failed", channel.name, exc_info=True)
            all_sent = False
            print(f"✗ {channel.name}: {exc}")
        else:
            print(f"✓ {channel.name}: {done}")
    return all_sent


def _test(config: Config) -> int:
    channels = configured_channels(config)
    if not channels:
        raise UsageError("no channel is configured: run `market-brief setup`")
    return 0 if _deliver(channels, TEST_MESSAGE, "test message sent") else 1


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
