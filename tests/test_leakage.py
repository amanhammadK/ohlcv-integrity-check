"""Tests for feature-table lookahead leakage detection."""

from __future__ import annotations

import json
import math
import random
from datetime import date, timedelta
from pathlib import Path

from ohlcv_check.leakage import check_leakage_file, pearson_correlation, spearman_correlation
from ohlcv_check.models import LeakageConfig, Severity


def _generate_random_walk_prices(n: int, seed: int = 42, start: float = 100.0) -> list[float]:
    rng = random.Random(seed)
    prices = [start]
    for _ in range(n - 1):
        ret = rng.gauss(0.0005, 0.015)
        prices.append(round(prices[-1] * (1.0 + ret), 4))
    return prices


def test_pearson_and_spearman_math() -> None:
    xs = [1.0, 2.0, 2.0, 4.0, 5.0]
    ys = [2.0, 4.0, 4.0, 8.0, 10.0]
    r = pearson_correlation(xs, ys)
    rho = spearman_correlation(xs, ys)
    assert r is not None and math.isclose(r, 1.0, abs_tol=1e-9)
    assert rho is not None and math.isclose(rho, 1.0, abs_tol=1e-9)


def test_clean_causal_features_pass_leakage_check(tmp_path: Path) -> None:
    prices = _generate_random_walk_prices(120, seed=7)
    start_day = date(2024, 1, 2)
    rows = ["date,close,lag1_ret,ma5_ratio"]
    for i, close in enumerate(prices):
        d = (start_day + timedelta(days=i)).isoformat()
        lag1 = (close - prices[i - 1]) / prices[i - 1] if i >= 1 else 0.0
        window = prices[max(0, i - 4) : i + 1]
        ma5 = sum(window) / len(window)
        ma_ratio = (close - ma5) / ma5
        rows.append(f"{d},{close},{lag1:.6f},{ma_ratio:.6f}")

    csv_path = tmp_path / "causal_features.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    report = check_leakage_file(csv_path)
    assert report.passed(strict=True)
    assert report.features_checked == ["lag1_ret", "ma5_ratio"]
    assert report.diagnostics == []


def test_exact_future_leak_detected(tmp_path: Path) -> None:
    prices = _generate_random_walk_prices(80, seed=11)
    start_day = date(2024, 1, 2)
    rows = ["date,close,leaked_next_close,leaked_fwd_ret"]
    for i, close in enumerate(prices):
        d = (start_day + timedelta(days=i)).isoformat()
        next_close = prices[i + 1] if i + 1 < len(prices) else ""
        fwd_ret = (prices[i + 1] - close) / close if i + 1 < len(prices) else ""
        rows.append(f"{d},{close},{next_close},{fwd_ret}")

    csv_path = tmp_path / "exact_leak.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    report = check_leakage_file(csv_path)
    assert not report.passed()
    exact_diags = [d for d in report.diagnostics if d.code == "EXACT_FUTURE_LEAK"]
    assert len(exact_diags) == 2
    by_feat = {d.details["feature"]: d.details["matched_series"] for d in exact_diags}
    assert by_feat["leaked_next_close"] == "future_close_t+1"
    assert by_feat["leaked_fwd_ret"] == "forward_target_h1"


def test_noisy_lookahead_correlation_and_sign_leak_detected(tmp_path: Path) -> None:
    prices = _generate_random_walk_prices(120, seed=19)
    rng = random.Random(101)
    start_day = date(2024, 1, 2)
    rows = ["date,close,noisy_future_alpha,sign_only_leak,clean_noise"]
    for i, close in enumerate(prices):
        d = (start_day + timedelta(days=i)).isoformat()
        if i + 1 < len(prices):
            fwd = (prices[i + 1] - close) / close
            noisy_alpha = 0.8 * fwd + rng.gauss(0.0, 0.01)
            # Sign matches forward return 95% of the time with random magnitude (nonlinear leak)
            sign = 1.0 if fwd >= 0 else -1.0
            if rng.random() < 0.05:
                sign = -sign
            sign_leak = sign * (10.0 ** rng.uniform(-2.0, 2.0))
        else:
            noisy_alpha = 0.0
            sign_leak = 0.0
        clean = rng.gauss(0.0, 1.0)
        rows.append(f"{d},{close},{noisy_alpha:.6f},{sign_leak:.6f},{clean:.6f}")

    csv_path = tmp_path / "noisy_leak.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    report = check_leakage_file(csv_path)
    assert not report.passed()
    corr_diags = [
        d
        for d in report.diagnostics
        if d.code == "LOOKAHEAD_CORRELATION" and d.details["feature"] == "noisy_future_alpha"
    ]
    assert len(corr_diags) == 1
    assert corr_diags[0].severity is Severity.ERROR

    hit_diags = [
        d
        for d in report.diagnostics
        if d.code == "SUSPICIOUS_HIT_RATE" and d.details["feature"] == "sign_only_leak"
    ]
    assert len(hit_diags) == 1
    assert hit_diags[0].severity is Severity.ERROR

    clean_diags = [d for d in report.diagnostics if d.details.get("feature") == "clean_noise"]
    assert clean_diags == []


def test_multi_symbol_jsonl_leakage_with_multiple_horizons(tmp_path: Path) -> None:
    jsonl_path = tmp_path / "multi_features.jsonl"
    records = []
    start_day = date(2024, 1, 2)
    for sym, seed, start_px in (("AAPL", 3, 180.0), ("NVDA", 5, 500.0)):
        prices = _generate_random_walk_prices(60, seed=seed, start=start_px)
        for i, close in enumerate(prices):
            fwd5 = (prices[i + 5] - close) / close if i + 5 < len(prices) else None
            records.append(
                {
                    "timestamp": (start_day + timedelta(days=i)).isoformat(),
                    "symbol": sym,
                    "close": close,
                    "lag_ret": (close - prices[i - 1]) / prices[i - 1] if i >= 1 else 0.0,
                    "leaked_5d": fwd5,
                }
            )
    jsonl_path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")

    report = check_leakage_file(jsonl_path, config=LeakageConfig(horizons=(1, 5)))
    assert report.symbols == ["AAPL", "NVDA"]
    assert report.horizons == [1, 5]
    exact = [
        d
        for d in report.diagnostics
        if d.code == "EXACT_FUTURE_LEAK" and d.details["feature"] == "leaked_5d"
    ]
    assert len(exact) == 1
    assert exact[0].details["horizon"] == 5
