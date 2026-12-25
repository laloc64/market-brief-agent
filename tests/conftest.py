"""Shared fixtures. Nothing here touches the network."""

from __future__ import annotations

import copy
import json
import socket
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from anthropic.types import Message
from funding_scanner.exchanges import perp_symbol, snapshot_from_ccxt
from funding_scanner.models import FundingSnapshot
from funding_scanner.storage import SnapshotStore

# Copy of funding-scanner's sample data. Hyperliquid has no open interest in it.
SAMPLE = Path(__file__).parent / "fixtures" / "ccxt_responses.json"
EXCHANGES = ("binanceusdm", "bybit", "okx", "hyperliquid")
BASES = ("BTC", "ETH", "SOL")
NOW = datetime(2026, 12, 10, 21, 0, tzinfo=UTC)
SCAN_TIMES = (NOW - timedelta(hours=30), NOW - timedelta(hours=2), NOW)

SnapshotFactory = Callable[[datetime], list[FundingSnapshot]]


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make any connection attempt fail, and hide real credentials from the tests."""

    def refuse(*args: object) -> None:
        raise AssertionError("tests must not use the network")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    for name in ("ANTHROPIC_API_KEY", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
        monkeypatch.delenv(name, raising=False)


class FakeClient:
    """Stands in for ``anthropic.Anthropic``: plays back replies and records the requests."""

    def __init__(self, *replies: Message | Exception) -> None:
        self.messages = self
        self.requests: list[dict[str, Any]] = []
        self._replies = list(replies)

    def create(self, **request: Any) -> Message:
        self.requests.append(copy.deepcopy(request))
        reply = self._replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


def reply(stop_reason: str, *content: dict[str, Any], **usage: int) -> Message:
    """A response of the Claude API, built with the SDK's own types."""
    return Message.model_validate(
        {
            "id": "msg_test",
            "type": "message",
            "role": "assistant",
            "model": "claude-test",
            "content": list(content),
            "stop_reason": stop_reason,
            "stop_sequence": None,
            "usage": {"input_tokens": 100, "output_tokens": 10, **usage},
        }
    )


def text(value: str) -> dict[str, Any]:
    return {"type": "text", "text": value}


def tool_use(name: str, tool_input: dict[str, Any], call_id: str = "toolu_1") -> dict[str, Any]:
    return {"type": "tool_use", "id": call_id, "name": name, "input": tool_input}


@pytest.fixture(scope="session")
def sample_scan() -> SnapshotFactory:
    """Build the 12 sample snapshots of one scan, taken at the given time."""
    responses = json.loads(SAMPLE.read_text(encoding="utf-8"))

    def scan(fetched_at: datetime) -> list[FundingSnapshot]:
        snapshots = []
        for exchange in EXCHANGES:
            data = responses[exchange]
            for base in BASES:
                symbol = perp_symbol(exchange, base)
                open_interest = data["open_interest"].get(symbol)
                snapshots.append(
                    snapshot_from_ccxt(
                        exchange, base, symbol, data["funding"][symbol], open_interest, fetched_at
                    )
                )
        return snapshots

    return scan


@pytest.fixture
def db_path(tmp_path: Path, sample_scan: SnapshotFactory) -> Path:
    """Database with the sample scan stored 30 hours ago, 2 hours ago and now."""
    path = tmp_path / "funding.db"
    with SnapshotStore(path) as store:
        for moment in SCAN_TIMES:
            store.append(sample_scan(moment))
    return path
