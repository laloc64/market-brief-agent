"""The agent's tools: four predefined, read-only queries with validated parameters.

Every tool returns JSON text. Numbers are strings, so no precision is lost and the figures in a
report can be compared with them exactly. Percentages have 2 decimals and USD amounts have none.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from funding_scanner.analysis import HUNDRED, CostModel, all_opportunities, annualized_pct
from funding_scanner.exchanges import DEFAULT_EXCHANGES
from funding_scanner.models import FundingSnapshot

from .db import ReadOnlyStore

logger = logging.getLogger(__name__)

BASES = ("BTC", "ETH", "SOL")
MAX_HOURS = 168
MAX_TOP_N = 10

TOOLS: list[dict[str, Any]] = [
    {
        "name": "get_latest_snapshot",
        "description": (
            "Returns the most recent stored reading for each exchange and asset (BTC, ETH, SOL): "
            "funding rate for one funding period, hours between payments, annualized funding "
            "(apr_pct), mark price and open interest in USD. Use it for the current state of the "
            "market and for any open-interest figure. Limits: it reads a local database, not live "
            "prices, so check fetched_at in each row, because rows can come from different scans. "
            "mark_price and open_interest_usd are null when the exchange did not report them. "
            "missing_pairs lists the exchange/asset pairs that have never been stored. apr_pct is "
            "simple, not compounded, and assumes the rate stays constant for a year."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_funding_history",
        "description": (
            "Returns the average, minimum and maximum annualized funding (percent) and the number "
            "of readings for one asset over the last N hours, overall and for each exchange. Use "
            "it to say whether current funding is high or low compared with recent readings. "
            "Limits: at most 168 hours, counted back from the time of the report. The average is "
            "a plain mean of the stored readings, not weighted by time or open interest. The data "
            "can cover less than the window, so check first_reading and last_reading. With no "
            "readings, the statistics are null. It has no open-interest or price history."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "base": {"type": "string", "enum": list(BASES), "description": "Asset."},
                "exchange": {
                    "type": "string",
                    "enum": list(DEFAULT_EXCHANGES),
                    "description": "Only this exchange. Omit it to include all of them.",
                },
                "hours": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_HOURS,
                    "description": "Length of the window in hours.",
                },
            },
            "required": ["base", "hours"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_top_opportunities",
        "description": (
            "Returns the best delta-neutral funding positions in the latest readings, ranked by "
            "annualized funding net of trading fees. 'carry' buys spot and shorts the perpetual; "
            "'spread' shorts the perpetual on one exchange and buys it on another. Use it to "
            "compare funding across exchanges after costs. Limits: net_apr_pct can be negative, "
            "which means fees exceed the funding. Costs are only the taker fees and holding "
            "period in assumptions; slippage, borrowing, margin and liquidation risk are not "
            "included. Each figure is rounded on its own, so gross minus cost can differ from net "
            "by 0.01. If readings_at_same_time is false, the figures mix readings from different "
            "moments. This is an estimate, not a recommendation to trade."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "top_n": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": MAX_TOP_N,
                    "description": "How many opportunities to return.",
                },
            },
            "required": ["top_n"],
            "additionalProperties": False,
        },
    },
    {
        "name": "get_data_health",
        "description": (
            "Returns the number of stored rows, the time and age of the last reading, and whether "
            "the hash chain is intact, which shows that stored rows were not edited or deleted. "
            "Use it in every report to say how fresh and trustworthy the data is. Limits: the "
            "chain cannot reveal rows deleted from the end of the database, and it does not prove "
            "that the exchanges reported correct values. If the chain is broken, "
            "first_broken_row is the id of the first row that fails the check."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
]

_SCHEMAS = {tool["name"]: tool["input_schema"] for tool in TOOLS}


@dataclass(frozen=True)
class ToolResult:
    """What a tool call produced: JSON text, or a plain error message when ``is_error``."""

    content: str
    is_error: bool = False


class _InvalidInput(Exception):
    """The tool name or its input is not acceptable. The message is written for the model."""


class Toolbox:
    """Runs the tools against one store, all of them as of the same moment."""

    def __init__(self, store: ReadOnlyStore, now: datetime) -> None:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        self._store = store
        self._now = now.astimezone(UTC)
        self._handlers = {
            "get_latest_snapshot": self._latest_snapshot,
            "get_funding_history": self._funding_history,
            "get_top_opportunities": self._top_opportunities,
            "get_data_health": self._data_health,
        }

    def run(self, name: str, tool_input: Any) -> ToolResult:
        """Validate the input and run one tool. Bad calls and bad data return an error result."""
        try:
            if name not in self._handlers:
                raise _InvalidInput(f"unknown tool {name!r}; available: {', '.join(_SCHEMAS)}")
            _validate(_SCHEMAS[name], tool_input)
            return ToolResult(json.dumps(self._handlers[name](**tool_input)))
        except _InvalidInput as exc:
            return ToolResult(str(exc), is_error=True)
        except (sqlite3.Error, ArithmeticError, TypeError, ValueError) as exc:
            # For example, a locked database or a stored value that is not a number.
            logger.debug("%s could not read the data", name, exc_info=True)
            message = f"{name} could not read the data ({type(exc).__name__})"
            return ToolResult(message, is_error=True)

    def _latest(self) -> list[FundingSnapshot]:
        """Latest readings, ignoring other assets or exchanges the scanner may have stored."""
        return [
            snap
            for snap in self._store.latest()
            if snap.base in BASES and snap.exchange in DEFAULT_EXCHANGES
        ]

    def _latest_snapshot(self) -> dict[str, Any]:
        snapshots = self._latest()
        stored = {(snap.exchange, snap.base) for snap in snapshots}
        return {
            "snapshots": [
                {
                    "base": snap.base,
                    "exchange": snap.exchange,
                    "fetched_at": _time(snap.fetched_at),
                    "funding_rate": _plain(snap.funding_rate),
                    "interval_hours": _plain(snap.interval_hours),
                    "apr_pct": _pct(_apr(snap)),
                    "mark_price": _plain(snap.mark_price),
                    "open_interest_usd": _usd(snap.open_interest_usd),
                }
                for snap in snapshots
            ],
            "missing_pairs": [
                f"{exchange}/{base}"
                for base in BASES
                for exchange in DEFAULT_EXCHANGES
                if (exchange, base) not in stored
            ],
        }

    def _funding_history(self, base: str, hours: int, exchange: str | None = None) -> dict:
        since = self._now - timedelta(hours=hours)
        exchanges = DEFAULT_EXCHANGES if exchange is None else (exchange,)
        history = [
            snap
            for snap in self._store.history(base, since, exchange)
            if snap.exchange in exchanges and snap.fetched_at <= self._now
        ]
        return {
            "base": base,
            "hours": str(hours),
            "window_start": _time(since),
            "window_end": _time(self._now),
            "overall": _apr_stats(history),
            "by_exchange": [
                {"exchange": name, **_apr_stats([s for s in history if s.exchange == name])}
                for name in exchanges
            ],
        }

    def _top_opportunities(self, top_n: int) -> dict[str, Any]:
        snapshots = self._latest()
        costs = CostModel()
        opportunities = all_opportunities(snapshots, costs)
        times = [snap.fetched_at for snap in snapshots]
        return {
            "opportunities": [
                {
                    "kind": opp.kind,
                    "base": opp.base,
                    "short_exchange": opp.short_exchange,
                    "long_leg": opp.long_leg,
                    "gross_apr_pct": _pct(opp.gross_apr_pct),
                    "cost_apr_pct": _pct(opp.cost_apr_pct),
                    "net_apr_pct": _pct(opp.net_apr_pct),
                }
                for opp in opportunities[:top_n]
            ],
            "total_found": str(len(opportunities)),
            "assumptions": {
                "spot_fee_pct": _pct(costs.spot_fee * HUNDRED),
                "perp_fee_pct": _pct(costs.perp_fee * HUNDRED),
                "holding_days": _plain(costs.holding_days),
            },
            "oldest_reading": _time(min(times, default=None)),
            "newest_reading": _time(max(times, default=None)),
            "readings_at_same_time": len(set(times)) <= 1,
        }

    def _data_health(self) -> dict[str, Any]:
        last = self._store.last_reading()
        broken = self._store.verify()
        age = None
        if last is not None:
            age = Decimal((self._now - last) // timedelta(seconds=1)) / Decimal(3600)
        return {
            "total_rows": str(self._store.count()),
            "last_reading": _time(last),
            "hours_since_last_reading": None if age is None else _pct(age),
            "hash_chain_intact": broken is None,
            "first_broken_row": None if broken is None else str(broken),
        }


def _validate(schema: dict[str, Any], tool_input: Any) -> None:
    """Check an input against the few JSON Schema features the tools use."""
    if not isinstance(tool_input, dict):
        raise _InvalidInput("the input must be a JSON object")
    properties = schema["properties"]
    unknown = sorted(str(key) for key in tool_input.keys() - properties.keys())
    if unknown:
        allowed = ", ".join(properties) or "none"
        raise _InvalidInput(f"unknown parameters: {', '.join(unknown)} (allowed: {allowed})")
    for name in schema.get("required", []):
        if name not in tool_input:
            raise _InvalidInput(f"missing required parameter: {name}")
    for name, value in tool_input.items():
        rule = properties[name]
        if rule["type"] == "integer":
            low, high = rule["minimum"], rule["maximum"]
            # bool is a subclass of int, but true is not a valid number of hours.
            if type(value) is not int or not low <= value <= high:
                raise _InvalidInput(f"{name} must be an integer from {low} to {high}")
        elif value not in rule["enum"]:
            raise _InvalidInput(f"{name} must be one of: {', '.join(rule['enum'])}")


def _apr(snap: FundingSnapshot) -> Decimal:
    return annualized_pct(snap.funding_rate, snap.interval_hours)


def _apr_stats(snapshots: Sequence[FundingSnapshot]) -> dict[str, Any]:
    aprs = [_apr(snap) for snap in snapshots]
    times = [snap.fetched_at for snap in snapshots]
    return {
        "readings": str(len(aprs)),
        "avg_apr_pct": _pct(sum(aprs) / len(aprs)) if aprs else None,
        "min_apr_pct": _pct(min(aprs)) if aprs else None,
        "max_apr_pct": _pct(max(aprs)) if aprs else None,
        "first_reading": _time(min(times, default=None)),
        "last_reading": _time(max(times, default=None)),
    }


def _pct(value: Decimal) -> str:
    """Two decimals. Adding zero turns a rounded "-0.00" into "0.00"."""
    return str(round(value, 2) + 0)


def _usd(value: Decimal | None) -> str | None:
    return None if value is None else format(value, ".0f")


def _plain(value: Decimal | None) -> str | None:
    """The stored number, never in scientific notation."""
    return None if value is None else format(value, "f")


def _time(value: datetime | None) -> str | None:
    """Whole seconds, so a copied timestamp never looks like a decimal figure."""
    return None if value is None else value.astimezone(UTC).isoformat(timespec="seconds")
