"""Tests for the AMFI NAV parser, using a saved sample of the real file.

The fixture (tests/fixtures/amfi_nav_sample.txt) keeps the original CRLF line endings and
covers the edge cases listed in tests/fixtures/README.md.
"""

from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest

from ingestion.amfi_nav import (
    ParseQualityError,
    ParseResult,
    _parse_date,
    check_quality,
    parse_nav_file,
)

FIXTURE = Path(__file__).parent / "fixtures" / "amfi_nav_sample.txt"


@pytest.fixture(scope="module")
def result() -> ParseResult:
    # newline="" stops Python from silently converting CRLF, so we test the real bytes.
    with FIXTURE.open(encoding="utf-8", newline="") as f:
        return parse_nav_file(f.read())


@pytest.fixture(scope="module")
def by_code(result: ParseResult) -> dict:
    return {row.scheme_code: row for row in result.rows}


def test_sample_parses_cleanly(result: ParseResult) -> None:
    assert len(result.rows) == 29
    assert result.bad_lines == 0
    check_quality(result)  # must not raise


def test_header_and_separator_lines_are_not_rows(result: ParseResult) -> None:
    assert all(row.scheme_name for row in result.rows)
    assert all(row.scheme_code > 0 for row in result.rows)


def test_state_machine_stamps_amc_and_category(by_code: dict) -> None:
    row = by_code[135762]
    assert row.amc == "Axis Mutual Fund"
    assert row.scheme_type == "Open Ended Schemes"
    # Curly apostrophe in the real file must survive as-is.
    assert row.category == "Children’s Fund - Childrens' Fund"


def test_close_ended_category_and_amc_change(by_code: dict) -> None:
    row = by_code[130565]
    assert row.amc == "IL&FS Mutual Fund (IDF)"
    assert row.scheme_type == "Close Ended Schemes"
    assert row.category == "Income"


def test_amc_carries_over_when_category_has_no_amc_line(by_code: dict) -> None:
    # "Medium Duration Fund" header is followed directly by data, with no AMC line.
    row = by_code[118554]
    assert row.category == "Debt Scheme - Medium Duration Fund"
    assert row.amc == "Franklin Templeton Mutual Fund"


def test_plan_and_option_present(by_code: dict) -> None:
    row = by_code[135759]
    assert row.plan == "Regular Plan"
    assert row.option == "Growth Option"
    assert by_code[135762].plan == "Direct Plan"


def test_blank_plan_and_option_become_none(by_code: dict) -> None:
    row = by_code[116153]
    assert row.plan is None
    assert row.option is None


def test_junk_isins_become_none_and_real_ones_are_kept(by_code: dict) -> None:
    assert by_code[135762].isin_payout_growth == "INF846K01WO1"
    assert by_code[135762].isin_reinvestment is None  # "-" placeholder
    assert by_code[130565].isin_reinvestment is None  # "Redeemed"
    assert by_code[152713].isin_reinvestment is None  # "HDFCNIVODG" is not an ISIN


def test_isin_with_trailing_space_is_trimmed_not_dropped(by_code: dict) -> None:
    assert by_code[133786].isin_payout_growth is None  # "-"
    assert by_code[133786].isin_reinvestment == "INF178L01BT0"


def test_nav_is_exact_decimal_not_float(by_code: dict) -> None:
    assert by_code[135762].nav == Decimal("31.6418")
    assert isinstance(by_code[135762].nav, Decimal)
    assert by_code[130565].nav == Decimal("1680494.0463")


def test_zero_nav_is_kept(by_code: dict) -> None:
    assert by_code[148304].nav == Decimal("0.0000")


def test_each_row_has_its_own_date(by_code: dict) -> None:
    assert by_code[135762].nav_date == date(2026, 12, 3)
    assert by_code[130565].nav_date == date(2018, 12, 31)  # closed scheme, stale date


def test_parse_date_rejects_garbage() -> None:
    assert _parse_date("03-Dec-2026") == date(2026, 12, 3)
    for bad in ("2026-12-03", "03-Foo-2026", "", "N.A."):
        with pytest.raises(ValueError):
            _parse_date(bad)


GOOD = "135762;INF846K01WO1;-;Axis Children's Fund;Direct Plan;Growth Option;31.6418;03-Dec-2026"


def test_bad_lines_are_counted_and_skipped_not_raised() -> None:
    text = "\n".join(
        [
            "Axis Mutual Fund",
            GOOD,
            "1;2;3",  # wrong number of fields
            "135763;INF846K01WP8;-;Name;Direct Plan;Growth;N.A.;03-Dec-2026",  # bad NAV
            "abc;INF846K01WP8;-;Name;Direct Plan;Growth;1.0;03-Dec-2026",  # bad code
        ]
    )
    result = parse_nav_file(text)
    assert len(result.rows) == 1
    assert result.bad_lines == 3
    assert len(result.bad_line_samples) == 3


def test_quality_gate_blocks_when_too_many_lines_are_bad() -> None:
    # 1 good + 1 bad = 50% bad, far over the 1% limit.
    result = parse_nav_file("\n".join(["Axis Mutual Fund", GOOD, "1;2;3"]))
    with pytest.raises(ParseQualityError, match="unreadable"):
        check_quality(result)


def test_quality_gate_allows_a_few_bad_lines_in_a_big_file() -> None:
    result = parse_nav_file("\n".join([GOOD] * 200 + ["1;2;3"]))  # 1 of 201 = 0.5%
    assert result.bad_lines == 1
    check_quality(result)  # must not raise


def test_quality_gate_blocks_empty_or_wrong_file() -> None:
    with pytest.raises(ParseQualityError, match="no data rows"):
        check_quality(parse_nav_file("<html>Service unavailable</html>"))
    with pytest.raises(ParseQualityError, match="no data rows"):
        check_quality(parse_nav_file(""))
