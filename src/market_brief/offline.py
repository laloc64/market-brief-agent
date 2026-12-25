"""Build the brief from a fixed template, without calling the Claude API."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any

from funding_scanner.report import DISCLAIMER, render_markdown

from .tools import BASES, Toolbox

TOP_N = 5
NOT_AVAILABLE = "n/a"


class OfflineError(Exception):
    """A tool failed, so the report cannot be built."""


def build_offline_report(toolbox: Toolbox, hours: int) -> tuple[str, list[str]]:
    """Return the report in Markdown and the tool results its figures come from.

    Figures are copied from the tools and only get a ``$``, a ``%`` or thousands separators.
    """
    results: list[str] = []

    def call(name: str, **tool_input: Any) -> dict[str, Any]:
        result = toolbox.run(name, tool_input)
        if result.is_error:
            raise OfflineError(result.content)
        results.append(result.content)
        return json.loads(result.content)

    health = call("get_data_health")
    latest = call("get_latest_snapshot")
    histories = [call("get_funding_history", base=base, hours=hours) for base in BASES]
    top = call("get_top_opportunities", top_n=TOP_N)

    created = _parse(histories[0]["window_end"])
    parts = [
        f"# Funding and open interest brief: {created:%Y-%m-%d}",
        f"Created at {created:%H:%M} UTC from stored readings, without an AI model.",
        "## Summary",
        _summary(latest["snapshots"]),
        "## Data health",
        _health(health, latest["missing_pairs"]),
        "## Current funding and open interest",
        _latest(latest["snapshots"]),
        f"## Funding over the last {hours} hours",
        _history(histories),
        "## Opportunities net of costs",
        _opportunities(top),
        f"_{DISCLAIMER}_",
    ]
    return "\n\n".join(parts) + "\n", results


def _summary(snapshots: Sequence[dict[str, Any]]) -> str:
    if not snapshots:
        return "There are no stored readings for BTC, ETH or SOL."
    aprs = [Decimal(row["apr_pct"]) for row in snapshots]
    lines = []
    for label, extreme in (("Highest", max(aprs)), ("Lowest", min(aprs))):
        # Several pairs often share the same rate, so name all of them.
        tied = [row for row in snapshots if Decimal(row["apr_pct"]) == extreme]
        where = ", ".join(_where(row) for row in tied)
        lines.append(f"- {label} annualized funding: {_pct(tied[0]['apr_pct'])} ({where}).")
    reported = [row for row in snapshots if row["open_interest_usd"] is not None]
    if reported:
        largest = max(reported, key=lambda row: Decimal(row["open_interest_usd"]))
        amount = _usd(largest["open_interest_usd"])
        lines.append(f"- Largest reported open interest: {_where(largest)} with {amount}.")
    return "\n".join(lines)


def _health(health: dict[str, Any], missing_pairs: Sequence[str]) -> str:
    lines = [f"- Stored rows: {health['total_rows']}."]
    if health["last_reading"] is None:
        lines.append("- Last reading: none.")
    else:
        lines.append(
            f"- Last reading: {_moment(health['last_reading'])}, "
            f"{health['hours_since_last_reading']} hours before this report."
        )
    if health["hash_chain_intact"]:
        lines.append("- Hash chain: intact.")
    else:
        lines.append(
            f"- **Warning:** the hash chain breaks at row {health['first_broken_row']}. "
            "Stored data was changed, so the figures below may be wrong."
        )
    if missing_pairs:
        lines.append(f"- Pairs without any reading: {', '.join(missing_pairs)}.")
    return "\n".join(lines)


def _latest(snapshots: Sequence[dict[str, Any]]) -> str:
    if not snapshots:
        return "No data."
    rows = [["Asset", "Exchange", "Funding APR", "Paid every", "Open interest", "Read at"]]
    for row in snapshots:
        rows.append(
            [
                row["base"],
                row["exchange"],
                _pct(row["apr_pct"]),
                f"{row['interval_hours']} h",
                _usd(row["open_interest_usd"]),
                _moment(row["fetched_at"]),
            ]
        )
    text = render_markdown(rows)
    unreported = [_where(row) for row in snapshots if row["open_interest_usd"] is None]
    if unreported:
        text += f"\n\nOpen interest was not reported for: {', '.join(unreported)}."
    return text


def _history(histories: Sequence[dict[str, Any]]) -> str:
    rows = [["Asset", "Exchange", "Readings", "Average APR", "Lowest APR", "Highest APR"]]
    for history in histories:
        for stats in [{"exchange": "all", **history["overall"]}, *history["by_exchange"]]:
            rows.append(
                [
                    history["base"],
                    stats["exchange"],
                    stats["readings"],
                    _pct(stats["avg_apr_pct"]),
                    _pct(stats["min_apr_pct"]),
                    _pct(stats["max_apr_pct"]),
                ]
            )
    return render_markdown(rows)


def _opportunities(top: dict[str, Any]) -> str:
    if not top["opportunities"]:
        return "No positive-funding opportunities in the latest readings."
    assumed = top["assumptions"]
    intro = (
        f"Showing {len(top['opportunities'])} of {top['total_found']}, best net APR first. "
        f"Costs assume {_pct(assumed['spot_fee_pct'])} per spot fill, "
        f"{_pct(assumed['perp_fee_pct'])} per perpetual fill and a position held for "
        f"{assumed['holding_days']} days. Slippage, margin and liquidation risk are not included."
    )
    if not top["readings_at_same_time"]:
        intro += (
            f"\n\n**Warning:** these figures mix readings from {_moment(top['oldest_reading'])} "
            f"to {_moment(top['newest_reading'])}."
        )
    rows = [["Type", "Asset", "Short perp on", "Long leg", "Gross APR", "Costs", "Net APR"]]
    for opp in top["opportunities"]:
        rows.append(
            [
                opp["kind"],
                opp["base"],
                opp["short_exchange"],
                opp["long_leg"],
                _pct(opp["gross_apr_pct"]),
                _pct(opp["cost_apr_pct"]),
                _pct(opp["net_apr_pct"]),
            ]
        )
    return f"{intro}\n\n{render_markdown(rows)}"


def _where(row: dict[str, Any]) -> str:
    return f"{row['base']} on {row['exchange']}"


def _pct(value: str | None) -> str:
    return NOT_AVAILABLE if value is None else f"{value}%"


def _usd(value: str | None) -> str:
    return NOT_AVAILABLE if value is None else f"${Decimal(value):,}"


def _parse(value: str) -> datetime:
    return datetime.fromisoformat(value)


def _moment(value: str) -> str:
    return f"{_parse(value):%Y-%m-%d %H:%M} UTC"
