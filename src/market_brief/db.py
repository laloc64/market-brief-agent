"""Read-only access to the SQLite database written by funding-scanner."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import NoReturn

from funding_scanner.models import FundingSnapshot
from funding_scanner.storage import FIELDS, SnapshotStore, _from_row

_COLUMNS = ", ".join(FIELDS)


class StoreError(Exception):
    """The database cannot be read, or something tried to write to it."""


class ReadOnlyStore(SnapshotStore):
    """funding-scanner's store with reads only.

    ``latest``, ``count``, ``head_hash`` and ``verify`` are inherited. SQLite itself rejects
    writes because the file is opened with ``mode=ro``, which also never creates a missing file.
    """

    def __init__(self, path: str | Path) -> None:
        # super().__init__ is skipped on purpose: it opens the file for writing and runs DDL.
        self.path = Path(path)
        # as_uri() escapes characters such as "?" that would otherwise end the path.
        uri = f"{self.path.resolve().as_uri()}?mode=ro"
        try:
            self.conn = sqlite3.connect(uri, uri=True)
        except sqlite3.Error as exc:
            raise StoreError(f"cannot open {self.path} for reading: {exc}") from exc
        self.conn.row_factory = sqlite3.Row
        try:
            self.conn.execute(f"SELECT {_COLUMNS} FROM snapshots LIMIT 1").fetchone()
        except sqlite3.Error as exc:
            self.conn.close()
            raise StoreError(f"{self.path} is not a funding-scanner database: {exc}") from exc

    def append(self, snapshots: object) -> NoReturn:
        raise StoreError("the store is read-only: append is not allowed")

    def last_reading(self) -> datetime | None:
        """Time of the newest reading. It reads no other column, so damaged rows do not matter."""
        newest = self.conn.execute("SELECT MAX(fetched_at) FROM snapshots").fetchone()[0]
        return None if newest is None else datetime.fromisoformat(newest)

    def history(
        self, base: str, since: datetime, exchange: str | None = None
    ) -> list[FundingSnapshot]:
        """Readings of one asset taken at or after ``since``, oldest first."""
        if since.tzinfo is None:
            raise ValueError("since must be timezone-aware")
        # Timestamps are stored as ISO 8601 text in UTC, so they sort chronologically as text.
        query = f"SELECT {_COLUMNS} FROM snapshots WHERE base = ? AND fetched_at >= ?"
        params = [base, since.astimezone(UTC).isoformat()]
        if exchange is not None:
            query += " AND exchange = ?"
            params.append(exchange)
        rows = self.conn.execute(f"{query} ORDER BY id", params).fetchall()
        return [_from_row(row) for row in rows]
