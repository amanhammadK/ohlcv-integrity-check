"""Command-line interface for ohlcv-check."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence

from ohlcv_check import __version__
from ohlcv_check.calendar import load_holiday_file
from ohlcv_check.leakage import check_leakage_file
from ohlcv_check.loader import DataLoadError
from ohlcv_check.models import ColumnMapping, LeakageConfig, ValidationConfig
from ohlcv_check.reporter import (
    format_inspect_report,
    format_leakage_report,
    format_validation_report,
)
from ohlcv_check.validator import validate_file


def _parse_csv_list(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ()
    return tuple(item.strip() for item in raw.split(",") if item.strip())


def _parse_horizons(raw: str) -> tuple[int, ...]:
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if not parts:
        raise ValueError("Horizons cannot be empty.")
    values: list[int] = []
    for part in parts:
        h = int(part)
        if h < 1:
            raise ValueError(f"Horizon must be >= 1, got {h}.")
        values.append(h)
    return tuple(values)


def _add_column_override_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_argument_group("column overrides")
    group.add_argument("--timestamp-col", default=None, help="Timestamp/date column name.")
    group.add_argument("--open-col", default=None, help="Open price column name.")
    group.add_argument("--high-col", default=None, help="High price column name.")
    group.add_argument("--low-col", default=None, help="Low price column name.")
    group.add_argument("--close-col", default=None, help="Close price column name.")
    group.add_argument("--volume-col", default=None, help="Volume column name.")
    group.add_argument("--symbol-col", default=None, help="Symbol/ticker column name.")


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="ohlcv-check",
        description=(
            "Quant market-data validator detecting OHLC bar inversions, unadjusted stock "
            "splits, stale zero-volume bars, missing sessions, and lookahead leakage."
        ),
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"%(prog)s {__version__}",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # validate subcommand
    val = subparsers.add_parser(
        "validate",
        help="Validate an OHLCV CSV or JSONL price history before backtesting.",
    )
    val.add_argument("path", help="Path to OHLCV CSV or JSONL file.")
    val.add_argument(
        "--input-format",
        choices=("csv", "jsonl"),
        default=None,
        help="Force input format instead of auto-detecting from extension/content.",
    )
    val.add_argument(
        "--format",
        choices=("text", "json", "jsonl"),
        default="text",
        help="Diagnostic output format (default: text).",
    )
    val.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures (exit code 1).",
    )
    val.add_argument(
        "--jump-threshold",
        type=float,
        default=0.30,
        help="Overnight jump threshold as a decimal fraction (default: 0.30 = 30%%).",
    )
    val.add_argument(
        "--split-tolerance",
        type=float,
        default=0.05,
        help="Relative tolerance when matching common stock split ratios (default: 0.05).",
    )
    val.add_argument(
        "--min-flat-run",
        type=int,
        default=3,
        help="Minimum consecutive O=H=L=C bars to flag as STALE_FLAT_RUN (default: 3).",
    )
    val.add_argument(
        "--no-zero-volume",
        action="store_true",
        help="Do not emit ZERO_VOLUME_BAR warnings.",
    )
    val.add_argument(
        "--allow-zero-price",
        action="store_true",
        help="Allow zero OHLC prices without emitting NON_POSITIVE_PRICE errors.",
    )
    val.add_argument(
        "--calendar",
        choices=("us", "weekdays", "crypto", "none"),
        default="us",
        help="Expected trading calendar for missing-session detection (default: us).",
    )
    val.add_argument(
        "--holidays",
        default=None,
        help="Path to a newline-delimited YYYY-MM-DD custom holiday file.",
    )
    val.add_argument(
        "--interval-minutes",
        type=int,
        default=None,
        help="Expected intraday bar interval in minutes for gap detection.",
    )
    val.add_argument(
        "--only",
        default=None,
        help="Comma-separated diagnostic codes to include (e.g. OHLC_INVERSION,UNADJUSTED_SPLIT).",
    )
    val.add_argument(
        "--ignore",
        default=None,
        help="Comma-separated diagnostic codes to suppress.",
    )
    val.add_argument(
        "--max-diagnostics",
        type=int,
        default=50,
        help="Maximum diagnostics shown in text output (0 for unlimited, default: 50).",
    )
    _add_column_override_args(val)

    # check-leakage subcommand
    leak = subparsers.add_parser(
        "check-leakage",
        help="Check a feature table for lookahead leakage against forward returns.",
    )
    leak.add_argument("path", help="Path to feature table CSV or JSONL file.")
    leak.add_argument(
        "--input-format",
        choices=("csv", "jsonl"),
        default=None,
        help="Force input format instead of auto-detecting.",
    )
    leak.add_argument(
        "--format",
        choices=("text", "json", "jsonl"),
        default="text",
        help="Output format (default: text).",
    )
    leak.add_argument(
        "--strict",
        action="store_true",
        help="Treat warnings as failures (exit code 1).",
    )
    leak.add_argument(
        "--horizons",
        default="1",
        help="Comma-separated forward return horizons in bars (default: 1).",
    )
    leak.add_argument(
        "--target",
        default=None,
        help="Explicit target column name (defaults to forward return computed from close).",
    )
    leak.add_argument(
        "--features",
        default=None,
        help="Comma-separated feature columns to audit (defaults to all numeric non-OHLCV).",
    )
    leak.add_argument(
        "--exclude",
        default=None,
        help="Comma-separated column names to exclude from leakage audit.",
    )
    leak.add_argument(
        "--warn-corr",
        type=float,
        default=0.25,
        help="Absolute correlation threshold for WARNING (default: 0.25).",
    )
    leak.add_argument(
        "--error-corr",
        type=float,
        default=0.50,
        help="Absolute correlation threshold for ERROR (default: 0.50).",
    )
    leak.add_argument(
        "--min-t-stat",
        type=float,
        default=3.0,
        help="Minimum |t-stat| / z-score required to trigger leakage diagnostics (default: 3.0).",
    )
    leak.add_argument(
        "--min-samples",
        type=int,
        default=15,
        help="Minimum valid paired rows required before evaluating a feature (default: 15).",
    )
    leak.add_argument("--timestamp-col", default=None, help="Timestamp/date column name.")
    leak.add_argument("--close-col", default=None, help="Close price column name.")
    leak.add_argument("--symbol-col", default=None, help="Symbol/ticker column name.")

    # inspect subcommand
    insp = subparsers.add_parser(
        "inspect",
        help="Print summary statistics for an OHLCV CSV or JSONL dataset.",
    )
    insp.add_argument("path", help="Path to OHLCV CSV or JSONL file.")
    insp.add_argument(
        "--input-format",
        choices=("csv", "jsonl"),
        default=None,
        help="Force input format instead of auto-detecting.",
    )
    insp.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format (default: text).",
    )
    _add_column_override_args(insp)

    return parser


def _column_mapping_from_args(args: argparse.Namespace) -> ColumnMapping:
    return ColumnMapping(
        timestamp=args.timestamp_col,
        open=args.open_col,
        high=args.high_col,
        low=args.low_col,
        close=args.close_col,
        volume=args.volume_col,
        symbol=args.symbol_col,
    )


def main(argv: Sequence[str] | None = None) -> int:
    """Entry point for the ohlcv-check CLI.

    Exit codes:
      0 - Clean pass (no errors; warnings allowed unless --strict)
      1 - Integrity or leakage failures found
      2 - File/schema/CLI usage error
    """
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "validate":
            custom_holidays: frozenset[str] = frozenset()
            if args.holidays:
                custom_holidays = load_holiday_file(args.holidays)
            config = ValidationConfig(
                overnight_jump_threshold=args.jump_threshold,
                split_ratio_tolerance=args.split_tolerance,
                min_flat_run=args.min_flat_run,
                flag_zero_volume=not args.no_zero_volume,
                allow_zero_price=args.allow_zero_price,
                calendar=args.calendar,
                expected_interval_minutes=args.interval_minutes,
                custom_holidays=custom_holidays,
                only_codes=frozenset(_parse_csv_list(args.only)),
                ignore_codes=frozenset(_parse_csv_list(args.ignore)),
            )
            report = validate_file(
                args.path,
                config=config,
                input_format=args.input_format,
                columns=_column_mapping_from_args(args),
            )
            output = format_validation_report(
                report,
                output_format=args.format,
                strict=args.strict,
                max_diagnostics=args.max_diagnostics,
            )
            if output:
                print(output)
            return 0 if report.passed(strict=args.strict) else 1

        if args.command == "check-leakage":
            horizons = _parse_horizons(args.horizons)
            config = LeakageConfig(
                horizons=horizons,
                warning_corr_threshold=args.warn_corr,
                error_corr_threshold=args.error_corr,
                min_t_stat=args.min_t_stat,
                min_samples=args.min_samples,
                target_column=args.target,
                feature_columns=_parse_csv_list(args.features),
                exclude_columns=frozenset(_parse_csv_list(args.exclude)),
            )
            report = check_leakage_file(
                args.path,
                config=config,
                input_format=args.input_format,
                timestamp_column=args.timestamp_col,
                close_column=args.close_col,
                symbol_column=args.symbol_col,
            )
            output = format_leakage_report(
                report,
                output_format=args.format,
                strict=args.strict,
            )
            if output:
                print(output)
            return 0 if report.passed(strict=args.strict) else 1

        if args.command == "inspect":
            report = validate_file(
                args.path,
                config=ValidationConfig(calendar="none", flag_zero_volume=False, min_flat_run=0),
                input_format=args.input_format,
                columns=_column_mapping_from_args(args),
            )
            print(format_inspect_report(report, output_format=args.format))
            return 0

    except (DataLoadError, OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    return 2
