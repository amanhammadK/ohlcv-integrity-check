"""CSV and JSONL parsers for OHLCV bars and feature tables."""

from __future__ import annotations

import csv
import json
import math
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ohlcv_check.models import ColumnMapping, Diagnostic, OHLCVBar, Severity

_TIMESTAMP_ALIASES = ("timestamp", "datetime", "date", "time", "ts", "bar_time", "t")
_OPEN_ALIASES = ("open", "o", "open_price", "px_open")
_HIGH_ALIASES = ("high", "h", "high_price", "px_high")
_LOW_ALIASES = ("low", "l", "low_price", "px_low")
_CLOSE_ALIASES = ("close", "c", "close_price", "px_close", "adj_close", "adj close")
_VOLUME_ALIASES = ("volume", "vol", "v", "qty", "shares")
_SYMBOL_ALIASES = ("symbol", "ticker", "asset", "instrument", "code", "sym")

_DATE_FORMATS = (
    "%Y-%m-%d",
    "%Y/%m/%d",
    "%Y-%m-%d %H:%M:%S",
    "%Y-%m-%d %H:%M:%S.%f",
    "%Y-%m-%d %H:%M",
    "%Y/%m/%d %H:%M:%S",
    "%Y%m%d",
)


class DataLoadError(ValueError):
    """Raised when an input dataset cannot be opened or lacks required schema columns."""


@dataclass(slots=True)
class LoadedOHLCV:
    """Result of loading an OHLCV dataset, including any row-level parse diagnostics."""

    source: str
    total_rows: int
    bars: list[OHLCVBar]
    parse_diagnostics: list[Diagnostic]


@dataclass(slots=True)
class LoadedTable:
    """Result of loading a generic tabular dataset (for leakage analysis)."""

    source: str
    total_rows: int
    columns: list[str]
    rows: list[tuple[int, dict[str, Any]]]
    parse_diagnostics: list[Diagnostic]


def detect_format(path: Path, explicit_format: str | None = None) -> str:
    """Detect input format ('csv' or 'jsonl') from override or file extension."""
    if explicit_format:
        fmt = explicit_format.strip().lower()
        if fmt not in {"csv", "jsonl"}:
            raise DataLoadError(f"Unsupported input format '{explicit_format}'. Use csv or jsonl.")
        return fmt

    suffix = path.suffix.lower()
    if suffix in {".jsonl", ".ndjson", ".json"}:
        return "jsonl"
    if suffix in {".csv", ".tsv"}:
        return "csv"

    # Sniff first non-empty character
    try:
        with path.open("r", encoding="utf-8-sig") as handle:
            for line in handle:
                stripped = line.strip()
                if stripped:
                    return "jsonl" if stripped.startswith("{") else "csv"
    except OSError as exc:
        raise DataLoadError(f"Cannot read file '{path}': {exc}") from exc
    return "csv"


def parse_timestamp(value: Any) -> datetime:
    """Parse ISO-8601, common date strings, or Unix epoch timestamps into naive UTC datetime."""
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            return value.astimezone(timezone.utc).replace(tzinfo=None)
        return value

    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if not math.isfinite(value):
            raise ValueError(f"Non-finite numeric timestamp: {value!r}")
        seconds = float(value)
        if abs(seconds) > 1e14:  # nanoseconds
            seconds /= 1e9
        elif abs(seconds) > 1e11:  # milliseconds
            seconds /= 1e3
        return datetime.fromtimestamp(seconds, tz=timezone.utc).replace(tzinfo=None)

    raw = str(value).strip()
    if not raw:
        raise ValueError("Empty timestamp value")

    # Handle pure numeric strings (Unix epoch seconds/ms)
    if raw.isdigit() and len(raw) not in (8,):
        num = float(raw)
        if abs(num) > 1e14:
            num /= 1e9
        elif abs(num) > 1e11:
            num /= 1e3
        return datetime.fromtimestamp(num, tz=timezone.utc).replace(tzinfo=None)

    iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is not None:
            return dt.astimezone(timezone.utc).replace(tzinfo=None)
        return dt
    except ValueError:
        pass

    for fmt in _DATE_FORMATS:
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue

    raise ValueError(f"Unrecognized timestamp format: {raw!r}")


def parse_float(value: Any, field_name: str) -> float:
    """Parse a float value while preserving NaN/Inf detection for downstream diagnostics."""
    if isinstance(value, bool) or value is None:
        raise ValueError(f"Missing numeric value for '{field_name}'")
    if isinstance(value, (int, float)):
        return float(value)
    raw = str(value).strip()
    if not raw:
        raise ValueError(f"Empty numeric value for '{field_name}'")
    cleaned = raw.replace(",", "")
    try:
        return float(cleaned)
    except ValueError as exc:
        raise ValueError(f"Invalid float for '{field_name}': {raw!r}") from exc


def resolve_column(
    available_columns: list[str],
    override: str | None,
    aliases: tuple[str, ...],
    required: bool = True,
    logical_name: str = "",
) -> str | None:
    """Resolve a column name case-insensitively with optional explicit override."""
    by_lower = {col.strip().lower(): col for col in available_columns}

    if override is not None:
        if override in available_columns:
            return override
        lowered = override.strip().lower()
        if lowered in by_lower:
            return by_lower[lowered]
        raise DataLoadError(
            f"Explicit column '{override}' for '{logical_name}' not found. "
            f"Available columns: {', '.join(available_columns)}"
        )

    for alias in aliases:
        if alias in by_lower:
            return by_lower[alias]

    if required:
        raise DataLoadError(
            f"Missing required column for '{logical_name}' "
            f"(expected one of {', '.join(aliases)}). "
            f"Available columns: {', '.join(available_columns)}"
        )
    return None


def load_table(path: str | Path, input_format: str | None = None) -> LoadedTable:
    """Load a CSV or JSONL file into raw row dictionaries with 1-based line numbers."""
    file_path = Path(path)
    if not file_path.exists():
        raise DataLoadError(f"Input file not found: {file_path}")
    if not file_path.is_file():
        raise DataLoadError(f"Input path is not a file: {file_path}")

    fmt = detect_format(file_path, explicit_format=input_format)
    rows: list[tuple[int, dict[str, Any]]] = []
    parse_diagnostics: list[Diagnostic] = []
    columns: list[str] = []
    total_rows = 0

    try:
        with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
            if fmt == "csv":
                reader = csv.DictReader(handle)
                if reader.fieldnames is None:
                    raise DataLoadError(f"CSV file '{file_path}' is empty or missing a header row.")
                columns = [c.strip() for c in reader.fieldnames if c is not None]
                for line_no, raw_row in enumerate(reader, start=2):
                    if raw_row is None:
                        continue
                    if all((v is None or str(v).strip() == "") for v in raw_row.values()):
                        continue
                    total_rows += 1
                    cleaned_row = {
                        k.strip(): v for k, v in raw_row.items() if k is not None and k.strip()
                    }
                    if None in raw_row and raw_row[None]:
                        parse_diagnostics.append(
                            Diagnostic(
                                code="PARSE_ERROR",
                                severity=Severity.ERROR,
                                row=line_no,
                                message=(
                                    f"Row {line_no} contains {len(raw_row[None])} extra "
                                    "unnamed CSV fields."
                                ),
                                details={"extra_fields": raw_row[None]},
                            )
                        )
                    rows.append((line_no, cleaned_row))
            else:
                seen_cols: dict[str, None] = {}
                for line_no, line in enumerate(handle, start=1):
                    stripped = line.strip()
                    if not stripped:
                        continue
                    total_rows += 1
                    try:
                        obj = json.loads(stripped)
                    except json.JSONDecodeError as exc:
                        parse_diagnostics.append(
                            Diagnostic(
                                code="PARSE_ERROR",
                                severity=Severity.ERROR,
                                row=line_no,
                                message=f"Invalid JSON on line {line_no}: {exc.msg}",
                                details={"line": line_no},
                            )
                        )
                        continue
                    if not isinstance(obj, dict):
                        parse_diagnostics.append(
                            Diagnostic(
                                code="PARSE_ERROR",
                                severity=Severity.ERROR,
                                row=line_no,
                                message=(
                                    f"Expected JSON object on line {line_no}, "
                                    f"got {type(obj).__name__}."
                                ),
                                details={"line": line_no},
                            )
                        )
                        continue
                    for key in obj:
                        seen_cols.setdefault(str(key), None)
                    rows.append((line_no, obj))
                columns = list(seen_cols.keys())
    except OSError as exc:
        raise DataLoadError(f"Failed reading '{file_path}': {exc}") from exc

    return LoadedTable(
        source=str(file_path),
        total_rows=total_rows,
        columns=columns,
        rows=rows,
        parse_diagnostics=parse_diagnostics,
    )


def load_ohlcv(
    path: str | Path,
    input_format: str | None = None,
    columns: ColumnMapping | None = None,
) -> LoadedOHLCV:
    """Load and parse OHLCV bars from a CSV or JSONL file."""
    table = load_table(path, input_format=input_format)
    mapping = columns or ColumnMapping()

    if not table.columns and table.total_rows == 0:
        return LoadedOHLCV(
            source=table.source,
            total_rows=0,
            bars=[],
            parse_diagnostics=table.parse_diagnostics,
        )

    if not table.columns:
        return LoadedOHLCV(
            source=table.source,
            total_rows=table.total_rows,
            bars=[],
            parse_diagnostics=table.parse_diagnostics,
        )

    ts_col = resolve_column(
        table.columns,
        mapping.timestamp,
        _TIMESTAMP_ALIASES,
        required=True,
        logical_name="timestamp",
    )
    open_col = resolve_column(
        table.columns, mapping.open, _OPEN_ALIASES, required=True, logical_name="open"
    )
    high_col = resolve_column(
        table.columns, mapping.high, _HIGH_ALIASES, required=True, logical_name="high"
    )
    low_col = resolve_column(
        table.columns, mapping.low, _LOW_ALIASES, required=True, logical_name="low"
    )
    close_col = resolve_column(
        table.columns, mapping.close, _CLOSE_ALIASES, required=True, logical_name="close"
    )
    vol_col = resolve_column(
        table.columns, mapping.volume, _VOLUME_ALIASES, required=True, logical_name="volume"
    )
    sym_col = resolve_column(
        table.columns, mapping.symbol, _SYMBOL_ALIASES, required=False, logical_name="symbol"
    )

    assert ts_col is not None
    assert open_col is not None
    assert high_col is not None
    assert low_col is not None
    assert close_col is not None
    assert vol_col is not None

    bars: list[OHLCVBar] = []
    diagnostics = list(table.parse_diagnostics)

    for row_num, raw_row in table.rows:
        symbol = "DEFAULT"
        if sym_col is not None:
            raw_sym = raw_row.get(sym_col)
            if raw_sym is not None and str(raw_sym).strip():
                symbol = str(raw_sym).strip()

        raw_ts = raw_row.get(ts_col)
        raw_ts_str = "" if raw_ts is None else str(raw_ts).strip()
        try:
            parsed_ts = parse_timestamp(raw_ts)
        except ValueError as exc:
            diagnostics.append(
                Diagnostic(
                    code="PARSE_ERROR",
                    severity=Severity.ERROR,
                    row=row_num,
                    timestamp=raw_ts_str,
                    symbol=symbol,
                    message=f"Failed to parse timestamp: {exc}",
                    details={"field": ts_col, "raw_value": raw_ts_str},
                )
            )
            continue

        try:
            o = parse_float(raw_row.get(open_col), open_col)
            h = parse_float(raw_row.get(high_col), high_col)
            lo = parse_float(raw_row.get(low_col), low_col)
            c = parse_float(raw_row.get(close_col), close_col)
            v = parse_float(raw_row.get(vol_col), vol_col)
        except ValueError as exc:
            diagnostics.append(
                Diagnostic(
                    code="PARSE_ERROR",
                    severity=Severity.ERROR,
                    row=row_num,
                    timestamp=raw_ts_str,
                    symbol=symbol,
                    message=str(exc),
                    details={"row": row_num},
                )
            )
            continue

        bars.append(
            OHLCVBar(
                row=row_num,
                timestamp=parsed_ts,
                raw_timestamp=raw_ts_str or parsed_ts.isoformat(),
                open=o,
                high=h,
                low=lo,
                close=c,
                volume=v,
                symbol=symbol,
            )
        )

    return LoadedOHLCV(
        source=table.source,
        total_rows=table.total_rows,
        bars=bars,
        parse_diagnostics=diagnostics,
    )
