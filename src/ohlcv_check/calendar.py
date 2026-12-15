"""Trading session calendars and missing-session detection."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path


def _observed_us_holiday(d: date) -> date:
    """Apply standard NYSE observed-holiday shift for weekend dates."""
    if d.weekday() == 5:  # Saturday -> Friday
        return d - timedelta(days=1)
    if d.weekday() == 6:  # Sunday -> Monday
        return d + timedelta(days=1)
    return d


def _nth_weekday(year: int, month: int, weekday: int, nth: int) -> date:
    """Return the nth occurrence (1-based) of weekday (0=Mon..6=Sun) in month."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + (nth - 1) * 7)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    """Return the last occurrence of weekday (0=Mon..6=Sun) in month."""
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = next_month - timedelta(days=1)
    offset = (last_day.weekday() - weekday) % 7
    return last_day - timedelta(days=offset)


def _easter_sunday(year: int) -> date:
    """Compute Gregorian Easter Sunday using the Anonymous/Meeus-Jones-Butcher algorithm."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    ell = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * ell) // 451
    month = (h + ell - 7 * m + 114) // 31
    day = ((h + ell - 7 * m + 114) % 31) + 1
    return date(year, month, day)


def us_equity_holidays(year: int) -> set[date]:
    """Return standard NYSE/NASDAQ full-day market holidays for a given calendar year."""
    holidays: set[date] = set()

    # New Year's Day (if Jan 1 is Saturday, observed on prior Dec 31 which belongs to year-1,
    # unless checked across years; NYSE historically does not close on Dec 31 if Jan 1 is Sat,
    # while Sunday Jan 1 is observed on Monday Jan 2).
    jan1 = date(year, 1, 1)
    if jan1.weekday() == 6:
        holidays.add(date(year, 1, 2))
    elif jan1.weekday() < 5:
        holidays.add(jan1)

    # Martin Luther King Jr. Day (3rd Monday in January, observed by NYSE since 1998)
    if year >= 1998:
        holidays.add(_nth_weekday(year, 1, 0, 3))

    # Presidents' Day / Washington's Birthday (3rd Monday in February)
    holidays.add(_nth_weekday(year, 2, 0, 3))

    # Good Friday (Friday before Easter Sunday)
    holidays.add(_easter_sunday(year) - timedelta(days=2))

    # Memorial Day (last Monday in May)
    holidays.add(_last_weekday(year, 5, 0))

    # Juneteenth National Independence Day (observed by NYSE since 2022)
    if year >= 2022:
        holidays.add(_observed_us_holiday(date(year, 6, 19)))

    # Independence Day (July 4)
    holidays.add(_observed_us_holiday(date(year, 7, 4)))

    # Labor Day (1st Monday in September)
    holidays.add(_nth_weekday(year, 9, 0, 1))

    # Thanksgiving Day (4th Thursday in November)
    holidays.add(_nth_weekday(year, 11, 3, 4))

    # Christmas Day (December 25)
    holidays.add(_observed_us_holiday(date(year, 12, 25)))

    return holidays


def load_holiday_file(path: str | Path) -> frozenset[str]:
    """Load ISO dates (YYYY-MM-DD) from a newline-delimited file, ignoring comments."""
    holidays: set[str] = set()
    content = Path(path).read_text(encoding="utf-8")
    for line in content.splitlines():
        cleaned = line.split("#", 1)[0].strip()
        if not cleaned:
            continue
        parsed = date.fromisoformat(cleaned)
        holidays.add(parsed.isoformat())
    return frozenset(holidays)


def build_holiday_set(
    start_year: int,
    end_year: int,
    calendar: str = "us",
    custom_holidays: frozenset[str] = frozenset(),
) -> set[date]:
    """Build the set of holiday dates for the requested calendar and custom overrides."""
    cal = calendar.strip().lower()
    if cal not in {"us", "weekdays", "none", "crypto"}:
        raise ValueError(
            f"Unsupported calendar '{calendar}'. Expected one of: us, weekdays, crypto, none."
        )

    holidays: set[date] = set()
    if cal == "us":
        for year in range(start_year, end_year + 1):
            holidays.update(us_equity_holidays(year))

    for iso_str in custom_holidays:
        holidays.add(date.fromisoformat(iso_str))

    return holidays


def infer_cadence_minutes(timestamps: list[datetime]) -> tuple[str, int | None]:
    """Infer bar cadence from positive timestamp deltas.

    Returns (label, minutes_or_none). For daily/multi-day series returns ('daily', None).
    """
    if len(timestamps) < 2:
        return ("unknown", None)

    deltas_sec: list[float] = []
    for prev, curr in zip(timestamps, timestamps[1:], strict=False):
        diff = (curr - prev).total_seconds()
        if diff > 0:
            deltas_sec.append(diff)

    if not deltas_sec:
        return ("unknown", None)

    deltas_sec.sort()
    median_sec = deltas_sec[len(deltas_sec) // 2]

    if median_sec >= 20 * 3600:
        if median_sec >= 5 * 86400:
            return ("weekly", None)
        return ("daily", None)

    minutes = max(1, round(median_sec / 60.0))
    if minutes % 60 == 0:
        return (f"{minutes // 60}h", minutes)
    return (f"{minutes}m", minutes)


def find_missing_daily_sessions(
    timestamps: list[datetime],
    calendar: str = "us",
    custom_holidays: frozenset[str] = frozenset(),
    max_results: int = 200,
) -> list[tuple[date, date, date]]:
    """Find missing daily sessions between consecutive sorted bars.

    Returns a list of tuples: (missing_date, prev_bar_date, next_bar_date).
    """
    cal = calendar.strip().lower()
    if cal == "none" or len(timestamps) < 2:
        return []

    unique_dates = sorted({ts.date() for ts in timestamps})
    if len(unique_dates) < 2:
        return []

    holidays = build_holiday_set(
        unique_dates[0].year,
        unique_dates[-1].year,
        calendar=cal,
        custom_holidays=custom_holidays,
    )

    missing: list[tuple[date, date, date]] = []
    for prev_d, next_d in zip(unique_dates, unique_dates[1:], strict=False):
        cursor = prev_d + timedelta(days=1)
        while cursor < next_d:
            is_expected = True
            if cal in {"us", "weekdays"} and cursor.weekday() >= 5:
                is_expected = False
            if cursor in holidays:
                is_expected = False

            if is_expected:
                missing.append((cursor, prev_d, next_d))
                if len(missing) >= max_results:
                    return missing
            cursor += timedelta(days=1)

    return missing


def find_missing_intraday_bars(
    timestamps: list[datetime],
    interval_minutes: int,
    max_results: int = 200,
) -> list[tuple[datetime, datetime, int]]:
    """Detect missing intraday bars within the same trading date.

    Overnight session gaps (different calendar dates) are ignored here.
    Returns tuples of (prev_timestamp, next_timestamp, missing_bar_count).
    """
    if interval_minutes <= 0 or len(timestamps) < 2:
        return []

    expected_sec = interval_minutes * 60
    gaps: list[tuple[datetime, datetime, int]] = []
    ordered = sorted(timestamps)

    for prev_ts, next_ts in zip(ordered, ordered[1:], strict=False):
        if prev_ts.date() != next_ts.date():
            continue
        delta_sec = (next_ts - prev_ts).total_seconds()
        if delta_sec > expected_sec * 1.5:
            missing_count = max(1, round(delta_sec / expected_sec) - 1)
            gaps.append((prev_ts, next_ts, missing_count))
            if len(gaps) >= max_results:
                return gaps

    return gaps
