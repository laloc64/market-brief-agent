import inspect
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest
from conftest import EXCHANGES, NOW, SCAN_TIMES
from funding_scanner.storage import SnapshotStore

from market_brief.db import ReadOnlyStore, StoreError


def test_inherited_reads_match_funding_scanner(db_path):
    with SnapshotStore(db_path) as original:
        expected = original.latest(), original.count(), original.head_hash()
    with ReadOnlyStore(db_path) as store:
        assert (store.latest(), store.count(), store.head_hash()) == expected
        assert store.verify() is None
    assert len(expected[0]) == 12
    assert expected[1] == 36


def test_missing_open_interest_stays_none(db_path):
    with ReadOnlyStore(db_path) as store:
        missing = {s.exchange for s in store.latest() if s.open_interest_usd is None}
    assert missing == {"okx", "hyperliquid"}


def test_verify_finds_a_tampered_row(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE snapshots SET funding_rate = '0.5' WHERE id = 7")
    conn.close()
    with ReadOnlyStore(db_path) as store:
        assert store.verify() == 7


def test_append_is_rejected(db_path, sample_scan):
    before = db_path.read_bytes()
    with ReadOnlyStore(db_path) as store:
        with pytest.raises(StoreError, match="read-only"):
            store.append(sample_scan(NOW))
    assert db_path.read_bytes() == before


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO snapshots SELECT * FROM snapshots",
        "UPDATE snapshots SET funding_rate = '0'",
        "DELETE FROM snapshots",
        "DROP TABLE snapshots",
        "CREATE TABLE extra (id INTEGER)",
    ],
)
def test_sqlite_rejects_writes_on_the_connection(db_path, statement):
    before = db_path.read_bytes()
    with ReadOnlyStore(db_path) as store:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            store.conn.execute(statement)
    assert db_path.read_bytes() == before


def test_original_write_method_fails_even_if_called_directly(db_path, sample_scan):
    with ReadOnlyStore(db_path) as store:
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            SnapshotStore.append(store, sample_scan(NOW))


def test_every_public_method_of_the_parent_is_reviewed():
    """Fails if funding-scanner adds a method, so a new write is never inherited unnoticed."""
    reads = {"close", "count", "head_hash", "latest", "verify"}
    writes = {"append"}
    methods = {
        name
        for name, _ in inspect.getmembers(SnapshotStore, inspect.isfunction)
        if not name.startswith("_")
    }
    assert methods == reads | writes
    assert writes <= vars(ReadOnlyStore).keys()


def test_opening_does_not_run_the_schema(db_path):
    with sqlite3.connect(db_path) as conn:
        conn.execute("DROP INDEX idx_snapshots_pair")
    conn.close()
    with ReadOnlyStore(db_path) as store:
        assert store.count() == 36
        indexes = store.conn.execute(
            "SELECT name FROM sqlite_master WHERE name = 'idx_snapshots_pair'"
        ).fetchall()
    assert indexes == []


def test_missing_file_is_an_error_and_is_not_created(tmp_path):
    path = tmp_path / "missing.db"
    with pytest.raises(StoreError, match="cannot open"):
        ReadOnlyStore(path)
    assert not path.exists()


def test_other_files_are_rejected_untouched(tmp_path):
    other_db = tmp_path / "other.db"
    with sqlite3.connect(other_db) as conn:
        conn.execute("CREATE TABLE notes (id INTEGER)")
    conn.close()
    text_file = tmp_path / "notes.txt"
    text_file.write_text("this is not a database", encoding="utf-8")
    for path in (other_db, text_file):
        before = path.read_bytes()
        with pytest.raises(StoreError, match="not a funding-scanner database"):
            ReadOnlyStore(path)
        assert path.read_bytes() == before


def test_special_characters_in_the_path_cannot_change_the_mode(db_path, tmp_path):
    path = tmp_path / "a b#1?mode=rwc&x.db"
    db_path.rename(path)
    with ReadOnlyStore(path) as store:
        assert store.count() == 36
        with pytest.raises(sqlite3.OperationalError, match="readonly"):
            store.conn.execute("DELETE FROM snapshots")


def test_last_reading(db_path, tmp_path):
    with ReadOnlyStore(db_path) as store:
        assert store.last_reading() == NOW
    empty = tmp_path / "empty.db"
    SnapshotStore(empty).close()
    with ReadOnlyStore(empty) as store:
        assert store.last_reading() is None


def test_history_includes_the_start_of_the_window(db_path):
    with ReadOnlyStore(db_path) as store:
        recent = store.history("BTC", NOW - timedelta(hours=2))
        older = store.history("BTC", NOW - timedelta(hours=30))
        none = store.history("BTC", NOW + timedelta(seconds=1))
    assert [s.fetched_at for s in recent] == [SCAN_TIMES[1]] * 4 + [SCAN_TIMES[2]] * 4
    assert {s.exchange for s in recent} == set(EXCHANGES)
    assert {s.base for s in recent} == {"BTC"}
    assert len(older) == 12
    assert none == []


def test_history_filters_by_exchange(db_path):
    with ReadOnlyStore(db_path) as store:
        rows = store.history("ETH", NOW - timedelta(hours=24), exchange="okx")
        injected = store.history("ETH", NOW - timedelta(hours=24), exchange="okx' OR '1'='1")
    assert [(s.exchange, s.base, s.fetched_at) for s in rows] == [
        ("okx", "ETH", SCAN_TIMES[1]),
        ("okx", "ETH", SCAN_TIMES[2]),
    ]
    assert injected == []


def test_history_compares_microseconds_correctly(tmp_path, sample_scan):
    path = tmp_path / "funding.db"
    with SnapshotStore(path) as store:
        store.append(sample_scan(NOW))
        store.append(sample_scan(NOW + timedelta(microseconds=5)))
    with ReadOnlyStore(path) as store:
        assert len(store.history("SOL", NOW, exchange="okx")) == 2
        assert len(store.history("SOL", NOW + timedelta(microseconds=1), exchange="okx")) == 1


def test_history_accepts_other_time_zones_but_not_naive_times(db_path):
    local = (NOW - timedelta(hours=2)).astimezone(timezone(timedelta(hours=-6)))
    with ReadOnlyStore(db_path) as store:
        assert len(store.history("BTC", local)) == 8
        with pytest.raises(ValueError, match="timezone-aware"):
            store.history("BTC", datetime(2026, 12, 10, 21, 0))
