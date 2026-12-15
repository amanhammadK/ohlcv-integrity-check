# ohlcv-integrity-check

Quant market-data validator for OHLCV price histories and feature tables prior to backtesting.

`ohlcv-integrity-check` (`ohlcv-check` CLI / `ohlcv_check` Python package) runs deterministic, zero-dependency checks over CSV and JSONL market datasets to catch bar inversions, unadjusted stock splits, symbol collisions, stale zero-volume runs, missing trading sessions, timestamp ordering defects, and feature-table lookahead leakage.

## Architecture

```text
  CSV / JSONL input
         |
         v
  +------------------+     column aliasing & timestamp parsing
  | loader.py        |---> PARSE_ERROR diagnostics on malformed rows
  +------------------+
         |
         +-----------------------------+
         |                             |
         v                             v
  +------------------+          +----------------------+
  | validator.py     |          | leakage.py           |
  |  - bar invariants|          |  - forward returns   |
  |  - split matcher |          |  - exact future leak |
  |  - stale runs    |          |  - Pearson/Spearman  |
  |  - calendar.py   |          |  - directional hit % |
  +------------------+          +----------------------+
         |                             |
         +--------------+--------------+
                        |
                        v
               +------------------+
               | reporter.py      |---> text / json / jsonl + CI exit code (0/1/2)
               +------------------+
```

## Installation

Requires Python 3.10 or newer. Zero third-party runtime dependencies.

```bash
pip install git+https://github.com/amanhammadK/ohlcv-integrity-check.git
```

For local development:

```bash
git clone https://github.com/amanhammadK/ohlcv-integrity-check.git
cd ohlcv-integrity-check
pip install -e ".[dev]"
```

## CLI Usage

### 1. Validate OHLCV Price History

```bash
ohlcv-check validate data/acme_daily.csv
```

Sample output:

```text
OHLCV Integrity Report [FAIL]
Source   : data/acme_daily.csv
Rows     : 6 total, 6 parsed, 1 symbol(s)
Findings : 3 error(s), 4 warning(s), 0 info(s)

Summary by rule:
  MISSING_SESSION            1
  OHLC_INVERSION             1
  STALE_FLAT_RUN             1
  UNADJUSTED_SPLIT           1
  ZERO_VOLUME_BAR            3

Diagnostics:
  [ERROR  ] OHLC_INVERSION [ACME | row 4 | 2024-03-13]: OHLC bar invariant violated: open (103.0) > high (101.5).
  [WARNING] ZERO_VOLUME_BAR [ACME | row 5 | 2024-03-15]: Zero-volume bar detected.
  [WARNING] ZERO_VOLUME_BAR [ACME | row 6 | 2024-03-18]: Zero-volume bar detected.
  [WARNING] ZERO_VOLUME_BAR [ACME | row 7 | 2024-03-19]: Zero-volume bar detected.
  [ERROR  ] UNADJUSTED_SPLIT [ACME | row 3 | 2024-03-12]: Suspected unadjusted 2:1 stock split: overnight move -50.00% (prev close 201.4 -> open 100.7).
  [ERROR  ] STALE_FLAT_RUN [ACME | row 5 | 2024-03-15]: Stale flat run: 3 consecutive flat (O=H=L=C) bars, frozen at price 101, all zero volume (2024-03-15 to 2024-03-19).
  [WARNING] MISSING_SESSION [ACME | 2024-03-14]: Missing expected trading session 2024-03-14 (between 2024-03-13 and 2024-03-15).
```

Use JSON or JSONL output in CI pipelines, and `--strict` to fail on warnings:

```bash
ohlcv-check validate data/prices.jsonl --strict --format json
ohlcv-check validate data/btc_1h.csv --calendar crypto --interval-minutes 60 --format jsonl
```

### 2. Check Feature Tables for Lookahead Leakage

```bash
ohlcv-check check-leakage data/features.csv --horizons 1
```

Sample output:

```text
Lookahead Leakage Report [FAIL]
Source   : data/features.csv
Scope    : 100 row(s), 1 symbol(s), 3 feature(s), horizons=[1]
Findings : 2 error(s), 0 warning(s)

Feature                    H      N   Pearson  Spearman   t-stat    Lag-r    Hit%
----------------------------------------------------------------------------------
lag1_ret                   1     99   +0.0450   +0.0554    +0.44  +1.0000   56.1%
ma5_dev                    1     99   -0.0318   -0.0214    -0.31  +0.7264   53.1%
leaked_alpha               1     99   +0.8433   +0.8462   +15.45  +0.0299   83.8%

Findings:
  [ERROR  ] LOOKAHEAD_CORRELATION: Feature 'leaked_alpha' shows high forward correlation at horizon 1: pearson_r=0.843274, spearman_r=0.846197, t=15.4521 (n=99).
  [ERROR  ] SUSPICIOUS_HIT_RATE: Feature 'leaked_alpha' predicts forward return sign on 83.8% of 99 non-zero rows (horizon=1, z=6.73).
```

Multi-horizon and explicit target auditing:

```bash
ohlcv-check check-leakage data/multi_symbol_features.jsonl --horizons 1,5 --features alpha_1,alpha_2
ohlcv-check check-leakage data/features.csv --target fwd_ret_5d --warn-corr 0.20 --error-corr 0.45
```

### 3. Inspect Dataset Summary

```bash
ohlcv-check inspect data/universe.csv
```

## Subcommands and Flags

| Subcommand | Flag | Default | Description |
| --- | --- | --- | --- |
| `validate` | `--input-format {csv,jsonl}` | auto | Override input format auto-detection |
| `validate` | `--format {text,json,jsonl}` | `text` | Diagnostic output format |
| `validate` | `--strict` | off | Return exit code 1 when warnings are present |
| `validate` | `--jump-threshold FLOAT` | `0.30` | Overnight jump threshold (decimal fraction, 0.30 = 30%) |
| `validate` | `--split-tolerance FLOAT` | `0.05` | Relative tolerance for matching common split ratios |
| `validate` | `--min-flat-run INT` | `3` | Minimum consecutive `O=H=L=C` bars flagged as `STALE_FLAT_RUN` |
| `validate` | `--no-zero-volume` | off | Suppress `ZERO_VOLUME_BAR` warnings |
| `validate` | `--allow-zero-price` | off | Allow zero OHLC prices without `NON_POSITIVE_PRICE` errors |
| `validate` | `--calendar {us,weekdays,crypto,none}` | `us` | Expected trading calendar for session gap checks |
| `validate` | `--holidays PATH` | none | Path to newline-delimited `YYYY-MM-DD` custom holiday file |
| `validate` | `--interval-minutes INT` | inferred | Expected intraday cadence in minutes for intraday gap checks |
| `validate` | `--only CODES` | all | Comma-separated diagnostic codes to include |
| `validate` | `--ignore CODES` | none | Comma-separated diagnostic codes to suppress |
| `validate` | `--timestamp-col` ... `--symbol-col` | auto | Explicit column name overrides |
| `check-leakage` | `--horizons LIST` | `1` | Comma-separated forward return horizons in bars |
| `check-leakage` | `--target COL` | computed | Explicit target column instead of forward close return |
| `check-leakage` | `--features LIST` | auto | Comma-separated feature columns to audit |
| `check-leakage` | `--exclude LIST` | none | Comma-separated columns to skip |
| `check-leakage` | `--warn-corr FLOAT` | `0.25` | Absolute correlation threshold for warning |
| `check-leakage` | `--error-corr FLOAT` | `0.50` | Absolute correlation threshold for error |
| `check-leakage` | `--min-t-stat FLOAT` | `3.0` | Minimum absolute t-statistic or z-score to flag leakage |
| `check-leakage` | `--min-samples INT` | `15` | Minimum valid paired rows per feature |
| `inspect` | `--format {text,json}` | `text` | Print per-symbol bar counts, cadence, date bounds, and jump stats |

## Diagnostic Codes and Exit Codes

| Code | Severity | Meaning |
| --- | --- | --- |
| `PARSE_ERROR` | error | Malformed JSON line, extra CSV fields, or unparseable timestamp/float |
| `NON_FINITE_VALUE` | error | `NaN` or `Inf` in OHLC or volume fields |
| `NEGATIVE_PRICE` | error | Negative open, high, low, or close price |
| `NON_POSITIVE_PRICE` | error | Zero price when `--allow-zero-price` is not set |
| `NEGATIVE_VOLUME` | error | Negative bar volume |
| `OHLC_INVERSION` | error | Violation of `low <= open, close <= high` or `low <= high` |
| `DUPLICATE_TIMESTAMP` | error | Repeated timestamp within the same symbol |
| `OUT_OF_ORDER_TIMESTAMP` | error | Non-monotonic timestamp preceding an earlier row |
| `UNADJUSTED_SPLIT` | error | Overnight jump exceeding threshold matching a common split ratio (e.g. `2:1`, `1:5`) |
| `OVERNIGHT_JUMP` | error | Overnight jump exceeding threshold without a standard split match (possible symbol collision) |
| `STALE_FLAT_RUN` | error / warning | Consecutive `O=H=L=C` run (error when price is frozen or volume is all zero) |
| `ZERO_VOLUME_BAR` | warning | Individual bar with zero traded volume |
| `MISSING_SESSION` | warning | Missing expected daily session according to selected calendar |
| `MISSING_INTRADAY_BARS` | warning | Intraday cadence gap within the same trading date |
| `EXACT_FUTURE_LEAK` | error | Feature matches a future bar field or forward return within tolerance |
| `LOOKAHEAD_CORRELATION` | error / warning | Statistically significant Pearson or Spearman correlation with forward returns |
| `SUSPICIOUS_HIT_RATE` | error / warning | Statistically significant directional accuracy against forward return sign |

Exit codes:
- `0`: Validation passed (no errors; warnings allowed unless `--strict` is set)
- `1`: Validation or leakage findings failed the check
- `2`: File I/O, schema, or CLI argument error

## Python API

```python
from ohlcv_check import LeakageConfig, ValidationConfig, check_leakage_file, validate_file

val_report = validate_file(
    "data/prices.csv",
    config=ValidationConfig(overnight_jump_threshold=0.30, calendar="us"),
)
if not val_report.passed(strict=True):
    for diag in val_report.diagnostics:
        print(diag.code, diag.severity.value, diag.message)

leak_report = check_leakage_file(
    "data/features.csv",
    config=LeakageConfig(horizons=(1, 5), error_corr_threshold=0.50),
)
assert leak_report.passed()
```

## Development and Testing

```bash
ruff format --check src tests
ruff check src tests
pytest -q
python -m ohlcv_check --help
```

## License

MIT License. See [LICENSE](LICENSE).
