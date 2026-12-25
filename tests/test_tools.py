import hashlib
import json
import sqlite3
from dataclasses import replace
from datetime import datetime, timedelta
from decimal import Decimal

import pytest
from conftest import BASES, EXCHANGES, NOW
from funding_scanner.storage import SnapshotStore

from market_brief.db import ReadOnlyStore
from market_brief.tools import TOOLS, Toolbox

VALID_CALLS = {
    "get_latest_snapshot": {},
    "get_funding_history": {"base": "BTC", "hours": 24},
    "get_top_opportunities": {"top_n": 10},
    "get_data_health": {},
}


@pytest.fixture
def toolbox(db_path):
    with ReadOnlyStore(db_path) as store:
        yield Toolbox(store, NOW)


@pytest.fixture
def build(tmp_path):
    """Open a toolbox over a new database holding exactly the given snapshots."""
    stores = []

    def factory(snapshots, now=NOW):
        path = tmp_path / "custom.db"
        with SnapshotStore(path) as writer:
            writer.append(snapshots)
        stores.append(ReadOnlyStore(path))
        return Toolbox(stores[-1], now)

    yield factory
    for store in stores:
        store.close()


def call(toolbox, name, **tool_input):
    result = toolbox.run(name, tool_input)
    assert not result.is_error, result.content
    return json.loads(result.content)


def leaves(value):
    if isinstance(value, dict):
        value = list(value.values())
    if isinstance(value, list):
        return [leaf for item in value for leaf in leaves(item)]
    return [value]


def only(snapshots, exchange, base):
    return next(s for s in snapshots if (s.exchange, s.base) == (exchange, base))


def test_definitions_cover_every_tool():
    assert [tool["name"] for tool in TOOLS] == list(VALID_CALLS)
    for tool in TOOLS:
        assert "Use it" in tool["description"]
        assert "Limits:" in tool["description"]
        assert tool["input_schema"]["additionalProperties"] is False


def test_the_four_tools_leave_the_database_untouched(db_path):
    def digest():
        return hashlib.sha256(db_path.read_bytes()).hexdigest()

    before, files_before = digest(), sorted(db_path.parent.iterdir())
    with ReadOnlyStore(db_path) as store:
        toolbox = Toolbox(store, NOW)
        for name, tool_input in VALID_CALLS.items():
            assert not toolbox.run(name, tool_input).is_error
    assert digest() == before
    assert sorted(db_path.parent.iterdir()) == files_before


@pytest.mark.parametrize("name", VALID_CALLS)
def test_numbers_are_returned_as_text(toolbox, name):
    values = leaves(call(toolbox, name, **VALID_CALLS[name]))
    assert values
    assert all(value is None or isinstance(value, (str, bool)) for value in values)


def test_latest_snapshot(toolbox):
    result = call(toolbox, "get_latest_snapshot")
    rows = {(row["exchange"], row["base"]): row for row in result["snapshots"]}
    assert len(rows) == 12
    assert result["missing_pairs"] == []
    assert rows["binanceusdm", "BTC"] == {
        "base": "BTC",
        "exchange": "binanceusdm",
        "fetched_at": "2026-12-10T21:00:00+00:00",
        "funding_rate": "0.0001",
        "interval_hours": "8",
        "apr_pct": "10.95",
        "mark_price": "64000.0",
        "open_interest_usd": "5120000000",
    }
    # 0.00125% every hour is the same annual rate as 0.01% every 8 hours.
    assert rows["hyperliquid", "BTC"]["funding_rate"] == "0.0000125"
    assert rows["hyperliquid", "BTC"]["apr_pct"] == "10.95"
    assert rows["binanceusdm", "SOL"]["apr_pct"] == "-2.19"
    assert rows["okx", "ETH"]["open_interest_usd"] is None


def test_latest_snapshot_lists_missing_pairs_and_ignores_other_assets(build, sample_scan):
    btc = only(sample_scan(NOW), "bybit", "BTC")
    toolbox = build([btc, replace(btc, base="DOGE"), replace(btc, exchange="kraken")])
    result = call(toolbox, "get_latest_snapshot")
    assert [(row["exchange"], row["base"]) for row in result["snapshots"]] == [("bybit", "BTC")]
    assert len(result["missing_pairs"]) == len(EXCHANGES) * len(BASES) - 1
    assert "bybit/BTC" not in result["missing_pairs"]
    assert "okx/SOL" in result["missing_pairs"]


def test_unreported_values_are_null(build, sample_scan):
    btc = only(sample_scan(NOW), "okx", "BTC")
    toolbox = build([replace(btc, mark_price=None, open_interest_usd=None)])
    row = call(toolbox, "get_latest_snapshot")["snapshots"][0]
    assert (row["mark_price"], row["open_interest_usd"]) == (None, None)
    assert row["apr_pct"] == "6.57"


def test_tiny_negative_rates_do_not_show_as_negative_zero(build, sample_scan):
    btc = only(sample_scan(NOW), "okx", "BTC")
    toolbox = build([replace(btc, funding_rate=Decimal("-0.00000001"))])
    row = call(toolbox, "get_latest_snapshot")["snapshots"][0]
    assert row["funding_rate"] == "-0.00000001"
    assert row["apr_pct"] == "0.00"


@pytest.fixture
def varied_history(build, sample_scan):
    """okx BTC at 10.95, 21.90 and -5.475% APR in the last 24 h, plus readings to leave out."""
    okx = only(sample_scan(NOW), "okx", "BTC")
    bybit = only(sample_scan(NOW), "bybit", "BTC")

    def at(snap, rate, hours_ago):
        fetched_at = NOW - timedelta(hours=hours_ago)
        return replace(snap, funding_rate=Decimal(rate), fetched_at=fetched_at)

    return build(
        [
            at(okx, "0.009", 25),
            at(okx, "0.0001", 24),
            at(okx, "0.0002", 10),
            at(bybit, "0.0003", 10),
            at(okx, "-0.00005", 1),
            at(okx, "0.009", -1),
        ]
    )


def test_history_statistics_for_one_exchange(varied_history):
    result = call(varied_history, "get_funding_history", base="BTC", hours=24, exchange="okx")
    expected = {
        "readings": "3",
        "avg_apr_pct": "9.12",  # (10.95 + 21.90 - 5.475) / 3 = 9.125, half to even
        "min_apr_pct": "-5.48",
        "max_apr_pct": "21.90",
        "first_reading": "2026-12-09T21:00:00+00:00",
        "last_reading": "2026-12-10T20:00:00+00:00",
    }
    assert result["overall"] == expected
    assert result["by_exchange"] == [{"exchange": "okx", **expected}]
    assert result["window_start"] == "2026-12-09T21:00:00+00:00"
    assert result["window_end"] == "2026-12-10T21:00:00+00:00"


def test_history_without_exchange_covers_all_of_them(varied_history):
    result = call(varied_history, "get_funding_history", base="BTC", hours=24)
    readings = {row["exchange"]: row["readings"] for row in result["by_exchange"]}
    assert result["overall"]["readings"] == "4"
    assert result["overall"]["max_apr_pct"] == "32.85"
    assert readings == {"binanceusdm": "0", "bybit": "1", "okx": "3", "hyperliquid": "0"}


def test_history_without_readings_has_no_statistics(varied_history):
    overall = call(varied_history, "get_funding_history", base="SOL", hours=168)["overall"]
    assert overall.pop("readings") == "0"
    assert set(overall.values()) == {None}


def test_top_opportunities(toolbox):
    result = call(toolbox, "get_top_opportunities", top_n=10)
    # bybit ETH: 0.012% x 3 x 365 = 13.14%; two spot and two perp fills over 30 days = 3.65%.
    assert result["opportunities"][0] == {
        "kind": "carry",
        "base": "ETH",
        "short_exchange": "bybit",
        "long_leg": "spot",
        "gross_apr_pct": "13.14",
        "cost_apr_pct": "3.65",
        "net_apr_pct": "9.49",
    }
    spread = next(o for o in result["opportunities"] if o["kind"] == "spread")
    assert (spread["base"], spread["short_exchange"], spread["long_leg"]) == ("ETH", "bybit", "okx")
    assert spread["net_apr_pct"] == "6.33"
    nets = [Decimal(opp["net_apr_pct"]) for opp in result["opportunities"]]
    assert nets == sorted(nets, reverse=True)
    assert result["assumptions"] == {
        "spot_fee_pct": "0.10",
        "perp_fee_pct": "0.05",
        "holding_days": "30",
    }
    assert result["readings_at_same_time"] is True


def test_top_n_limits_the_list_but_not_the_total(toolbox):
    result = call(toolbox, "get_top_opportunities", top_n=2)
    assert len(result["opportunities"]) == 2
    # 10 of the 12 sample rates are positive (carry), plus one spread per asset.
    assert result["total_found"] == "13"


def test_opportunities_report_readings_from_different_times(build, sample_scan):
    old = [s for s in sample_scan(NOW - timedelta(hours=5)) if s.exchange == "okx"]
    new = [s for s in sample_scan(NOW) if s.exchange != "okx"]
    result = call(build(old + new), "get_top_opportunities", top_n=1)
    assert result["readings_at_same_time"] is False
    assert result["oldest_reading"] == "2026-12-10T16:00:00+00:00"
    assert result["newest_reading"] == "2026-12-10T21:00:00+00:00"


def test_data_health(db_path):
    with ReadOnlyStore(db_path) as store:
        result = call(Toolbox(store, NOW + timedelta(minutes=90)), "get_data_health")
    assert result == {
        "total_rows": "36",
        "last_reading": "2026-12-10T21:00:00+00:00",
        "hours_since_last_reading": "1.50",
        "hash_chain_intact": True,
        "first_broken_row": None,
    }


def test_data_health_reports_a_broken_chain(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET mark_price = '1' WHERE id = 5")
    conn.close()
    with ReadOnlyStore(db_path) as store:
        result = call(Toolbox(store, NOW), "get_data_health")
    assert result["hash_chain_intact"] is False
    assert result["first_broken_row"] == "5"


def test_an_empty_database_is_not_an_error(build):
    toolbox = build([])
    assert call(toolbox, "get_latest_snapshot")["snapshots"] == []
    assert call(toolbox, "get_top_opportunities", top_n=3)["opportunities"] == []
    health = call(toolbox, "get_data_health")
    assert (health["total_rows"], health["last_reading"]) == ("0", None)


@pytest.mark.parametrize(
    ("name", "tool_input", "message"),
    [
        ("get_funding_history", {"hours": 24}, "missing required parameter: base"),
        ("get_funding_history", {"base": "BTC"}, "missing required parameter: hours"),
        ("get_funding_history", {"base": "DOGE", "hours": 24}, "base must be one of"),
        ("get_funding_history", {"base": "btc", "hours": 24}, "base must be one of"),
        ("get_funding_history", {"base": ["BTC"], "hours": 24}, "base must be one of"),
        ("get_funding_history", {"base": "BTC", "hours": 0}, "from 1 to 168"),
        ("get_funding_history", {"base": "BTC", "hours": 169}, "from 1 to 168"),
        ("get_funding_history", {"base": "BTC", "hours": "24"}, "from 1 to 168"),
        ("get_funding_history", {"base": "BTC", "hours": 1.5}, "from 1 to 168"),
        (
            "get_funding_history",
            {"base": "BTC", "hours": 24, "exchange": "binance"},
            "exchange must be one of: binanceusdm, bybit, okx, hyperliquid",
        ),
        ("get_funding_history", {"base": "BTC", "hours": 24, "limit": 5}, "parameters: limit"),
        ("get_top_opportunities", {"top_n": 0}, "from 1 to 10"),
        ("get_top_opportunities", {"top_n": 11}, "from 1 to 10"),
        ("get_top_opportunities", {"top_n": True}, "from 1 to 10"),
        ("get_data_health", {"sql": "SELECT 1"}, "unknown parameters: sql"),
        ("get_latest_snapshot", None, "must be a JSON object"),
        ("run_sql", {}, "unknown tool 'run_sql'"),
    ],
)
def test_invalid_calls_return_a_clear_error(toolbox, name, tool_input, message):
    result = toolbox.run(name, tool_input)
    assert result.is_error
    assert message in result.content


@pytest.mark.parametrize("name", VALID_CALLS)
@pytest.mark.parametrize(
    "bad_input",
    [
        {"hours": 0},
        {"hours": 169},
        {"hours": "24"},
        {"base": "DOGE"},
        {"base": "btc"},
        {"exchange": "binance"},
        {"top_n": 0},
        {"top_n": 11},
        {"unknown": "x"},
    ],
    ids=str,
)
def test_no_tool_raises_or_accepts_a_bad_input(toolbox, name, bad_input):
    """The rest of the input is valid, so the error can only come from the bad value."""
    result = toolbox.run(name, {**VALID_CALLS[name], **bad_input})
    assert result.is_error
    assert next(iter(bad_input)) in result.content


def test_unreadable_values_become_a_tool_error(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET funding_rate = 'oops' WHERE id = 36")
    conn.close()
    with ReadOnlyStore(db_path) as store:
        result = Toolbox(store, NOW).run("get_latest_snapshot", {})
    assert result.is_error
    assert result.content == "get_latest_snapshot could not read the data (InvalidOperation)"


def test_data_health_still_works_when_a_stored_value_is_damaged(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET funding_rate = 'oops' WHERE id = 36")
    conn.close()
    with ReadOnlyStore(db_path) as store:
        result = call(Toolbox(store, NOW), "get_data_health")
    assert (result["hash_chain_intact"], result["first_broken_row"]) == (False, "36")
    assert result["last_reading"] == "2026-12-10T21:00:00+00:00"


def test_now_must_be_timezone_aware(db_path):
    with ReadOnlyStore(db_path) as store, pytest.raises(ValueError, match="timezone-aware"):
        Toolbox(store, datetime(2026, 12, 10, 21, 0))
