"""Text, JSON, and JSONL formatters for validation, leakage, and inspection reports."""

from __future__ import annotations

import json
from typing import Any

from ohlcv_check.models import LeakageReport, ValidationReport


def format_validation_report(
    report: ValidationReport,
    output_format: str = "text",
    strict: bool = False,
    max_diagnostics: int = 50,
) -> str:
    """Format a ValidationReport as text, json, or jsonl."""
    fmt = output_format.strip().lower()
    if fmt == "json":
        payload = report.to_dict()
        payload["passed"] = report.passed(strict=strict)
        payload["strict"] = strict
        return json.dumps(payload, indent=2)

    if fmt == "jsonl":
        lines = [json.dumps(diag.to_dict()) for diag in report.diagnostics]
        return "\n".join(lines)

    if fmt != "text":
        raise ValueError(f"Unsupported output format '{output_format}'. Use text, json, or jsonl.")

    status = "PASS" if report.passed(strict=strict) else "FAIL"
    lines: list[str] = [
        f"OHLCV Integrity Report [{status}]",
        f"Source   : {report.source}",
        (
            f"Rows     : {report.total_rows} total, {report.parsed_bars} parsed, "
            f"{len(report.symbols)} symbol(s)"
        ),
        (
            f"Findings : {report.error_count} error(s), "
            f"{report.warning_count} warning(s), {report.info_count} info(s)"
        ),
    ]

    counts = report.counts_by_code()
    if counts:
        lines.append("")
        lines.append("Summary by rule:")
        for code, count in counts.items():
            lines.append(f"  {code:<26} {count}")

    if report.diagnostics:
        lines.append("")
        lines.append("Diagnostics:")
        shown = report.diagnostics[:max_diagnostics] if max_diagnostics > 0 else report.diagnostics
        for diag in shown:
            sev = diag.severity.value.upper()
            loc_parts: list[str] = []
            if diag.symbol and diag.symbol != "DEFAULT":
                loc_parts.append(diag.symbol)
            if diag.row is not None:
                loc_parts.append(f"row {diag.row}")
            if diag.timestamp:
                loc_parts.append(diag.timestamp)
            loc = f" [{' | '.join(loc_parts)}]" if loc_parts else ""
            lines.append(f"  [{sev:<7}] {diag.code}{loc}: {diag.message}")

        omitted = len(report.diagnostics) - len(shown)
        if omitted > 0:
            lines.append(
                f"  ... {omitted} more diagnostic(s) omitted "
                "(pass --max-diagnostics 0 or --format json)."
            )

    return "\n".join(lines)


def format_leakage_report(
    report: LeakageReport,
    output_format: str = "text",
    strict: bool = False,
) -> str:
    """Format a LeakageReport as text, json, or jsonl."""
    fmt = output_format.strip().lower()
    if fmt == "json":
        payload = report.to_dict()
        payload["passed"] = report.passed(strict=strict)
        payload["strict"] = strict
        return json.dumps(payload, indent=2)

    if fmt == "jsonl":
        lines = [json.dumps(diag.to_dict()) for diag in report.diagnostics]
        return "\n".join(lines)

    if fmt != "text":
        raise ValueError(f"Unsupported output format '{output_format}'. Use text, json, or jsonl.")

    status = "PASS" if report.passed(strict=strict) else "FAIL"
    lines: list[str] = [
        f"Lookahead Leakage Report [{status}]",
        f"Source   : {report.source}",
        (
            f"Scope    : {report.total_rows} row(s), {len(report.symbols)} symbol(s), "
            f"{len(report.features_checked)} feature(s), horizons={report.horizons}"
        ),
        f"Findings : {report.error_count} error(s), {report.warning_count} warning(s)",
    ]

    if report.metrics:
        lines.append("")
        lines.append(
            f"{'Feature':<24} {'H':>3} {'N':>6} {'Pearson':>9} "
            f"{'Spearman':>9} {'t-stat':>8} {'Lag-r':>8} {'Hit%':>7}"
        )
        lines.append("-" * 82)
        for m in report.metrics:
            p_str = f"{m.pearson_r:+.4f}" if m.pearson_r is not None else "n/a"
            s_str = f"{m.spearman_r:+.4f}" if m.spearman_r is not None else "n/a"
            t_str = f"{m.t_stat:+.2f}" if m.t_stat is not None else "n/a"
            l_str = f"{m.lag_pearson_r:+.4f}" if m.lag_pearson_r is not None else "n/a"
            h_str = (
                f"{m.directional_hit_rate * 100:5.1f}%"
                if m.directional_hit_rate is not None
                else "n/a"
            )
            lines.append(
                f"{m.feature:<24} {m.horizon:>3} {m.n_samples:>6} {p_str:>9} "
                f"{s_str:>9} {t_str:>8} {l_str:>8} {h_str:>7}"
            )

    if report.diagnostics:
        lines.append("")
        lines.append("Findings:")
        for diag in report.diagnostics:
            sev = diag.severity.value.upper()
            lines.append(f"  [{sev:<7}] {diag.code}: {diag.message}")

    return "\n".join(lines)


def format_inspect_report(report: ValidationReport, output_format: str = "text") -> str:
    """Format dataset inspection summary as text or json."""
    fmt = output_format.strip().lower()
    if fmt == "json":
        payload: dict[str, Any] = {
            "schema_version": "1.0",
            "command": "inspect",
            "source": report.source,
            "total_rows": report.total_rows,
            "parsed_bars": report.parsed_bars,
            "parse_errors": sum(1 for d in report.diagnostics if d.code == "PARSE_ERROR"),
            "symbols": [s.to_dict() for s in report.summaries],
        }
        return json.dumps(payload, indent=2)

    if fmt != "text":
        raise ValueError(f"Unsupported output format '{output_format}'. Use text or json.")

    lines: list[str] = [
        "OHLCV Dataset Summary",
        f"Source : {report.source}",
        f"Rows   : {report.total_rows} total, {report.parsed_bars} parsed",
    ]
    if not report.summaries:
        lines.append("No valid OHLCV bars found.")
        return "\n".join(lines)

    lines.append("")
    lines.append(
        f"{'Symbol':<12} {'Bars':>7} {'Cadence':<8} {'Start':<19} {'End':<19} "
        f"{'ZeroVol':>7} {'Flat':>6} {'MaxJump':>8}"
    )
    lines.append("-" * 96)
    for s in report.summaries:
        jump_str = (
            f"{s.max_abs_overnight_jump * 100:6.1f}%"
            if s.max_abs_overnight_jump is not None
            else "n/a"
        )
        lines.append(
            f"{s.symbol:<12} {s.bar_count:>7} {s.inferred_cadence:<8} "
            f"{s.start_timestamp[:19]:<19} {s.end_timestamp[:19]:<19} "
            f"{s.zero_volume_bars:>7} {s.flat_bars:>6} {jump_str:>8}"
        )
    return "\n".join(lines)
