import json
import sqlite3
from dataclasses import replace
from datetime import timedelta

import pytest
from conftest import NOW
from funding_scanner.report import DISCLAIMER
from funding_scanner.storage import SnapshotStore

from market_brief.db import ReadOnlyStore
from market_brief.offline import OfflineError, build_offline_report
from market_brief.tools import Toolbox


def build(path, hours=24, now=NOW):
    with ReadOnlyStore(path) as store:
        return build_offline_report(Toolbox(store, now), hours)


def save(path, snapshots):
    with SnapshotStore(path) as store:
        store.append(snapshots)
    return path


def edit(path, statement):
    with sqlite3.connect(path) as conn:
        conn.execute(statement)
    conn.close()


def test_report_has_every_section_in_order(db_path):
    report, _ = build(db_path)
    assert [line for line in report.splitlines() if line.startswith("#")] == [
        "# Funding and open interest brief: 2026-12-10",
        "## Summary",
        "## Data health",
        "## Current funding and open interest",
        "## Funding over the last 24 hours",
        "## Opportunities net of costs",
    ]
    assert report.endswith(f"_{DISCLAIMER}_\n")


def test_report_shows_the_tool_figures(db_path):
    lines = build(db_path, now=NOW + timedelta(minutes=90))[0].splitlines()
    for expected in [
        "Created at 22:30 UTC from stored readings, without an AI model.",
        "- Highest annualized funding: 13.14% (ETH on bybit).",
        "- Lowest annualized funding: -4.38% (SOL on hyperliquid).",
        "- Largest reported open interest: BTC on binanceusdm with $5,120,000,000.",
        "- Stored rows: 36.",
        "- Last reading: 2026-12-10 21:00 UTC, 1.50 hours before this report.",
        "- Hash chain: intact.",
        "| BTC | binanceusdm | 10.95% | 8 h | $5,120,000,000 | 2026-12-10 21:00 UTC |",
        "| ETH | okx | 4.38% | 8 h | n/a | 2026-12-10 21:00 UTC |",
        "| BTC | okx | 2 | 6.57% | 6.57% | 6.57% |",
        "| carry | ETH | bybit | spot | 13.14% | 3.65% | 9.49% |",
    ]:
        assert expected in lines


def test_pairs_tied_at_the_highest_rate_are_all_named(tmp_path, sample_scan):
    btc = [s for s in sample_scan(NOW) if s.base == "BTC"]
    report, _ = build(save(tmp_path / "funding.db", btc))
    expected = "- Highest annualized funding: 10.95% (BTC on binanceusdm, BTC on hyperliquid)."
    assert expected in report.splitlines()


def test_missing_open_interest_is_stated(db_path):
    report, _ = build(db_path)
    assert (
        "Open interest was not reported for: BTC on hyperliquid, ETH on hyperliquid, "
        "ETH on okx, SOL on hyperliquid, SOL on okx."
    ) in report


def test_the_results_of_every_tool_call_are_returned(db_path):
    _, results = build(db_path)
    health, latest, *histories, top = [json.loads(result) for result in results]
    assert "hash_chain_intact" in health
    assert len(latest["snapshots"]) == 12
    assert [history["base"] for history in histories] == ["BTC", "ETH", "SOL"]
    assert {history["hours"] for history in histories} == {"24"}
    assert len(top["opportunities"]) == 5


def test_clean_data_has_no_warnings(db_path):
    report, _ = build(db_path)
    assert "Warning" not in report
    assert "Pairs without any reading" not in report


def test_a_broken_chain_is_a_visible_warning(db_path):
    edit(db_path, "UPDATE snapshots SET mark_price = '1' WHERE id = 5")
    report, _ = build(db_path)
    assert "**Warning:** the hash chain breaks at row 5." in report
    assert "Hash chain: intact" not in report


def test_missing_pairs_and_mixed_times_are_stated(tmp_path, sample_scan):
    old = [s for s in sample_scan(NOW - timedelta(hours=5)) if s.exchange == "bybit"]
    new = [s for s in sample_scan(NOW) if s.exchange in ("binanceusdm", "hyperliquid")]
    report, _ = build(save(tmp_path / "funding.db", old + new))
    assert "- Pairs without any reading: okx/BTC, okx/ETH, okx/SOL." in report
    assert (
        "**Warning:** these figures mix readings from 2026-12-10 16:00 UTC to 2026-12-10 21:00 UTC."
    ) in report


def test_a_window_without_readings_shows_no_statistics(db_path):
    lines = build(db_path, hours=1, now=NOW + timedelta(hours=10))[0].splitlines()
    assert "| BTC | all | 0 | n/a | n/a | n/a |" in lines


def test_an_empty_database_gives_a_report_that_says_so(tmp_path):
    report, results = build(save(tmp_path / "funding.db", []))
    assert "There are no stored readings for BTC, ETH or SOL." in report
    assert "- Last reading: none." in report
    assert "No positive-funding opportunities in the latest readings." in report
    assert "%" not in report
    assert "$" not in report
    assert len(results) == 6


def test_only_negative_funding_gives_no_carry(tmp_path, sample_scan):
    sol = next(s for s in sample_scan(NOW) if (s.exchange, s.base) == ("binanceusdm", "SOL"))
    report, _ = build(save(tmp_path / "funding.db", [replace(sol, open_interest_usd=None)]))
    assert "No positive-funding opportunities in the latest readings." in report
    assert "Largest reported open interest" not in report


def test_a_tool_error_stops_the_report(db_path):
    with pytest.raises(OfflineError, match="hours must be an integer from 1 to 168"):
        build(db_path, hours=0)
    edit(db_path, "UPDATE snapshots SET funding_rate = 'oops' WHERE id = 36")
    with pytest.raises(OfflineError, match="could not read the data"):
        build(db_path)
