"""Feature-table lookahead leakage detection."""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

from ohlcv_check.loader import (
    _CLOSE_ALIASES,
    _HIGH_ALIASES,
    _LOW_ALIASES,
    _OPEN_ALIASES,
    _SYMBOL_ALIASES,
    _TIMESTAMP_ALIASES,
    _VOLUME_ALIASES,
    DataLoadError,
    load_table,
    parse_float,
    parse_timestamp,
    resolve_column,
)
from ohlcv_check.models import (
    Diagnostic,
    FeatureLeakageMetric,
    LeakageConfig,
    LeakageReport,
    Severity,
)


def _try_parse_finite_float(value: Any) -> float | None:
    """Parse a finite float or return None if missing/non-numeric/non-finite."""
    try:
        val = parse_float(value, "value")
    except ValueError:
        return None
    if not math.isfinite(val):
        return None
    return val


def pearson_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Compute sample Pearson correlation coefficient between equal-length lists."""
    n = len(xs)
    if n < 3 or n != len(ys):
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    num = 0.0
    den_x = 0.0
    den_y = 0.0
    for x, y in zip(xs, ys, strict=False):
        dx = x - mean_x
        dy = y - mean_y
        num += dx * dy
        den_x += dx * dx
        den_y += dy * dy
    if den_x <= 0.0 or den_y <= 0.0:
        return None
    r = num / math.sqrt(den_x * den_y)
    return max(-1.0, min(1.0, r))


def _average_ranks(values: list[float]) -> list[float]:
    """Compute 1-based average ranks with proper tie handling."""
    indexed = sorted(enumerate(values), key=lambda pair: pair[1])
    ranks = [0.0] * len(values)
    i = 0
    n = len(indexed)
    while i < n:
        j = i + 1
        while j < n and indexed[j][1] == indexed[i][1]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        for k in range(i, j):
            ranks[indexed[k][0]] = avg_rank
        i = j
    return ranks


def spearman_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Compute Spearman rank correlation coefficient between equal-length lists."""
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    return pearson_correlation(_average_ranks(xs), _average_ranks(ys))


def correlation_t_stat(r: float | None, n: int) -> float | None:
    """Compute two-sided t-statistic for a correlation r on n observations."""
    if r is None or n <= 2:
        return None
    denom = 1.0 - r * r
    if denom <= 1e-15:
        return math.copysign(999.0, r)
    return r * math.sqrt((n - 2) / denom)


def _directional_hit_rate(xs: list[float], ys: list[float]) -> tuple[float | None, int]:
    """Compute symmetric directional accuracy max(hit, 1 - hit) on non-zero pairs."""
    matched = 0
    total = 0
    for x, y in zip(xs, ys, strict=False):
        if x == 0.0 or y == 0.0:
            continue
        total += 1
        if (x > 0.0 and y > 0.0) or (x < 0.0 and y < 0.0):
            matched += 1
    if total == 0:
        return None, 0
    raw_rate = matched / total
    return max(raw_rate, 1.0 - raw_rate), total


def _detect_exact_future_match(
    xs: list[float],
    refs: dict[str, list[float | None]],
    rel_tol: float,
    min_samples: int,
    min_ratio: float,
) -> tuple[str, float] | None:
    """Check if feature[t] matches a future target or OHLC series nearly exactly."""
    best: tuple[str, float] | None = None
    for ref_name, ref_vals in refs.items():
        compared = 0
        matched = 0
        for x, ref in zip(xs, ref_vals, strict=False):
            if ref is None:
                continue
            compared += 1
            if math.isclose(x, ref, rel_tol=rel_tol, abs_tol=1e-9):
                matched += 1
        if compared >= min_samples:
            ratio = matched / compared
            if ratio >= min_ratio and (best is None or ratio > best[1]):
                best = (ref_name, ratio)
    return best


def _select_feature_columns(
    all_columns: list[str],
    rows: list[tuple[int, dict[str, Any]]],
    reserved: set[str],
    config: LeakageConfig,
) -> list[str]:
    """Determine which columns to inspect as candidate features."""
    if config.feature_columns:
        selected: list[str] = []
        by_lower = {c.lower(): c for c in all_columns}
        for col in config.feature_columns:
            if col in all_columns:
                selected.append(col)
            elif col.lower() in by_lower:
                selected.append(by_lower[col.lower()])
            else:
                raise DataLoadError(
                    f"Requested feature column '{col}' not found. "
                    f"Available columns: {', '.join(all_columns)}"
                )
        return selected

    excluded = {c.lower() for c in reserved} | {c.lower() for c in config.exclude_columns}
    candidates: list[str] = []
    for col in all_columns:
        if col.lower() in excluded:
            continue
        # Require at least one finite numeric value in the column
        numeric_count = sum(
            1 for _, row in rows[:200] if _try_parse_finite_float(row.get(col)) is not None
        )
        if numeric_count > 0:
            candidates.append(col)
    return candidates


def check_leakage_file(
    path: str | Path,
    config: LeakageConfig | None = None,
    input_format: str | None = None,
    timestamp_column: str | None = None,
    close_column: str | None = None,
    symbol_column: str | None = None,
) -> LeakageReport:
    """Audit a feature table (CSV or JSONL) for lookahead leakage against forward returns."""
    cfg = config or LeakageConfig()
    table = load_table(path, input_format=input_format)

    if not table.columns or not table.rows:
        raise DataLoadError(f"Feature table '{path}' is empty.")

    ts_col = resolve_column(
        table.columns,
        timestamp_column,
        _TIMESTAMP_ALIASES,
        required=False,
        logical_name="timestamp",
    )
    sym_col = resolve_column(
        table.columns, symbol_column, _SYMBOL_ALIASES, required=False, logical_name="symbol"
    )
    close_col = resolve_column(
        table.columns,
        close_column,
        _CLOSE_ALIASES,
        required=(cfg.target_column is None),
        logical_name="close",
    )
    open_col = resolve_column(
        table.columns, None, _OPEN_ALIASES, required=False, logical_name="open"
    )
    high_col = resolve_column(
        table.columns, None, _HIGH_ALIASES, required=False, logical_name="high"
    )
    low_col = resolve_column(table.columns, None, _LOW_ALIASES, required=False, logical_name="low")
    vol_col = resolve_column(
        table.columns, None, _VOLUME_ALIASES, required=False, logical_name="volume"
    )

    target_col: str | None = None
    if cfg.target_column is not None:
        target_col = resolve_column(
            table.columns, cfg.target_column, (), required=True, logical_name="target"
        )

    reserved = {
        c
        for c in (ts_col, sym_col, open_col, high_col, low_col, close_col, vol_col, target_col)
        if c is not None
    }
    feature_cols = _select_feature_columns(table.columns, table.rows, reserved, cfg)
    if not feature_cols:
        raise DataLoadError(
            "No candidate numeric feature columns found to audit. "
            "Pass explicit columns with --features."
        )

    horizons = sorted({h for h in cfg.horizons if h >= 1})
    if not horizons:
        raise DataLoadError("At least one positive horizon (>= 1) is required.")

    # Group rows by symbol and sort chronologically when timestamp is available
    grouped: dict[str, list[tuple[int, datetime | None, dict[str, Any]]]] = defaultdict(list)
    symbol_order: list[str] = []
    for row_num, raw_row in table.rows:
        sym = "DEFAULT"
        if sym_col is not None and raw_row.get(sym_col) not in (None, ""):
            sym = str(raw_row[sym_col]).strip()
        if sym not in grouped:
            symbol_order.append(sym)
        parsed_ts: datetime | None = None
        if ts_col is not None:
            try:
                parsed_ts = parse_timestamp(raw_row.get(ts_col))
            except ValueError:
                parsed_ts = None
        grouped[sym].append((row_num, parsed_ts, raw_row))

    for sym in symbol_order:
        if ts_col is not None and all(item[1] is not None for item in grouped[sym]):
            grouped[sym].sort(key=lambda item: (item[1], item[0]))  # type: ignore[arg-type]

    metrics: list[FeatureLeakageMetric] = []
    diagnostics: list[Diagnostic] = list(table.parse_diagnostics)

    for feature in feature_cols:
        for horizon in horizons:
            xs: list[float] = []
            ys: list[float] = []
            lag_xs: list[float] = []
            lag_ys: list[float] = []
            ref_series: dict[str, list[float | None]] = defaultdict(list)

            for sym in symbol_order:
                sym_rows = grouped[sym]
                n_rows = len(sym_rows)
                closes = [
                    _try_parse_finite_float(r.get(close_col)) if close_col else None
                    for _, _, r in sym_rows
                ]
                opens = [
                    _try_parse_finite_float(r.get(open_col)) if open_col else None
                    for _, _, r in sym_rows
                ]
                highs = [
                    _try_parse_finite_float(r.get(high_col)) if high_col else None
                    for _, _, r in sym_rows
                ]
                lows = [
                    _try_parse_finite_float(r.get(low_col)) if low_col else None
                    for _, _, r in sym_rows
                ]

                for idx, (_, _, raw_row) in enumerate(sym_rows):
                    x_val = _try_parse_finite_float(raw_row.get(feature))
                    if x_val is None:
                        continue

                    # Causal lag return ret_0[t] = (close[t] - close[t-1]) / close[t-1]
                    if idx >= 1 and close_col is not None:
                        c_prev = closes[idx - 1]
                        c_curr = closes[idx]
                        if c_prev is not None and c_curr is not None and c_prev > 0.0:
                            lag_xs.append(x_val)
                            lag_ys.append((c_curr - c_prev) / c_prev)

                    # Forward target at horizon h
                    y_val: float | None = None
                    if target_col is not None:
                        target_idx = idx + (horizon - 1)
                        if target_idx < n_rows:
                            y_val = _try_parse_finite_float(sym_rows[target_idx][2].get(target_col))
                    elif close_col is not None:
                        fut_idx = idx + horizon
                        if fut_idx < n_rows:
                            c_curr = closes[idx]
                            c_fut = closes[fut_idx]
                            if c_curr is not None and c_fut is not None and c_curr > 0.0:
                                y_val = (c_fut - c_curr) / c_curr

                    if y_val is None:
                        continue

                    xs.append(x_val)
                    ys.append(y_val)

                    ref_series[f"forward_target_h{horizon}"].append(y_val)
                    fut_idx = idx + horizon
                    if fut_idx < n_rows:
                        if close_col is not None:
                            ref_series[f"future_close_t+{horizon}"].append(closes[fut_idx])
                        if open_col is not None:
                            ref_series[f"future_open_t+{horizon}"].append(opens[fut_idx])
                        if high_col is not None:
                            ref_series[f"future_high_t+{horizon}"].append(highs[fut_idx])
                        if low_col is not None:
                            ref_series[f"future_low_t+{horizon}"].append(lows[fut_idx])
                    else:
                        for key in list(ref_series.keys()):
                            if key != f"forward_target_h{horizon}":
                                ref_series[key].append(None)

            n_samples = len(xs)
            r_val = pearson_correlation(xs, ys)
            rho_val = spearman_correlation(xs, ys)
            t_stat = correlation_t_stat(r_val, n_samples)
            lag_r = pearson_correlation(lag_xs, lag_ys)
            hit_rate, hit_n = _directional_hit_rate(xs, ys)

            exact_hit = _detect_exact_future_match(
                xs=xs,
                refs=ref_series,
                rel_tol=cfg.exact_match_rel_tol,
                min_samples=cfg.min_samples,
                min_ratio=cfg.exact_match_ratio,
            )

            metric = FeatureLeakageMetric(
                feature=feature,
                horizon=horizon,
                n_samples=n_samples,
                pearson_r=round(r_val, 6) if r_val is not None else None,
                spearman_r=round(rho_val, 6) if rho_val is not None else None,
                t_stat=round(t_stat, 4) if t_stat is not None else None,
                lag_pearson_r=round(lag_r, 6) if lag_r is not None else None,
                directional_hit_rate=round(hit_rate, 6) if hit_rate is not None else None,
                exact_future_match=exact_hit[0] if exact_hit is not None else None,
            )
            metrics.append(metric)

            if n_samples < cfg.min_samples:
                continue

            if exact_hit is not None:
                matched_name, match_ratio = exact_hit
                diagnostics.append(
                    Diagnostic(
                        code="EXACT_FUTURE_LEAK",
                        severity=Severity.ERROR,
                        message=(
                            f"Feature '{feature}' matches {matched_name} on "
                            f"{match_ratio:.1%} of {n_samples} rows (horizon={horizon})."
                        ),
                        details={
                            "feature": feature,
                            "horizon": horizon,
                            "matched_series": matched_name,
                            "match_ratio": round(match_ratio, 6),
                            "n_samples": n_samples,
                        },
                    )
                )
                continue

            # Check correlation magnitude and statistical significance
            abs_r = abs(r_val) if r_val is not None else 0.0
            abs_rho = abs(rho_val) if rho_val is not None else 0.0
            max_corr = max(abs_r, abs_rho)
            rho_t = correlation_t_stat(rho_val, n_samples)
            max_t = max(
                abs(t_stat) if t_stat is not None else 0.0,
                abs(rho_t) if rho_t is not None else 0.0,
            )

            if max_t >= cfg.min_t_stat and max_corr >= cfg.warning_corr_threshold:
                severity = (
                    Severity.ERROR if max_corr >= cfg.error_corr_threshold else Severity.WARNING
                )
                diagnostics.append(
                    Diagnostic(
                        code="LOOKAHEAD_CORRELATION",
                        severity=severity,
                        message=(
                            f"Feature '{feature}' shows high forward correlation at horizon "
                            f"{horizon}: pearson_r={metric.pearson_r}, "
                            f"spearman_r={metric.spearman_r}, t={metric.t_stat} "
                            f"(n={n_samples})."
                        ),
                        details=metric.to_dict(),
                    )
                )

            # Check directional hit-rate leakage (catches sign-only / nonlinear future leaks)
            if hit_rate is not None and hit_n >= cfg.min_samples:
                z_score = (hit_rate - 0.5) / math.sqrt(0.25 / hit_n)
                if z_score >= cfg.min_t_stat and hit_rate >= cfg.hit_rate_warning_threshold:
                    hit_sev = (
                        Severity.ERROR
                        if hit_rate >= cfg.hit_rate_error_threshold
                        else Severity.WARNING
                    )
                    diagnostics.append(
                        Diagnostic(
                            code="SUSPICIOUS_HIT_RATE",
                            severity=hit_sev,
                            message=(
                                f"Feature '{feature}' predicts forward return sign on "
                                f"{hit_rate:.1%} of {hit_n} non-zero rows "
                                f"(horizon={horizon}, z={z_score:.2f})."
                            ),
                            details={
                                "feature": feature,
                                "horizon": horizon,
                                "directional_hit_rate": round(hit_rate, 6),
                                "n_nonzero": hit_n,
                                "z_score": round(z_score, 4),
                            },
                        )
                    )

    return LeakageReport(
        source=table.source,
        total_rows=table.total_rows,
        symbols=symbol_order,
        features_checked=feature_cols,
        horizons=horizons,
        metrics=metrics,
        diagnostics=diagnostics,
    )
