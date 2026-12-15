"""OHLCV integrity validation engine."""

from __future__ import annotations

import math
from collections import defaultdict
from pathlib import Path

from ohlcv_check.calendar import (
    find_missing_daily_sessions,
    find_missing_intraday_bars,
    infer_cadence_minutes,
)
from ohlcv_check.loader import load_ohlcv
from ohlcv_check.models import (
    ColumnMapping,
    Diagnostic,
    OHLCVBar,
    Severity,
    SymbolSummary,
    ValidationConfig,
    ValidationReport,
)

# Common equity forward and reverse split ratios: (label, prev_close / curr_open)
_COMMON_SPLIT_RATIOS: tuple[tuple[str, float], ...] = (
    ("2:1", 2.0),
    ("3:1", 3.0),
    ("4:1", 4.0),
    ("5:1", 5.0),
    ("7:1", 7.0),
    ("10:1", 10.0),
    ("20:1", 20.0),
    ("3:2", 1.5),
    ("4:3", 4.0 / 3.0),
    ("1:2", 0.5),
    ("1:3", 1.0 / 3.0),
    ("1:4", 0.25),
    ("1:5", 0.2),
    ("1:10", 0.1),
    ("1:20", 0.05),
)


def match_split_ratio(
    prev_close: float,
    curr_open: float,
    tolerance: float = 0.05,
) -> tuple[str, float] | None:
    """Match an overnight price ratio against common forward/reverse split ratios.

    Returns (label, relative_error) for the closest split ratio within tolerance, or None.
    """
    if prev_close <= 0.0 or curr_open <= 0.0:
        return None
    observed_ratio = prev_close / curr_open
    best_match: tuple[str, float] | None = None
    for label, expected_ratio in _COMMON_SPLIT_RATIOS:
        rel_err = abs(observed_ratio - expected_ratio) / expected_ratio
        if rel_err <= tolerance and (best_match is None or rel_err < best_match[1]):
            best_match = (label, rel_err)
    return best_match


def _check_bar_invariants(bar: OHLCVBar, config: ValidationConfig) -> tuple[list[Diagnostic], bool]:
    """Validate single-bar numerical and OHLC invariant rules.

    Returns (diagnostics, is_numerically_valid).
    """
    diags: list[Diagnostic] = []
    values = {
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "volume": bar.volume,
    }

    non_finite = [name for name, val in values.items() if not math.isfinite(val)]
    if non_finite:
        diags.append(
            Diagnostic(
                code="NON_FINITE_VALUE",
                severity=Severity.ERROR,
                row=bar.row,
                timestamp=bar.raw_timestamp,
                symbol=bar.symbol,
                message=f"Non-finite values in fields: {', '.join(non_finite)}.",
                details={"fields": non_finite},
            )
        )
        return diags, False

    neg_prices = [k for k in ("open", "high", "low", "close") if values[k] < 0.0]
    if neg_prices:
        diags.append(
            Diagnostic(
                code="NEGATIVE_PRICE",
                severity=Severity.ERROR,
                row=bar.row,
                timestamp=bar.raw_timestamp,
                symbol=bar.symbol,
                message=f"Negative price in fields: {', '.join(neg_prices)}.",
                details={k: values[k] for k in neg_prices},
            )
        )

    if not config.allow_zero_price:
        zero_prices = [k for k in ("open", "high", "low", "close") if values[k] == 0.0]
        if zero_prices:
            diags.append(
                Diagnostic(
                    code="NON_POSITIVE_PRICE",
                    severity=Severity.ERROR,
                    row=bar.row,
                    timestamp=bar.raw_timestamp,
                    symbol=bar.symbol,
                    message=f"Zero price in fields: {', '.join(zero_prices)}.",
                    details={k: values[k] for k in zero_prices},
                )
            )

    if bar.volume < 0.0:
        diags.append(
            Diagnostic(
                code="NEGATIVE_VOLUME",
                severity=Severity.ERROR,
                row=bar.row,
                timestamp=bar.raw_timestamp,
                symbol=bar.symbol,
                message=f"Negative volume ({bar.volume}).",
                details={"volume": bar.volume},
            )
        )

    violations: list[str] = []
    if bar.low > bar.high:
        violations.append(f"low ({bar.low}) > high ({bar.high})")
    if bar.open < bar.low:
        violations.append(f"open ({bar.open}) < low ({bar.low})")
    if bar.open > bar.high:
        violations.append(f"open ({bar.open}) > high ({bar.high})")
    if bar.close < bar.low:
        violations.append(f"close ({bar.close}) < low ({bar.low})")
    if bar.close > bar.high:
        violations.append(f"close ({bar.close}) > high ({bar.high})")

    if violations:
        diags.append(
            Diagnostic(
                code="OHLC_INVERSION",
                severity=Severity.ERROR,
                row=bar.row,
                timestamp=bar.raw_timestamp,
                symbol=bar.symbol,
                message=f"OHLC bar invariant violated: {'; '.join(violations)}.",
                details={
                    "open": bar.open,
                    "high": bar.high,
                    "low": bar.low,
                    "close": bar.close,
                    "violations": violations,
                },
            )
        )

    if config.flag_zero_volume and bar.volume == 0.0:
        diags.append(
            Diagnostic(
                code="ZERO_VOLUME_BAR",
                severity=Severity.WARNING,
                row=bar.row,
                timestamp=bar.raw_timestamp,
                symbol=bar.symbol,
                message="Zero-volume bar detected.",
                details={"volume": 0.0, "flat": bar.open == bar.high == bar.low == bar.close},
            )
        )

    return diags, True


def _check_flat_runs(
    ordered_bars: list[OHLCVBar],
    config: ValidationConfig,
) -> list[Diagnostic]:
    """Detect consecutive runs of flat/stale bars where O == H == L == C."""
    if config.min_flat_run <= 0 or not ordered_bars:
        return []

    diags: list[Diagnostic] = []
    run: list[OHLCVBar] = []

    def _flush(current_run: list[OHLCVBar]) -> None:
        if len(current_run) < config.min_flat_run:
            return
        first = current_run[0]
        last = current_run[-1]
        distinct_prices = {b.close for b in current_run}
        all_zero_vol = all(b.volume == 0.0 for b in current_run)
        frozen_price = len(distinct_prices) == 1
        severity = Severity.ERROR if (frozen_price or all_zero_vol) else Severity.WARNING
        reason_parts: list[str] = [f"{len(current_run)} consecutive flat (O=H=L=C) bars"]
        if frozen_price:
            reason_parts.append(f"frozen at price {first.close:g}")
        if all_zero_vol:
            reason_parts.append("all zero volume")
        diags.append(
            Diagnostic(
                code="STALE_FLAT_RUN",
                severity=severity,
                row=first.row,
                timestamp=first.raw_timestamp,
                symbol=first.symbol,
                message=(
                    f"Stale flat run: {', '.join(reason_parts)} "
                    f"({first.raw_timestamp} to {last.raw_timestamp})."
                ),
                details={
                    "run_length": len(current_run),
                    "start_row": first.row,
                    "end_row": last.row,
                    "start_timestamp": first.raw_timestamp,
                    "end_timestamp": last.raw_timestamp,
                    "frozen_price": frozen_price,
                    "all_zero_volume": all_zero_vol,
                    "price": first.close if frozen_price else None,
                },
            )
        )

    for bar in ordered_bars:
        is_flat = (
            math.isfinite(bar.open)
            and math.isfinite(bar.high)
            and math.isfinite(bar.low)
            and math.isfinite(bar.close)
            and bar.open == bar.high == bar.low == bar.close
        )
        if is_flat:
            run.append(bar)
        else:
            _flush(run)
            run = []
    _flush(run)
    return diags


def _validate_symbol_bars(
    symbol: str,
    bars: list[OHLCVBar],
    config: ValidationConfig,
) -> tuple[list[Diagnostic], SymbolSummary | None]:
    """Run all integrity checks for a single symbol's bars."""
    diags: list[Diagnostic] = []
    if not bars:
        return diags, None

    # 1. Per-bar invariant checks and raw-order timestamp checks
    seen_timestamps: dict[object, int] = {}
    prev_raw: OHLCVBar | None = None
    valid_bars: list[OHLCVBar] = []

    for bar in bars:
        bar_diags, is_finite = _check_bar_invariants(bar, config)
        diags.extend(bar_diags)

        if bar.timestamp in seen_timestamps:
            diags.append(
                Diagnostic(
                    code="DUPLICATE_TIMESTAMP",
                    severity=Severity.ERROR,
                    row=bar.row,
                    timestamp=bar.raw_timestamp,
                    symbol=symbol,
                    message=(
                        f"Duplicate timestamp '{bar.raw_timestamp}' "
                        f"(first seen at row {seen_timestamps[bar.timestamp]})."
                    ),
                    details={
                        "first_row": seen_timestamps[bar.timestamp],
                        "duplicate_row": bar.row,
                    },
                )
            )
        else:
            seen_timestamps[bar.timestamp] = bar.row

        if prev_raw is not None and bar.timestamp < prev_raw.timestamp:
            diags.append(
                Diagnostic(
                    code="OUT_OF_ORDER_TIMESTAMP",
                    severity=Severity.ERROR,
                    row=bar.row,
                    timestamp=bar.raw_timestamp,
                    symbol=symbol,
                    message=(
                        f"Timestamp '{bar.raw_timestamp}' precedes previous row "
                        f"'{prev_raw.raw_timestamp}' (row {prev_raw.row})."
                    ),
                    details={
                        "prev_row": prev_raw.row,
                        "prev_timestamp": prev_raw.raw_timestamp,
                    },
                )
            )
        prev_raw = bar
        if is_finite:
            valid_bars.append(bar)

    # Sort stably and deduplicate timestamps for sequential return/gap analysis
    sorted_bars = sorted(valid_bars, key=lambda b: (b.timestamp, b.row))
    deduped_bars: list[OHLCVBar] = []
    for bar in sorted_bars:
        if not deduped_bars or bar.timestamp != deduped_bars[-1].timestamp:
            deduped_bars.append(bar)

    # 2. Overnight jumps & unadjusted stock splits
    abs_returns: list[float] = []
    max_abs_jump: float | None = None

    for prev_bar, curr_bar in zip(deduped_bars, deduped_bars[1:], strict=False):
        if prev_bar.close > 0.0 and curr_bar.close > 0.0:
            abs_returns.append(abs((curr_bar.close - prev_bar.close) / prev_bar.close))

        if prev_bar.close <= 0.0 or curr_bar.open <= 0.0:
            continue

        overnight_ret = (curr_bar.open - prev_bar.close) / prev_bar.close
        abs_jump = abs(overnight_ret)
        if max_abs_jump is None or abs_jump > max_abs_jump:
            max_abs_jump = abs_jump

        if abs_jump > config.overnight_jump_threshold:
            split_hit = match_split_ratio(
                prev_bar.close,
                curr_bar.open,
                tolerance=config.split_ratio_tolerance,
            )
            if split_hit is not None:
                ratio_label, rel_err = split_hit
                diags.append(
                    Diagnostic(
                        code="UNADJUSTED_SPLIT",
                        severity=Severity.ERROR,
                        row=curr_bar.row,
                        timestamp=curr_bar.raw_timestamp,
                        symbol=symbol,
                        message=(
                            f"Suspected unadjusted {ratio_label} stock split: overnight move "
                            f"{overnight_ret:+.2%} (prev close {prev_bar.close:g} -> "
                            f"open {curr_bar.open:g})."
                        ),
                        details={
                            "prev_row": prev_bar.row,
                            "prev_timestamp": prev_bar.raw_timestamp,
                            "prev_close": prev_bar.close,
                            "open": curr_bar.open,
                            "overnight_return": round(overnight_ret, 6),
                            "suspected_split_ratio": ratio_label,
                            "ratio_error": round(rel_err, 6),
                        },
                    )
                )
            else:
                diags.append(
                    Diagnostic(
                        code="OVERNIGHT_JUMP",
                        severity=Severity.ERROR,
                        row=curr_bar.row,
                        timestamp=curr_bar.raw_timestamp,
                        symbol=symbol,
                        message=(
                            f"Sudden overnight jump of {overnight_ret:+.2%} exceeds "
                            f"{config.overnight_jump_threshold:.0%} threshold "
                            f"(prev close {prev_bar.close:g} -> open {curr_bar.open:g}); "
                            "check for unadjusted corporate action or symbol collision."
                        ),
                        details={
                            "prev_row": prev_bar.row,
                            "prev_timestamp": prev_bar.raw_timestamp,
                            "prev_close": prev_bar.close,
                            "open": curr_bar.open,
                            "overnight_return": round(overnight_ret, 6),
                            "threshold": config.overnight_jump_threshold,
                        },
                    )
                )

    # 3. Stale / flat runs (O=H=L=C)
    diags.extend(_check_flat_runs(deduped_bars, config))

    # 4. Missing trading sessions & intraday gaps
    timestamps = [b.timestamp for b in deduped_bars]
    cadence_label, inferred_minutes = infer_cadence_minutes(timestamps)
    effective_minutes = (
        config.expected_interval_minutes
        if config.expected_interval_minutes is not None
        else inferred_minutes
    )

    if config.calendar.strip().lower() != "none" and cadence_label != "weekly":
        missing_days = find_missing_daily_sessions(
            timestamps,
            calendar=config.calendar,
            custom_holidays=config.custom_holidays,
            max_results=config.max_missing_session_diagnostics,
        )
        for missing_date, prev_d, next_d in missing_days:
            diags.append(
                Diagnostic(
                    code="MISSING_SESSION",
                    severity=Severity.WARNING,
                    row=None,
                    timestamp=missing_date.isoformat(),
                    symbol=symbol,
                    message=(
                        f"Missing expected trading session {missing_date.isoformat()} "
                        f"(between {prev_d.isoformat()} and {next_d.isoformat()})."
                    ),
                    details={
                        "missing_date": missing_date.isoformat(),
                        "prev_date": prev_d.isoformat(),
                        "next_date": next_d.isoformat(),
                        "calendar": config.calendar,
                    },
                )
            )

    if effective_minutes is not None:
        intraday_gaps = find_missing_intraday_bars(
            timestamps,
            interval_minutes=effective_minutes,
            max_results=config.max_missing_session_diagnostics,
        )
        for prev_ts, next_ts, missing_count in intraday_gaps:
            diags.append(
                Diagnostic(
                    code="MISSING_INTRADAY_BARS",
                    severity=Severity.WARNING,
                    row=None,
                    timestamp=next_ts.isoformat(),
                    symbol=symbol,
                    message=(
                        f"Missing approximately {missing_count} intraday bar(s) "
                        f"at {effective_minutes}m cadence between {prev_ts.isoformat()} "
                        f"and {next_ts.isoformat()}."
                    ),
                    details={
                        "prev_timestamp": prev_ts.isoformat(),
                        "next_timestamp": next_ts.isoformat(),
                        "interval_minutes": effective_minutes,
                        "missing_bars": missing_count,
                    },
                )
            )

    # 5. Summary stats
    summary: SymbolSummary | None = None
    if deduped_bars:
        prices = [p for b in deduped_bars for p in (b.open, b.high, b.low, b.close)]
        zero_vol = sum(1 for b in deduped_bars if b.volume == 0.0)
        flat_bars = sum(1 for b in deduped_bars if b.open == b.high == b.low == b.close)
        mean_abs_ret = round(sum(abs_returns) / len(abs_returns), 6) if abs_returns else None
        summary = SymbolSummary(
            symbol=symbol,
            bar_count=len(deduped_bars),
            start_timestamp=deduped_bars[0].raw_timestamp,
            end_timestamp=deduped_bars[-1].raw_timestamp,
            inferred_cadence=cadence_label,
            min_price=min(prices),
            max_price=max(prices),
            zero_volume_bars=zero_vol,
            flat_bars=flat_bars,
            mean_abs_return=mean_abs_ret,
            max_abs_overnight_jump=round(max_abs_jump, 6) if max_abs_jump is not None else None,
        )

    return diags, summary


def _filter_diagnostics(
    diagnostics: list[Diagnostic],
    config: ValidationConfig,
) -> list[Diagnostic]:
    """Apply optional --only and --ignore rule code filters."""
    only = {c.strip().upper() for c in config.only_codes if c.strip()}
    ignore = {c.strip().upper() for c in config.ignore_codes if c.strip()}
    filtered: list[Diagnostic] = []
    for diag in diagnostics:
        code = diag.code.upper()
        if only and code not in only:
            continue
        if code in ignore:
            continue
        filtered.append(diag)
    return filtered


def validate_bars(
    bars: list[OHLCVBar],
    source: str = "<memory>",
    total_rows: int | None = None,
    initial_diagnostics: list[Diagnostic] | None = None,
    config: ValidationConfig | None = None,
) -> ValidationReport:
    """Validate an in-memory sequence of OHLCVBar objects."""
    cfg = config or ValidationConfig()
    diagnostics: list[Diagnostic] = list(initial_diagnostics or [])

    by_symbol: dict[str, list[OHLCVBar]] = defaultdict(list)
    symbol_order: list[str] = []
    for bar in bars:
        if bar.symbol not in by_symbol:
            symbol_order.append(bar.symbol)
        by_symbol[bar.symbol].append(bar)

    summaries: list[SymbolSummary] = []
    for symbol in symbol_order:
        sym_diags, sym_summary = _validate_symbol_bars(symbol, by_symbol[symbol], cfg)
        diagnostics.extend(sym_diags)
        if sym_summary is not None:
            summaries.append(sym_summary)

    if not bars and not diagnostics:
        diagnostics.append(
            Diagnostic(
                code="EMPTY_DATASET",
                severity=Severity.ERROR,
                message="Dataset contains zero OHLCV bars.",
            )
        )

    filtered = _filter_diagnostics(diagnostics, cfg)
    return ValidationReport(
        source=source,
        total_rows=total_rows if total_rows is not None else len(bars),
        parsed_bars=len(bars),
        symbols=symbol_order,
        diagnostics=filtered,
        summaries=summaries,
    )


def validate_file(
    path: str | Path,
    config: ValidationConfig | None = None,
    input_format: str | None = None,
    columns: ColumnMapping | None = None,
) -> ValidationReport:
    """Load and validate an OHLCV CSV or JSONL file."""
    loaded = load_ohlcv(path, input_format=input_format, columns=columns)
    return validate_bars(
        bars=loaded.bars,
        source=loaded.source,
        total_rows=loaded.total_rows,
        initial_diagnostics=loaded.parse_diagnostics,
        config=config,
    )
