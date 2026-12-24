"""Shared fixtures. Nothing here touches the network."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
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
