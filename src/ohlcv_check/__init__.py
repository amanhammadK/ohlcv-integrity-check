"""Quant market-data validator for OHLCV histories and feature tables."""

__version__ = "0.1.0"

from ohlcv_check.calendar import (
    build_holiday_set,
    find_missing_daily_sessions,
    find_missing_intraday_bars,
    us_equity_holidays,
)
from ohlcv_check.leakage import check_leakage_file, pearson_correlation, spearman_correlation
from ohlcv_check.loader import DataLoadError, load_ohlcv, load_table
from ohlcv_check.models import (
    ColumnMapping,
    Diagnostic,
    FeatureLeakageMetric,
    LeakageConfig,
    LeakageReport,
    OHLCVBar,
    Severity,
    SymbolSummary,
    ValidationConfig,
    ValidationReport,
)
from ohlcv_check.validator import match_split_ratio, validate_bars, validate_file

__all__ = [
    "ColumnMapping",
    "DataLoadError",
    "Diagnostic",
    "FeatureLeakageMetric",
    "LeakageConfig",
    "LeakageReport",
    "OHLCVBar",
    "Severity",
    "SymbolSummary",
    "ValidationConfig",
    "ValidationReport",
    "__version__",
    "build_holiday_set",
    "check_leakage_file",
    "find_missing_daily_sessions",
    "find_missing_intraday_bars",
    "load_ohlcv",
    "load_table",
    "match_split_ratio",
    "pearson_correlation",
    "spearman_correlation",
    "us_equity_holidays",
    "validate_bars",
    "validate_file",
]
