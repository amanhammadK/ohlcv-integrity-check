"""Core data models for OHLCV integrity validation and lookahead leakage checks."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Any


class Severity(str, Enum):
    """Diagnostic severity level."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class Diagnostic:
    """A single structured integrity or leakage finding."""

    code: str
    severity: Severity
    message: str
    row: int | None = None
    timestamp: str = ""
    symbol: str = ""
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Serialize diagnostic to a JSON-compatible dictionary."""
        return {
            "code": self.code,
            "severity": self.severity.value,
            "symbol": self.symbol,
            "row": self.row,
            "timestamp": self.timestamp,
            "message": self.message,
            "details": self.details,
        }


@dataclass(frozen=True, slots=True)
class OHLCVBar:
    """A parsed OHLCV market data bar."""

    row: int
    timestamp: datetime
    raw_timestamp: str
    open: float
    high: float
    low: float
    close: float
    volume: float
    symbol: str = "DEFAULT"


@dataclass(slots=True)
class ColumnMapping:
    """Optional explicit column names when loading CSV or JSONL files."""

    timestamp: str | None = None
    open: str | None = None
    high: str | None = None
    low: str | None = None
    close: str | None = None
    volume: str | None = None
    symbol: str | None = None


@dataclass(slots=True)
class ValidationConfig:
    """Configurable thresholds and options for OHLCV validation."""

    overnight_jump_threshold: float = 0.30
    split_ratio_tolerance: float = 0.05
    min_flat_run: int = 3
    flag_zero_volume: bool = True
    allow_zero_price: bool = False
    calendar: str = "us"
    expected_interval_minutes: int | None = None
    custom_holidays: frozenset[str] = frozenset()
    max_missing_session_diagnostics: int = 200
    only_codes: frozenset[str] = frozenset()
    ignore_codes: frozenset[str] = frozenset()


@dataclass(slots=True)
class SymbolSummary:
    """Summary metrics for a single symbol series."""

    symbol: str
    bar_count: int
    start_timestamp: str
    end_timestamp: str
    inferred_cadence: str
    min_price: float
    max_price: float
    zero_volume_bars: int
    flat_bars: int
    mean_abs_return: float | None = None
    max_abs_overnight_jump: float | None = None

    def to_dict(self) -> dict[str, Any]:
        """Serialize summary to a JSON-compatible dictionary."""
        return {
            "symbol": self.symbol,
            "bar_count": self.bar_count,
            "start_timestamp": self.start_timestamp,
            "end_timestamp": self.end_timestamp,
            "inferred_cadence": self.inferred_cadence,
            "min_price": self.min_price,
            "max_price": self.max_price,
            "zero_volume_bars": self.zero_volume_bars,
            "flat_bars": self.flat_bars,
            "mean_abs_return": self.mean_abs_return,
            "max_abs_overnight_jump": self.max_abs_overnight_jump,
        }


@dataclass(slots=True)
class ValidationReport:
    """Complete result of validating an OHLCV dataset."""

    source: str
    total_rows: int
    parsed_bars: int
    symbols: list[str]
    diagnostics: list[Diagnostic] = field(default_factory=list)
    summaries: list[SymbolSummary] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity is Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity is Severity.WARNING)

    @property
    def info_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity is Severity.INFO)

    def passed(self, strict: bool = False) -> bool:
        """Return True if validation passed under normal or strict mode."""
        if self.error_count > 0:
            return False
        return not (strict and self.warning_count > 0)

    def counts_by_code(self) -> dict[str, int]:
        counts: dict[str, int] = {}
        for diag in self.diagnostics:
            counts[diag.code] = counts.get(diag.code, 0) + 1
        return dict(sorted(counts.items()))

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "command": "validate",
            "source": self.source,
            "passed": self.passed(strict=False),
            "total_rows": self.total_rows,
            "parsed_bars": self.parsed_bars,
            "symbols": self.symbols,
            "summary": {
                "errors": self.error_count,
                "warnings": self.warning_count,
                "infos": self.info_count,
                "by_code": self.counts_by_code(),
            },
            "symbol_summaries": [s.to_dict() for s in self.summaries],
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }


@dataclass(slots=True)
class LeakageConfig:
    """Configuration for feature-table lookahead leakage detection."""

    horizons: tuple[int, ...] = (1,)
    warning_corr_threshold: float = 0.25
    error_corr_threshold: float = 0.50
    min_t_stat: float = 3.0
    min_samples: int = 15
    hit_rate_warning_threshold: float = 0.68
    hit_rate_error_threshold: float = 0.80
    exact_match_rel_tol: float = 1e-6
    exact_match_ratio: float = 0.90
    target_column: str | None = None
    feature_columns: tuple[str, ...] = ()
    exclude_columns: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class FeatureLeakageMetric:
    """Computed lookahead statistics for one feature and forward horizon."""

    feature: str
    horizon: int
    n_samples: int
    pearson_r: float | None
    spearman_r: float | None
    t_stat: float | None
    lag_pearson_r: float | None
    directional_hit_rate: float | None
    exact_future_match: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "feature": self.feature,
            "horizon": self.horizon,
            "n_samples": self.n_samples,
            "pearson_r": self.pearson_r,
            "spearman_r": self.spearman_r,
            "t_stat": self.t_stat,
            "lag_pearson_r": self.lag_pearson_r,
            "directional_hit_rate": self.directional_hit_rate,
            "exact_future_match": self.exact_future_match,
        }


@dataclass(slots=True)
class LeakageReport:
    """Complete result of checking a feature table for lookahead leakage."""

    source: str
    total_rows: int
    symbols: list[str]
    features_checked: list[str]
    horizons: list[int]
    metrics: list[FeatureLeakageMetric] = field(default_factory=list)
    diagnostics: list[Diagnostic] = field(default_factory=list)

    @property
    def error_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity is Severity.ERROR)

    @property
    def warning_count(self) -> int:
        return sum(1 for d in self.diagnostics if d.severity is Severity.WARNING)

    def passed(self, strict: bool = False) -> bool:
        if self.error_count > 0:
            return False
        return not (strict and self.warning_count > 0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "1.0",
            "command": "check-leakage",
            "source": self.source,
            "passed": self.passed(strict=False),
            "total_rows": self.total_rows,
            "symbols": self.symbols,
            "features_checked": self.features_checked,
            "horizons": self.horizons,
            "summary": {
                "errors": self.error_count,
                "warnings": self.warning_count,
            },
            "metrics": [m.to_dict() for m in self.metrics],
            "diagnostics": [d.to_dict() for d in self.diagnostics],
        }
