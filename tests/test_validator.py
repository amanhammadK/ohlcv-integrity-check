"""Tests for core OHLCV validation rules, loaders, and multi-symbol handling."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ohlcv_check import (
    ColumnMapping,
    DataLoadError,
    Severity,
    ValidationConfig,
    match_split_ratio,
    validate_file,
)


def _write_csv(path: Path, header: str, rows: list[str]) -> Path:
    path.write_text("\n".join([header, *rows]) + "\n", encoding="utf-8")
    return path


def test_clean_daily_csv_passes(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "clean.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,100.0,102.5,99.5,101.8,1500000",
            "2024-01-03,101.5,103.0,100.8,102.4,1420000",
            "2024-01-04,102.6,104.2,101.9,103.9,1610000",
            "2024-01-05,103.8,105.0,103.0,104.5,1580000",
        ],
    )
    report = validate_file(csv_path)
    assert report.passed(strict=True)
    assert report.error_count == 0
    assert report.warning_count == 0
    assert report.parsed_bars == 4
    assert len(report.summaries) == 1
    assert report.summaries[0].inferred_cadence == "daily"


def test_ohlc_bar_inversions_detected(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "inverted.csv",
        "timestamp,open,high,low,close,volume",
        [
            "2024-01-02,100.0,102.0,99.0,101.0,10000",
            "2024-01-03,105.0,103.0,99.0,101.0,12000",  # open > high
            "2024-01-04,101.0,102.0,104.0,103.0,11000",  # low > high, open < low, close < low
            "2024-01-05,101.0,103.0,100.0,98.0,13000",  # close < low
        ],
    )
    report = validate_file(csv_path)
    inversions = [d for d in report.diagnostics if d.code == "OHLC_INVERSION"]
    assert len(inversions) == 3
    assert all(d.severity is Severity.ERROR for d in inversions)
    assert [d.row for d in inversions] == [3, 4, 5]


def test_negative_zero_and_non_finite_values(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "bad_nums.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,-5.0,10.0,-6.0,9.0,1000",
            "2024-01-03,10.0,11.0,9.0,10.5,-500",
            "2024-01-04,0.0,0.0,0.0,0.0,100",
            "2024-01-05,NaN,12.0,9.0,11.0,1000",
        ],
    )
    report = validate_file(csv_path)
    codes = {d.code for d in report.diagnostics}
    assert "NEGATIVE_PRICE" in codes
    assert "NEGATIVE_VOLUME" in codes
    assert "NON_POSITIVE_PRICE" in codes
    assert "NON_FINITE_VALUE" in codes

    # Allowing zero price suppresses NON_POSITIVE_PRICE
    report_allow_zero = validate_file(csv_path, config=ValidationConfig(allow_zero_price=True))
    assert "NON_POSITIVE_PRICE" not in {d.code for d in report_allow_zero.diagnostics}


def test_unadjusted_split_and_symbol_collision_detection(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "splits.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,200.0,204.0,198.0,202.0,500000",
            # Clean 2:1 forward split overnight (202 -> 101)
            "2024-01-03,101.0,103.0,100.0,102.0,1200000",
            # 1:5 reverse split overnight (102 -> 510)
            "2024-01-04,510.0,515.0,505.0,512.0,250000",
            # Arbitrary +42% jump not matching a standard split ratio (symbol collision)
            "2024-01-05,727.0,730.0,720.0,725.0,300000",
        ],
    )
    report = validate_file(csv_path)
    splits = [d for d in report.diagnostics if d.code == "UNADJUSTED_SPLIT"]
    jumps = [d for d in report.diagnostics if d.code == "OVERNIGHT_JUMP"]

    assert len(splits) == 2
    assert splits[0].details["suspected_split_ratio"] == "2:1"
    assert splits[1].details["suspected_split_ratio"] == "1:5"
    assert len(jumps) == 1
    assert jumps[0].row == 5


def test_match_split_ratio_helper() -> None:
    hit = match_split_ratio(prev_close=400.0, curr_open=100.5, tolerance=0.05)
    assert hit is not None
    assert hit[0] == "4:1"
    assert match_split_ratio(prev_close=100.0, curr_open=142.0, tolerance=0.05) is None


def test_stale_flat_runs_and_zero_volume(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "stale.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,50.0,51.0,49.5,50.5,10000",
            "2024-01-03,50.5,50.5,50.5,50.5,0",
            "2024-01-04,50.5,50.5,50.5,50.5,0",
            "2024-01-05,50.5,50.5,50.5,50.5,0",
            "2024-01-08,51.0,52.0,50.8,51.5,12000",
        ],
    )
    report = validate_file(csv_path)
    stale = [d for d in report.diagnostics if d.code == "STALE_FLAT_RUN"]
    zero_vol = [d for d in report.diagnostics if d.code == "ZERO_VOLUME_BAR"]

    assert len(stale) == 1
    assert stale[0].severity is Severity.ERROR
    assert stale[0].details["run_length"] == 3
    assert stale[0].details["frozen_price"] is True
    assert stale[0].details["all_zero_volume"] is True
    assert len(zero_vol) == 3

    # Moving-price flat bars with positive volume produce WARNING, not ERROR
    csv_moving_flat = _write_csv(
        tmp_path / "moving_flat.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,50.0,50.0,50.0,50.0,100",
            "2024-01-03,51.0,51.0,51.0,51.0,120",
            "2024-01-04,52.0,52.0,52.0,52.0,150",
        ],
    )
    moving_report = validate_file(csv_moving_flat)
    moving_stale = [d for d in moving_report.diagnostics if d.code == "STALE_FLAT_RUN"]
    assert len(moving_stale) == 1
    assert moving_stale[0].severity is Severity.WARNING


def test_duplicate_and_out_of_order_timestamps(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "ordering.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,100,102,99,101,1000",
            "2024-01-04,102,104,101,103,1100",
            "2024-01-03,101,103,100,102,1050",  # out of order
            "2024-01-04,102,104,101,103,1100",  # duplicate
        ],
    )
    report = validate_file(csv_path)
    codes = [d.code for d in report.diagnostics]
    assert "OUT_OF_ORDER_TIMESTAMP" in codes
    assert "DUPLICATE_TIMESTAMP" in codes
    assert not report.passed()


def test_multi_symbol_jsonl_validation_isolates_symbols(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "multi.jsonl"
    records = [
        {
            "ts": "2024-01-02",
            "ticker": "AAPL",
            "o": 185.0,
            "h": 188.0,
            "l": 184.0,
            "c": 186.0,
            "v": 1000,
        },
        {
            "ts": "2024-01-03",
            "ticker": "AAPL",
            "o": 185.5,
            "h": 187.0,
            "l": 184.5,
            "c": 185.0,
            "v": 1100,
        },
        # Very different price scale for MSFT must NOT trigger overnight jump against AAPL
        {
            "ts": "2024-01-02",
            "ticker": "MSFT",
            "o": 374.0,
            "h": 376.0,
            "l": 370.0,
            "c": 371.0,
            "v": 2000,
        },
        {
            "ts": "2024-01-03",
            "ticker": "MSFT",
            "o": 371.5,
            "h": 373.0,
            "l": 369.0,
            "c": 370.5,
            "v": 1800,
        },
    ]
    jsonl_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    report = validate_file(jsonl_path)
    assert report.passed(strict=True)
    assert report.symbols == ["AAPL", "MSFT"]
    assert len(report.summaries) == 2


def test_malformed_jsonl_and_column_override(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "malformed.jsonl"
    jsonl_path.write_text(
        "\n".join(
            [
                '{"dt": "2024-01-02", "px_o": 10, "px_h": 12, "px_l": 9, "px_c": 11, "qty": 100}',
                "{not valid json",
                '{"dt": "bad-date", "px_o": 11, "px_h": 12, "px_l": 10, "px_c": 11.5, "qty": 120}',
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    mapping = ColumnMapping(
        timestamp="dt", open="px_o", high="px_h", low="px_l", close="px_c", volume="qty"
    )
    report = validate_file(jsonl_path, columns=mapping)
    parse_errors = [d for d in report.diagnostics if d.code == "PARSE_ERROR"]
    assert len(parse_errors) == 2
    assert report.parsed_bars == 1


def test_rule_filtering_only_and_ignore(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "mixed.csv",
        "date,open,high,low,close,volume",
        [
            "2024-01-02,100,102,99,101,0",
            "2024-01-03,105,103,99,101,1000",  # OHLC inversion
        ],
    )
    only_report = validate_file(
        csv_path, config=ValidationConfig(only_codes=frozenset({"OHLC_INVERSION"}))
    )
    assert {d.code for d in only_report.diagnostics} == {"OHLC_INVERSION"}

    ignore_report = validate_file(
        csv_path,
        config=ValidationConfig(ignore_codes=frozenset({"OHLC_INVERSION", "ZERO_VOLUME_BAR"})),
    )
    assert ignore_report.diagnostics == []


def test_missing_required_column_raises_data_load_error(tmp_path: Path) -> None:
    csv_path = _write_csv(
        tmp_path / "incomplete.csv",
        "date,open,high,low,close",
        ["2024-01-02,100,102,99,101"],
    )
    with pytest.raises(DataLoadError, match="volume"):
        validate_file(csv_path)
