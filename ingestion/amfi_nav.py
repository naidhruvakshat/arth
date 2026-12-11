"""Download the daily AMFI NAV file and parse it into typed rows.

Source: https://www.amfiindia.com/spages/NAVAll.txt (redirects to portal.amfiindia.com).

File format (inspected 2026-12-04, see docs/BUILD_LOG.md):
  * UTF-8, CRLF line endings, ';' separated.
  * One header row, then blocks of lines. A line is one of:
      - category header   "Open Ended Schemes(Debt Scheme - Credit Risk Fund)"
      - fund house (AMC)  "Franklin Templeton Mutual Fund"
      - data row          8 fields: code;ISIN payout/growth;ISIN reinvest;name;plan;option;NAV;date
      - separator         a blank or whitespace-only line
  * Category and AMC are NOT on the data rows, so the parser keeps state: it remembers the
    most recent category and AMC and stamps them on every data row that follows.
"""

from __future__ import annotations

import logging
import os
import re
import sys
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation

import httpx
import psycopg

from arth.db import get_connection

logger = logging.getLogger(__name__)

AMFI_NAV_URL = "https://www.amfiindia.com/spages/NAVAll.txt"
DATA_FIELD_COUNT = 8
MAX_BAD_LINE_RATIO = 0.01  # abort the run if more than 1% of data lines are unreadable

_ISIN = re.compile(r"^IN[A-Z0-9]{10}$")
_CATEGORY = re.compile(
    r"^(?P<kind>(?:Open|Close) Ended Schemes|Interval Fund Schemes)\s*\((?P<name>.*)\)$"
)
_MONTHS = {
    m: i
    for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        start=1,
    )
}  # explicit map: strptime("%b") depends on the machine's locale
_DATE = re.compile(r"^(\d{2})-([A-Za-z]{3})-(\d{4})$")


class ParseQualityError(Exception):
    """Too many lines could not be parsed: the file format has probably changed."""


@dataclass(frozen=True, slots=True)
class NavRow:
    scheme_code: int
    isin_payout_growth: str | None
    isin_reinvestment: str | None
    scheme_name: str
    plan: str | None  # "Direct Plan" / "Regular Plan" / None for older schemes
    option: str | None
    nav: Decimal
    nav_date: date
    amc: str | None
    scheme_type: (
        str | None
    )  # "Open Ended Schemes" / "Close Ended Schemes" / "Interval Fund Schemes"
    category: str | None


@dataclass(slots=True)
class ParseResult:
    rows: list[NavRow] = field(default_factory=list)
    bad_lines: int = 0
    bad_line_samples: list[str] = field(default_factory=list)  # first few, for the log

    @property
    def data_lines(self) -> int:
        return len(self.rows) + self.bad_lines


def download_nav_file(url: str = AMFI_NAV_URL) -> str:
    """Fetch the NAV file and return its text. Follows redirects, retries connection errors."""
    transport = httpx.HTTPTransport(retries=3)
    with httpx.Client(
        transport=transport,
        follow_redirects=True,
        timeout=httpx.Timeout(60.0),
        headers={"User-Agent": "arth-ingestion/0.1"},
    ) as client:
        response = client.get(url)
        response.raise_for_status()
    logger.info("downloaded %s: %d bytes from %s", url, len(response.content), response.url)
    return response.content.decode("utf-8")


def _clean_isin(value: str) -> str | None:
    """Keep real ISINs; map '-', 'Redeemed', and other junk to None."""
    value = value.strip()
    return value if _ISIN.match(value) else None


def _clean_text(value: str) -> str | None:
    value = value.strip()
    return value or None


def _parse_date(value: str) -> date:
    match = _DATE.match(value.strip())
    if not match or match.group(2).title() not in _MONTHS:
        raise ValueError(f"bad date: {value!r}")
    return date(int(match.group(3)), _MONTHS[match.group(2).title()], int(match.group(1)))


def _parse_data_line(
    line: str, amc: str | None, scheme_type: str | None, category: str | None
) -> NavRow:
    fields = line.split(";")
    if len(fields) != DATA_FIELD_COUNT:
        raise ValueError(f"expected {DATA_FIELD_COUNT} fields, got {len(fields)}")
    code, isin_a, isin_b, name, plan, option, nav, nav_date = (f.strip() for f in fields)
    try:
        return NavRow(
            scheme_code=int(code),
            isin_payout_growth=_clean_isin(isin_a),
            isin_reinvestment=_clean_isin(isin_b),
            scheme_name=name,
            plan=_clean_text(plan),
            option=_clean_text(option),
            nav=Decimal(nav),
            nav_date=_parse_date(nav_date),
            amc=amc,
            scheme_type=scheme_type,
            category=category,
        )
    except InvalidOperation as exc:
        raise ValueError(f"bad NAV: {nav!r}") from exc


def parse_nav_file(text: str) -> ParseResult:
    """Parse the whole file. Bad data lines are counted and skipped, never raised."""
    result = ParseResult()
    amc: str | None = None
    scheme_type: str | None = None
    category: str | None = None

    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("Scheme Code;"):
            continue  # separator or the column-header row

        if ";" in line:
            try:
                result.rows.append(_parse_data_line(line, amc, scheme_type, category))
            except ValueError as exc:
                result.bad_lines += 1
                if len(result.bad_line_samples) < 5:
                    result.bad_line_samples.append(f"{exc}: {line[:120]}")
            continue

        header = _CATEGORY.match(line)
        if header:
            scheme_type, category = header.group("kind"), header.group("name").strip()
        else:
            amc = line  # a lone text line that is not a category must be a fund house name

    return result


def check_quality(result: ParseResult, max_bad_ratio: float = MAX_BAD_LINE_RATIO) -> None:
    """Data quality gate: refuse to continue if the file looks wrong."""
    if not result.rows:
        raise ParseQualityError("no data rows parsed; the file format has probably changed")
    ratio = result.bad_lines / result.data_lines
    if ratio > max_bad_ratio:
        raise ParseQualityError(
            f"{result.bad_lines} of {result.data_lines} data lines unreadable "
            f"({ratio:.1%} > {max_bad_ratio:.0%}); samples: {result.bad_line_samples}"
        )


# --------------------------------------------------------------------------------------
# Loading into Postgres
# --------------------------------------------------------------------------------------

DDL = """
CREATE SCHEMA IF NOT EXISTS raw;

CREATE TABLE IF NOT EXISTS raw.amfi_nav (
    scheme_code        integer      NOT NULL,
    nav_date           date         NOT NULL,
    isin_payout_growth text,
    isin_reinvestment  text,
    scheme_name        text         NOT NULL,
    plan               text,
    option             text,
    nav                numeric      NOT NULL,
    amc                text,
    scheme_type        text,
    category           text,
    loaded_at          timestamptz  NOT NULL DEFAULT now(),
    updated_at         timestamptz  NOT NULL DEFAULT now(),
    PRIMARY KEY (scheme_code, nav_date)
);

CREATE TABLE IF NOT EXISTS raw.load_runs (
    run_id         bigserial    PRIMARY KEY,
    source         text         NOT NULL,
    started_at     timestamptz  NOT NULL DEFAULT now(),
    finished_at    timestamptz,
    status         text         NOT NULL DEFAULT 'running',
    rows_read      integer,
    rows_inserted  integer,
    rows_updated   integer,
    rows_unchanged integer,
    rows_duplicate integer,
    bad_lines      integer,
    error          text
);
"""

# Temporary holding table: exists only inside the load transaction, then vanishes.
CREATE_STAGING = """
CREATE TEMP TABLE stg_amfi_nav ON COMMIT DROP AS
SELECT scheme_code, nav_date, isin_payout_growth, isin_reinvestment, scheme_name,
       plan, option, nav, amc, scheme_type, category
FROM raw.amfi_nav WITH NO DATA
"""

COPY_STAGING = """
COPY stg_amfi_nav (scheme_code, nav_date, isin_payout_growth, isin_reinvestment, scheme_name,
                   plan, option, nav, amc, scheme_type, category)
FROM STDIN
"""

# Upsert: insert new rows; for existing (scheme_code, nav_date) update ONLY if something changed.
# RETURNING gives one line per row actually inserted or updated; xmax = 0 means "inserted".
# Rows that already match are skipped silently, so rerunning changes nothing.
UPSERT = """
INSERT INTO raw.amfi_nav AS t (
    scheme_code, nav_date, isin_payout_growth, isin_reinvestment, scheme_name,
    plan, option, nav, amc, scheme_type, category)
SELECT scheme_code, nav_date, isin_payout_growth, isin_reinvestment, scheme_name,
       plan, option, nav, amc, scheme_type, category
FROM stg_amfi_nav
ON CONFLICT (scheme_code, nav_date) DO UPDATE SET
    isin_payout_growth = EXCLUDED.isin_payout_growth,
    isin_reinvestment  = EXCLUDED.isin_reinvestment,
    scheme_name        = EXCLUDED.scheme_name,
    plan               = EXCLUDED.plan,
    option             = EXCLUDED.option,
    nav                = EXCLUDED.nav,
    amc                = EXCLUDED.amc,
    scheme_type        = EXCLUDED.scheme_type,
    category           = EXCLUDED.category,
    updated_at         = now()
WHERE (t.isin_payout_growth, t.isin_reinvestment, t.scheme_name, t.plan, t.option,
       t.nav, t.amc, t.scheme_type, t.category)
      IS DISTINCT FROM
      (EXCLUDED.isin_payout_growth, EXCLUDED.isin_reinvestment, EXCLUDED.scheme_name,
       EXCLUDED.plan, EXCLUDED.option, EXCLUDED.nav, EXCLUDED.amc, EXCLUDED.scheme_type,
       EXCLUDED.category)
RETURNING (xmax = 0) AS inserted
"""


@dataclass(frozen=True, slots=True)
class LoadCounts:
    rows_read: int = 0
    inserted: int = 0
    updated: int = 0
    unchanged: int = 0
    duplicates: int = 0  # same (scheme_code, date) twice inside one file; last one wins
    bad_lines: int = 0


def ensure_schema(conn: psycopg.Connection) -> None:
    """Create the raw schema and tables if missing. Safe to run every time."""
    conn.execute(DDL)


def _row_tuple(row: NavRow) -> tuple:
    return (
        row.scheme_code,
        row.nav_date,
        row.isin_payout_growth,
        row.isin_reinvestment,
        row.scheme_name,
        row.plan,
        row.option,
        row.nav,
        row.amc,
        row.scheme_type,
        row.category,
    )


def load_rows(conn: psycopg.Connection, rows: list[NavRow]) -> LoadCounts:
    """Upsert rows into raw.amfi_nav in ONE transaction. Idempotent.

    Steps: (1) drop in-file duplicates, (2) bulk-copy into a temp table, (3) merge into the
    real table. If anything fails, the transaction rolls back and the table is untouched.
    """
    unique = {(r.scheme_code, r.nav_date): r for r in rows}  # last occurrence wins
    duplicates = len(rows) - len(unique)

    with conn.transaction(), conn.cursor() as cur:
        cur.execute("DROP TABLE IF EXISTS pg_temp.stg_amfi_nav")  # safe inside a bigger transaction
        cur.execute(CREATE_STAGING)
        with cur.copy(COPY_STAGING) as copy:
            for row in unique.values():
                copy.write_row(_row_tuple(row))
        cur.execute(UPSERT)
        flags = [r[0] for r in cur.fetchall()]
        cur.execute("DROP TABLE stg_amfi_nav")

    inserted = sum(flags)
    updated = len(flags) - inserted
    return LoadCounts(
        rows_read=len(rows),
        inserted=inserted,
        updated=updated,
        unchanged=len(unique) - len(flags),
        duplicates=duplicates,
    )


def _start_run(conn: psycopg.Connection, source: str) -> int:
    # Written outside the load transaction, so a failed load still leaves a 'failed' record.
    row = conn.execute(
        "INSERT INTO raw.load_runs (source) VALUES (%s) RETURNING run_id", (source,)
    ).fetchone()
    return row[0]


def _finish_run(
    conn: psycopg.Connection,
    run_id: int,
    status: str,
    counts: LoadCounts,
    error: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE raw.load_runs
        SET finished_at = now(), status = %s, rows_read = %s, rows_inserted = %s,
            rows_updated = %s, rows_unchanged = %s, rows_duplicate = %s, bad_lines = %s,
            error = %s
        WHERE run_id = %s
        """,
        (
            status,
            counts.rows_read,
            counts.inserted,
            counts.updated,
            counts.unchanged,
            counts.duplicates,
            counts.bad_lines,
            error,
            run_id,
        ),
    )


def run(url: str = AMFI_NAV_URL, conn: psycopg.Connection | None = None) -> LoadCounts:
    """Full pipeline: download -> parse -> quality gate -> load -> log the run."""
    own_connection = conn is None
    conn = conn or get_connection()
    try:
        ensure_schema(conn)
        run_id = _start_run(conn, url)
        counts = LoadCounts()
        try:
            result = parse_nav_file(download_nav_file(url))
            counts = LoadCounts(rows_read=len(result.rows), bad_lines=result.bad_lines)
            if result.bad_lines:
                logger.warning(
                    "skipped %d bad lines, e.g. %s", result.bad_lines, result.bad_line_samples
                )
            check_quality(result)
            loaded = load_rows(conn, result.rows)
            counts = LoadCounts(**{**_as_dict(loaded), "bad_lines": result.bad_lines})
        except Exception as exc:
            _finish_run(conn, run_id, "failed", counts, error=f"{type(exc).__name__}: {exc}"[:2000])
            logger.error("run %d FAILED: %s", run_id, exc)
            raise
        _finish_run(conn, run_id, "success", counts)
        logger.info(
            "run %d OK: read=%d inserted=%d updated=%d unchanged=%d duplicates=%d bad_lines=%d",
            run_id,
            counts.rows_read,
            counts.inserted,
            counts.updated,
            counts.unchanged,
            counts.duplicates,
            counts.bad_lines,
        )
        return counts
    finally:
        if own_connection:
            conn.close()


def _as_dict(counts: LoadCounts) -> dict:
    return {name: getattr(counts, name) for name in LoadCounts.__slots__}


def main() -> int:
    logging.basicConfig(
        level=os.environ.get("LOG_LEVEL", "INFO"),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    try:
        run()
    except Exception:  # already logged in run(); here we only set the exit code for schedulers
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
