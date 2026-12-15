"""End-to-end CLI tests covering exit codes, output formats, and subcommands."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from ohlcv_check.cli import main


def test_cli_validate_clean_exit_0(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = tmp_path / "clean.csv"
    csv_path.write_text(
        "\n".join(
            [
                "date,open,high,low,close,volume",
                "2024-01-02,100,102,99,101,5000",
                "2024-01-03,101,103,100,102,5200",
                "2024-01-04,102,104,101,103,5100",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    code = main(["validate", str(csv_path)])
    out = capsys.readouterr().out
    assert code == 0
    assert "PASS" in out


def test_cli_validate_strict_mode_on_warnings(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = tmp_path / "warn.csv"
    csv_path.write_text(
        "\n".join(
            [
                "date,open,high,low,close,volume",
                "2024-01-02,100,102,99,101,0",  # ZERO_VOLUME_BAR warning
                "2024-01-03,101,103,100,102,5200",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert main(["validate", str(csv_path)]) == 0
    capsys.readouterr()

    assert main(["validate", str(csv_path), "--strict"]) == 1
    out = capsys.readouterr().out
    assert "FAIL" in out
    assert "ZERO_VOLUME_BAR" in out


def test_cli_validate_json_and_jsonl_formats(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    csv_path = tmp_path / "errors.csv"
    csv_path.write_text(
        "\n".join(
            [
                "date,open,high,low,close,volume",
                "2024-01-02,200,204,198,200,1000",
                "2024-01-03,100,95,99,100,0",  # split + inversion + zero volume
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    code_json = main(["validate", str(csv_path), "--format", "json"])
    assert code_json == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert payload["summary"]["errors"] >= 2
    assert any(d["code"] == "OHLC_INVERSION" for d in payload["diagnostics"])
    assert any(d["code"] == "UNADJUSTED_SPLIT" for d in payload["diagnostics"])

    code_jsonl = main(["validate", str(csv_path), "--format", "jsonl"])
    assert code_jsonl == 1
    lines = [line for line in capsys.readouterr().out.splitlines() if line.strip()]
    assert len(lines) == len(payload["diagnostics"])
    parsed_lines = [json.loads(line) for line in lines]
    assert {item["code"] for item in parsed_lines} == {d["code"] for d in payload["diagnostics"]}


def test_cli_validate_missing_file_returns_2(capsys: pytest.CaptureFixture[str]) -> None:
    code = main(["validate", "does_not_exist_12345.csv"])
    captured = capsys.readouterr()
    assert code == 2
    assert "error:" in captured.err


def test_cli_check_leakage_exit_codes_and_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = ["date,close,leaked_ret"]
    price = 100.0
    prices = [price]
    for i in range(1, 35):
        price = round(price * (1.0 + (0.01 if i % 2 == 0 else -0.008)), 4)
        prices.append(price)
    for i in range(len(prices) - 1):
        fwd = (prices[i + 1] - prices[i]) / prices[i]
        rows.append(
            f"2024-01-{i + 1:02d},{prices[i]},{fwd:.8f}"
            if i < 31
            else f"2024-02-{i - 30:02d},{prices[i]},{fwd:.8f}"
        )
    csv_path = tmp_path / "leak.csv"
    csv_path.write_text("\n".join(rows) + "\n", encoding="utf-8")

    code = main(["check-leakage", str(csv_path), "--format", "json"])
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["passed"] is False
    assert payload["diagnostics"][0]["code"] == "EXACT_FUTURE_LEAK"


def test_cli_inspect_text_and_json(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    csv_path = tmp_path / "inspect.csv"
    csv_path.write_text(
        "\n".join(
            [
                "date,symbol,open,high,low,close,volume",
                "2024-01-02,SPY,470,473,469,472,80000000",
                "2024-01-03,SPY,471,472,468,469,82000000",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    assert main(["inspect", str(csv_path)]) == 0
    text_out = capsys.readouterr().out
    assert "SPY" in text_out
    assert "daily" in text_out

    assert main(["inspect", str(csv_path), "--format", "json"]) == 0
    json_out = json.loads(capsys.readouterr().out)
    assert json_out["command"] == "inspect"
    assert json_out["symbols"][0]["symbol"] == "SPY"


def test_python_module_entrypoint_help() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "ohlcv_check", "--help"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0
    assert "validate" in result.stdout
    assert "check-leakage" in result.stdout
    assert "inspect" in result.stdout
