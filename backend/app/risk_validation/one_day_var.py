"""Out-of-sample check of the app's one-day "bad day" figures on a price file.

    python -m backend.app.risk_validation.one_day_var \
        --prices closes.csv --weights AAA=0.6,BBB=0.4

``closes.csv`` has one row per session: a date column first, then one column of
closing prices per ticker. Nothing is downloaded, and nothing is written.

For every day it states a 95% one-day loss from the ``WINDOW`` returns BEFORE
that day, then looks at what the day did. A correct 95% figure is exceeded on
about 1 day in 20. Three figures are compared on the same days:

* ``historical``: the 5% quantile of past returns, as the score's daily VaR;
* ``normal``: 1.645 standard deviations, as the risk outlook's "bad day";
* ``fixed``: the benchmark. The 5% quantile of the first window, never updated.

``average_miss`` is the mean quantile loss: lower is better, and a figure that
is merely huge (so never exceeded) scores badly. The result describes this file
and these weights only. It is not an accuracy claim for any other portfolio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

import numpy as np
import pandas as pd

from libs.mindmarket_core.market_calendar import daily_returns
from libs.mindmarket_core.var_coverage import coverage_tests

TAIL = 0.05
WINDOW = 252  # one year of returns behind every figure
# 250 days give 12.5 expected breaches. Under that, a good figure and a poor one
# cannot be told apart.
MIN_TEST_DAYS = 250


class NotEnoughData(ValueError):
    """The file cannot support a conclusion."""


def check(prices: pd.DataFrame, weights: Mapping[str, float]) -> dict[str, Any]:
    """Measure the three figures. ``weights`` are held constant, as the app does."""
    absent = sorted(set(weights) - set(prices.columns))
    if absent:
        raise ValueError(f"no price column for {', '.join(absent)}")
    if not weights or any(not w > 0 for w in weights.values()):
        raise ValueError("every weight must be above zero")
    closes = prices[list(weights)].astype(float)
    if (closes <= 0).any().any():
        raise ValueError("a price is zero or negative")

    every = daily_returns(closes).iloc[1:]
    known = every.dropna()
    share = np.array(list(weights.values())) / sum(weights.values())
    returns = known.to_numpy() @ share
    days = len(returns) - WINDOW
    if days < MIN_TEST_DAYS:
        raise NotEnoughData(
            f"{len(returns)} usable daily returns: {WINDOW} are needed before the first test "
            f"day and {MIN_TEST_DAYS} days to test on, {WINDOW + MIN_TEST_DAYS} in all"
        )

    past = np.lib.stride_tricks.sliding_window_view(returns, WINDOW)[:days]
    outcome = returns[WINDOW:]
    fixed = float(np.quantile(returns[:WINDOW], TAIL))
    figures = {
        "historical": np.quantile(past, TAIL, axis=1),
        "normal": -1.645 * past.std(axis=1, ddof=1),
        "fixed": np.full(days, fixed),
    }
    return {
        "first_test_day": known.index[WINDOW].strftime("%Y-%m-%d"),
        "last_test_day": known.index[-1].strftime("%Y-%m-%d"),
        "test_days": days,
        "days_left_out_for_missing_prices": int(len(every) - len(known)),
        "expected_breaches": TAIL * days,
        "figures": {name: _measure(outcome, level) for name, level in figures.items()},
    }


def _measure(outcome: np.ndarray, level: np.ndarray) -> dict[str, Any]:
    level = np.minimum(level, 0.0)  # a loss figure is never a gain
    breached = outcome < level
    tests = coverage_tests(breached, TAIL)
    miss = np.where(breached, (1 - TAIL) * (level - outcome), TAIL * (outcome - level))
    return {
        "breaches": int(breached.sum()),
        "breach_rate": float(breached.mean()),
        "average_miss": float(miss.mean()),
        "p_count": tests["p_uc"],
        "p_clustering": tests["p_ind"],
    }


def _weights(text: str) -> dict[str, float]:
    out = {}
    for part in text.split(","):
        ticker, _, weight = part.partition("=")
        out[ticker.strip()] = float(weight)
    return out


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--prices", required=True, type=Path)
    parser.add_argument("--weights", required=True, help="AAA=0.6,BBB=0.4")
    args = parser.parse_args(argv)
    try:
        frame = pd.read_csv(args.prices, index_col=0, parse_dates=True)
        result = check(frame, _weights(args.weights))
    except (OSError, ValueError) as exc:
        print(f"cannot check: {exc}", file=sys.stderr)
        return 2
    file_hash = hashlib.sha256(args.prices.read_bytes()).hexdigest()
    print(json.dumps({"prices_sha256": file_hash, "window": WINDOW, **result}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
