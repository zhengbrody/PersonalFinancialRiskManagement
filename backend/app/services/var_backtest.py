"""Has the one-day loss figure held up?

Two readings of one price fetch:

* ``out_of_sample``: every day's figure is stated from the year before it, for
  today's share counts at the close before that day, then compared with what the
  day did (``risk_validation.one_day_var``).
* the rest: a bell-curve loss figure estimated on a sample, and how often that
  same sample passed it. It describes the sample and its tails; it is not a test.

Deterministic + free. Raises the shared 422/500 envelope codes.
"""

from __future__ import annotations

import math
from typing import Optional

from libs.mindmarket_core.market_calendar import daily_returns
from libs.mindmarket_core.var_coverage import TEST_SIZE, coverage_tests

from ..core.responses import APIError, server_error, unprocessable
from ..risk_validation import one_day_var
from ._common import has_own_price, is_option_holding
from .quant_backtest import _resolve_active_holdings

# z-scores for one-tailed Gaussian VaR.
_Z95 = 1.645
_Z99 = 2.326
# A year behind the first figure and two to test on. Longer than Massive can
# serve, so yfinance answers first and Massive is only asked for what it lacks.
_HISTORY_DAYS = 3 * 365
_SAMPLE_DAYS = 550  # the in-sample figures: the last ~1.5 years of the same prices
_MIN_SAMPLE = 60
_BINS = 25

_NEEDED = one_day_var.WINDOW + one_day_var.MIN_TEST_DAYS
# A holding with too few days is left out of the check, and named, while the rest
# is at least half of the value: the report's rule for recent listings.
_MIN_COVERED = 0.5

_NOTES = [
    "It replays the share counts you hold now, valued at the close before each test day. "
    "It is not a record of what you held then, or of figures shown to you then.",
    "Cash, loans and options are not in this check. The percentages are of the holdings it "
    "covers, not of your own money, so with a loan the same day costs you a larger share.",
    "Dividends are not added back, so the day one is paid out counts as a small loss.",
]


def _finite(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _shares(holding) -> float:
    return _finite((holding or {}).get("shares")) or 0.0


def _mv_weights(holdings: dict, tickers: list[str], price_frame) -> dict[str, float]:
    mvs: dict[str, float] = {}
    for tk in tickers:
        if tk not in price_frame.columns:
            continue
        closes = price_frame[tk].dropna()
        if closes.empty:
            continue
        shares = _shares(holdings.get(tk))
        if shares > 0:
            mvs[tk] = shares * float(closes.iloc[-1])
    total = sum(mvs.values())
    if total <= 0:
        raise APIError(
            status=422,
            code="no_priced_holdings",
            message="Could not price any holding (shares=0 or no quote).",
        )
    return {tk: v / total for tk, v in mvs.items()}


def run_var_backtest(user) -> dict:
    holdings = _resolve_active_holdings(user)
    # Options and coins we do not support have no share price history.
    tickers = sorted(k for k, h in holdings.items() if has_own_price(k, h))
    if not tickers:
        raise APIError(
            status=422,
            code="no_priced_holdings",
            message="No holding has a share price history. Options and unsupported coins are left out.",
        )

    from . import market_data

    try:
        # Without dividends: a dividend paid later lowers every adjusted close
        # before it, and the check may not know of it.
        price_frame = market_data.get_price_history(tickers, days=_HISTORY_DAYS, total_return=False)
    except Exception as exc:
        raise server_error("Market data fetch failed.", reason=type(exc).__name__) from exc
    if price_frame.empty:
        raise APIError(status=422, code="no_market_data", message="Could not fetch prices.")
    price_frame = price_frame.where(price_frame > 0)  # a zero is a missing price

    weights = _mv_weights(holdings, tickers, price_frame)
    check = _out_of_sample(price_frame, holdings, weights)
    sample = _in_sample(price_frame[list(weights)], weights)
    if sample is None and check["status"] == "unavailable":
        raise unprocessable(f"Need more price history to backtest VaR (≥{_MIN_SAMPLE} days).")
    return {
        "out_of_sample": check,
        "left_out": sorted(set(holdings) - set(weights)),
        **(sample or {}),
    }


# ── day by day, on days each figure had not seen ───────────────────


def _out_of_sample(price_frame, holdings: dict, weights: dict[str, float]) -> dict:
    days = daily_returns(price_frame[list(weights)]).notna().sum()
    young = {t: int(days[t]) for t in weights if days[t] < _NEEDED}
    kept = {t: _shares(holdings[t]) for t in weights if t not in young}
    out = {
        "status": "unavailable",
        "training_days": one_day_var.WINDOW,
        "test_days_needed": one_day_var.MIN_TEST_DAYS,
        "not_covered": _not_covered(holdings, weights, young),
        "notes": _NOTES,
    }
    if sum(weights[t] for t in kept) < _MIN_COVERED:
        named = ", ".join(f"{t} ({n})" for t, n in sorted(young.items()))
        return {**out, "reason": _too_few(f"Trading days of prices so far: {named}.")}
    try:
        got = one_day_var.check_shares(price_frame, kept)
    except one_day_var.NotEnoughData as exc:
        return {
            **out,
            "reason": _too_few(f"Only {exc.returns} trading days have a price for every holding."),
        }
    figures = {name: _figure(name, row) for name, row in got["figures"].items()}
    return {
        **out,
        "status": "checked",
        "first_test_day": got["first_test_day"],
        "last_test_day": got["last_test_day"],
        "test_days": got["test_days"],
        "days_left_out": got["days_left_out_for_missing_prices"],
        "expected_breaches": got["expected_breaches"],
        "shown": figures.pop("historical"),
        "compared_with": list(figures.values()),
    }


def _too_few(what: str) -> str:
    return (
        f"{what} The check needs {_NEEDED}: {one_day_var.WINDOW} before the first test day and "
        f"{one_day_var.MIN_TEST_DAYS} to test on. With fewer, nothing can be concluded."
    )


def _figure(method: str, row: dict) -> dict:
    count = "in_line"
    if row["p_count"] < TEST_SIZE:
        count = "too_many" if row["breach_rate"] > one_day_var.TAIL else "too_few"
    return {
        "method": method,
        "breaches": row["breaches"],
        "breach_rate": row["breach_rate"],
        "average_quantile_loss": row["average_miss"],
        "p_count": row["p_count"],
        "p_clustering": row["p_clustering"],
        "count": count,
    }


def _not_covered(holdings: dict, weights: dict[str, float], young: dict[str, int]) -> list[dict]:
    rows = []
    for ticker, holding in sorted(holdings.items()):
        if ticker in weights and ticker not in young:
            continue
        row: dict = {"ticker": ticker}
        if ticker in young:
            row |= {
                "reason": "short_history",
                "trading_days": young[ticker],
                "share_of_priced": weights[ticker],
            }
        elif is_option_holding(holding):
            row["reason"] = "option"
        elif not has_own_price(ticker, holding):
            row["reason"] = "unsupported_asset"
        else:
            row["reason"] = "no_price" if _shares(holding) > 0 else "no_shares"
        rows.append(row)
    return rows


# ── one sample, described by itself ────────────────────────────────


def _in_sample(prices, weights: dict[str, float]) -> Optional[dict]:
    """A bell curve fitted to the sample, and how often the sample passed it. None
    when there are too few days to describe."""
    import numpy as np
    import pandas as pd

    recent = prices[prices.index >= prices.index[-1] - pd.Timedelta(days=_SAMPLE_DAYS)]
    port = daily_returns(recent).dropna(how="any").mul(pd.Series(weights), axis=1).sum(axis=1)
    n = int(len(port))
    if n < _MIN_SAMPLE:
        return None

    mu = float(port.mean())
    sigma = float(port.std(ddof=1))
    # Gaussian 1-day VaR as a positive loss fraction.
    var_95 = max(0.0, -(mu - _Z95 * sigma))
    var_99 = max(0.0, -(mu - _Z99 * sigma))

    losses = -port  # positive = loss
    # Chronological breach indicator sequences (port is date-ordered) — the
    # Kupiec/Christoffersen tests need the ORDER, not just the counts.
    hits_95 = (losses > var_95).to_numpy()
    hits_99 = (losses > var_99).to_numpy()

    counts, edges = np.histogram(port.values, bins=_BINS)
    histogram = [
        {"x": _finite((edges[i] + edges[i + 1]) / 2.0), "count": int(counts[i])}
        for i in range(len(counts))
    ]

    return {
        "n_days": n,
        "mean_daily": _finite(mu),
        "vol_daily": _finite(sigma),
        "var_95": _finite(var_95),
        "var_99": _finite(var_99),
        # Empirical (historical) VaR for comparison.
        "hist_var_95": _finite(-np.quantile(port.values, 0.05)),
        "hist_var_99": _finite(-np.quantile(port.values, 0.01)),
        "breaches_95": int(hits_95.sum()),
        "expected_95": _finite(0.05 * n),
        "breaches_99": int(hits_99.sum()),
        "expected_99": _finite(0.01 * n),
        "worst_day": _finite(float(losses.max())),
        "histogram": histogram,
        "coverage_95": coverage_tests(hits_95, 0.05),
        "coverage_99": coverage_tests(hits_99, 0.01),
    }
