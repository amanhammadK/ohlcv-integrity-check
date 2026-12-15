"""Allow running the package via `python -m ohlcv_check`."""

from __future__ import annotations

import sys

from ohlcv_check.cli import main

if __name__ == "__main__":
    sys.exit(main())
