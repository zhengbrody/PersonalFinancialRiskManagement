"""Out-of-sample check of the app's one-day "bad day" figures.

For every day it states a 95% one-day loss from the ``WINDOW`` returns BEFORE
that day, then looks at what the day did. A correct 95% figure is exceeded on
about 1 day in 20. Three figures are compared on the same days:

* ``historical``: the 5% quantile of past returns, as the score's daily VaR;
* ``normal``: 1.645 standard deviations, as the risk outlook's "bad day";
* ``fixed``: the benchmark. The 5% quantile of the first window, never updated.

``average_miss`` is the mean quantile loss: lower is better, and a figure that
is merely huge (so never exceeded) scores badly.

``check_shares`` is what the product shows: share counts held constant, each
day's mix valued at the close before it. The command below holds the weights
constant instead. Nothing is downloaded, and nothing is written:

    python -m backend.app.risk_validation.one_day_var \
        --prices closes.csv --weights AAA=0.6,BBB=0.4

``closes.csv`` has one row per session: a date column first, then one column of
closing prices per ticker. A result describes these prices and this mix only.
It is not an accuracy claim for any other portfolio.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from dataclasses import dataclass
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
    """The prices cannot support a conclusion."""

    def __init__(self, returns: int) -> None:
        self.returns = returns
        super().__init__(
            f"{returns} usable daily returns: {WINDOW} are needed before the first test "
            f"day and {MIN_TEST_DAYS} days to test on, {WINDOW + MIN_TEST_DAYS} in all"
        )


@dataclass(frozen=True)
class Replay:
    """What was stated for each test day, and what that day then did."""

    days: pd.DatetimeIndex
    outcome: np.ndarray
    stated: dict[str, np.ndarray]
    days_left_out: int


def check(prices: pd.DataFrame, weights: Mapping[str, float]) -> dict[str, Any]:
    """Measure the three figures with ``weights`` held constant."""
    closes = _closes(prices, weights, "weight")
    returns = daily_returns(closes)
    share = pd.Series(weights, dtype=float)
    mix = pd.DataFrame([share / share.sum()] * len(returns)).set_axis(returns.index)
    return _result(_replay(returns, mix))


def check_shares(prices: pd.DataFrame, shares: Mapping[str, float]) -> dict[str, Any]:
    """Measure the three figures with share counts held constant."""
    return _result(replay_shares(prices, shares))


def replay_shares(prices: pd.DataFrame, shares: Mapping[str, float]) -> Replay:
    """Every figure uses closes before its day only, for the mix as well: today's
    mix is made of today's prices, which nobody had then."""
    closes = _closes(prices, shares, "share count")
    returns = daily_returns(closes)
    value = closes.loc[returns.index].shift(1) * pd.Series(shares, dtype=float)
    return _replay(returns, value.div(value.sum(axis=1), axis=0))


def _closes(prices: pd.DataFrame, held: Mapping[str, float], what: str) -> pd.DataFrame:
    absent = sorted(set(held) - set(prices.columns))
    if absent:
        raise ValueError(f"no price column for {', '.join(absent)}")
    if not held or any(not v > 0 for v in held.values()):
        raise ValueError(f"every {what} must be above zero")
    closes = prices[list(held)].astype(float)
    if (closes <= 0).any().any():
        raise ValueError("a price is zero or negative")
    return closes[~closes.index.duplicated(keep="last")].sort_index()


def _replay(returns: pd.DataFrame, mix: pd.DataFrame) -> Replay:
    """``mix`` is the weight of each holding going into each day of ``returns``."""
    every = returns.iloc[1:]
    known = every.dropna()
    days = len(known) - WINDOW
    if days < MIN_TEST_DAYS:
        raise NotEnoughData(len(known))
    moves = known.to_numpy()
    weights = mix.loc[known.index[WINDOW:]].to_numpy()
    past = np.lib.stride_tricks.sliding_window_view(moves, WINDOW, axis=0)[:days]
    year = np.einsum("dhw,dh->dw", past, weights)  # the day's mix, over the year before it
    return Replay(
        days=known.index[WINDOW:],
        outcome=(moves[WINDOW:] * weights).sum(axis=1),
        stated={
            "historical": np.quantile(year, TAIL, axis=1),
            "normal": -1.645 * year.std(axis=1, ddof=1),
            "fixed": np.full(days, np.quantile(year[0], TAIL)),
        },
        days_left_out=len(every) - len(known),
    )


def _result(replay: Replay) -> dict[str, Any]:
    return {
        "first_test_day": replay.days[0].strftime("%Y-%m-%d"),
        "last_test_day": replay.days[-1].strftime("%Y-%m-%d"),
        "test_days": len(replay.days),
        "days_left_out_for_missing_prices": replay.days_left_out,
        "expected_breaches": TAIL * len(replay.days),
        "figures": {name: _measure(replay.outcome, level) for name, level in replay.stated.items()},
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
