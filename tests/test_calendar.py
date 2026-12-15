"""Tests for trading calendars, US holidays, and missing-session detection."""

from __future__ import annotations

from datetime import date, datetime
from pathlib import Path

from ohlcv_check.calendar import (
    find_missing_daily_sessions,
    find_missing_intraday_bars,
    load_holiday_file,
    us_equity_holidays,
)
from ohlcv_check.models import ValidationConfig
from ohlcv_check.validator import validate_file


def test_us_equity_holidays_2024() -> None:
    holidays = us_equity_holidays(2024)
    assert date(2024, 1, 1) in holidays  # New Year's Day
    assert date(2024, 1, 15) in holidays  # MLK Day
    assert date(2024, 2, 19) in holidays  # Presidents' Day
    assert date(2024, 3, 29) in holidays  # Good Friday 2024
    assert date(2024, 5, 27) in holidays  # Memorial Day
    assert date(2024, 6, 19) in holidays  # Juneteenth
    assert date(2024, 7, 4) in holidays  # Independence Day
    assert date(2024, 9, 2) in holidays  # Labor Day
    assert date(2024, 11, 28) in holidays  # Thanksgiving
    assert date(2024, 12, 25) in holidays  # Christmas


def test_missing_daily_sessions_respects_us_holidays() -> None:
    # 2024-07-04 (Thu) is Independence Day: Fri 2024-07-05 follows Wed 2024-07-03 cleanly
    timestamps = [
        datetime(2024, 7, 3),
        datetime(2024, 7, 5),
    ]
    assert find_missing_daily_sessions(timestamps, calendar="us") == []
    # Raw weekdays calendar DOES flag 2024-07-04
    missing_weekdays = find_missing_daily_sessions(timestamps, calendar="weekdays")
    assert [m[0] for m in missing_weekdays] == [date(2024, 7, 4)]


def test_missing_daily_session_and_custom_holiday_override(tmp_path: Path) -> None:
    csv_path = tmp_path / "gap.csv"
    csv_path.write_text(
        "\n".join(
            [
                "date,open,high,low,close,volume",
                "2024-03-11,100,102,99,101,1000",
                "2024-03-12,101,103,100,102,1000",
                # Missing Wednesday 2024-03-13
                "2024-03-14,102,104,101,103,1000",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    report = validate_file(csv_path, config=ValidationConfig(calendar="us"))
    missing = [d for d in report.diagnostics if d.code == "MISSING_SESSION"]
    assert len(missing) == 1
    assert missing[0].timestamp == "2024-03-13"

    holiday_file = tmp_path / "holidays.txt"
    holiday_file.write_text("# Exchange outage\n2024-03-13 # special closure\n", encoding="utf-8")
    custom = load_holiday_file(holiday_file)
    report_with_holiday = validate_file(
        csv_path, config=ValidationConfig(calendar="us", custom_holidays=custom)
    )
    assert [d for d in report_with_holiday.diagnostics if d.code == "MISSING_SESSION"] == []


def test_crypto_calendar_expects_weekends() -> None:
    timestamps = [
        datetime(2024, 1, 5),  # Friday
        datetime(2024, 1, 8),  # Monday
    ]
    missing = find_missing_daily_sessions(timestamps, calendar="crypto")
    assert [m[0] for m in missing] == [date(2024, 1, 6), date(2024, 1, 7)]


def test_intraday_missing_bar_detection_ignores_overnight_gap() -> None:
    timestamps = [
        datetime(2024, 1, 2, 9, 30),
        datetime(2024, 1, 2, 9, 35),
        # Missing 9:40 and 9:45 (2 bars)
        datetime(2024, 1, 2, 9, 50),
        # Overnight jump to next morning should NOT count as intraday gap
        datetime(2024, 1, 3, 9, 30),
        datetime(2024, 1, 3, 9, 35),
    ]
    gaps = find_missing_intraday_bars(timestamps, interval_minutes=5)
    assert len(gaps) == 1
    prev_ts, next_ts, count = gaps[0]
    assert prev_ts == datetime(2024, 1, 2, 9, 35)
    assert next_ts == datetime(2024, 1, 2, 9, 50)
    assert count == 2
