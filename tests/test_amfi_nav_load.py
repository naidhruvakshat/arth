"""Integration tests: load into a real Postgres (docker compose up -d --wait).

Every test runs inside one outer transaction that is ROLLED BACK at the end, so these tests
never leave data behind and never disturb rows you loaded for real. If Postgres is not
reachable the tests are skipped rather than failed.
"""

from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import psycopg
import pytest

from arth.db import get_connection
from ingestion import amfi_nav
from ingestion.amfi_nav import (
    ParseQualityError,
    ensure_schema,
    load_rows,
    parse_nav_file,
)

pytestmark = pytest.mark.integration

FIXTURE = Path(__file__).parent / "fixtures" / "amfi_nav_sample.txt"
SAMPLE_TEXT = FIXTURE.read_text(encoding="utf-8")


@pytest.fixture
def conn():
    try:
        connection = get_connection()
    except (psycopg.OperationalError, RuntimeError) as exc:
        pytest.skip(f"Postgres not available: {exc}")
    with connection:
        # force_rollback=True: everything below is undone when the test ends.
        with connection.transaction(force_rollback=True):
            ensure_schema(connection)
            connection.execute("DELETE FROM raw.amfi_nav")  # empty table, inside the rollback
            yield connection


@pytest.fixture
def rows():
    return parse_nav_file(SAMPLE_TEXT).rows


def count(conn, table: str = "raw.amfi_nav") -> int:
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]  # noqa: S608


def test_first_load_inserts_every_row(conn, rows) -> None:
    counts = load_rows(conn, rows)
    assert (counts.inserted, counts.updated, counts.unchanged) == (29, 0, 0)
    assert count(conn) == 29


def test_second_load_is_idempotent_no_duplicates(conn, rows) -> None:
    load_rows(conn, rows)
    again = load_rows(conn, rows)
    assert (again.inserted, again.updated, again.unchanged) == (0, 0, 29)
    assert count(conn) == 29  # still 29, not 58


def test_changed_nav_updates_in_place(conn, rows) -> None:
    load_rows(conn, rows)
    changed = [replace(rows[0], nav=Decimal("99.9999"))] + rows[1:]
    counts = load_rows(conn, changed)
    assert (counts.inserted, counts.updated, counts.unchanged) == (0, 1, 28)
    stored = conn.execute(
        "SELECT nav FROM raw.amfi_nav WHERE scheme_code = %s AND nav_date = %s",
        (rows[0].scheme_code, rows[0].nav_date),
    ).fetchone()[0]
    assert stored == Decimal("99.9999")
    assert count(conn) == 29


def test_new_date_for_same_scheme_is_a_new_row(conn, rows) -> None:
    from datetime import timedelta

    load_rows(conn, rows)
    tomorrow = replace(rows[0], nav_date=rows[0].nav_date + timedelta(days=1))
    counts = load_rows(conn, [tomorrow])
    assert counts.inserted == 1
    assert count(conn) == 30  # history accumulates, one row per scheme per day


def test_duplicate_lines_inside_one_file_are_collapsed(conn, rows) -> None:
    counts = load_rows(conn, rows + [rows[0]])
    assert counts.duplicates == 1
    assert counts.inserted == 29
    assert count(conn) == 29


def test_junk_isins_are_stored_as_null(conn, rows) -> None:
    load_rows(conn, rows)
    isin = conn.execute(
        "SELECT isin_reinvestment FROM raw.amfi_nav WHERE scheme_code = 130565"
    ).fetchone()[0]
    assert isin is None  # the file said "Redeemed"


def test_run_logs_a_successful_run(conn, monkeypatch) -> None:
    monkeypatch.setattr(amfi_nav, "download_nav_file", lambda url: SAMPLE_TEXT)
    amfi_nav.run(conn=conn)
    amfi_nav.run(conn=conn)  # second run on the same data
    runs = conn.execute(
        "SELECT status, rows_read, rows_inserted, rows_unchanged FROM raw.load_runs ORDER BY run_id"
    ).fetchall()
    assert runs[-2:] == [("success", 29, 29, 0), ("success", 29, 0, 29)]
    assert count(conn) == 29


def test_run_with_garbage_file_loads_nothing_and_logs_failure(conn, monkeypatch) -> None:
    monkeypatch.setattr(
        amfi_nav, "download_nav_file", lambda url: "<html>Service Unavailable</html>"
    )
    with pytest.raises(ParseQualityError):
        amfi_nav.run(conn=conn)
    assert count(conn) == 0
    status, error = conn.execute(
        "SELECT status, error FROM raw.load_runs ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    assert status == "failed"
    assert "no data rows" in error
