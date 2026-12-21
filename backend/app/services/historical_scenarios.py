"""Historical scenario replay: TODAY's stocks and funds, at today's weights,
placed at the start of real market crises and held.

It is a what-if, not the account's own past: the holdings, their weights and
the dates were never combined like this. For each episode we use the holdings'
real closes and report the return, the deepest drawdown, the S&P 500 between
the same two dates, and how long the way back took.

* A holding without prices at both ends of an episode is named in ``missing``
  and the others are scaled up to fill its place (no stand-ins are used).
* ``coverage`` is the replayed share of the stocks and funds held today. It is
  ``None`` while any of them has no current price: the total is then unknown.
* Cash, the margin loan and options are not in it.
* No price is filled in. A day counts only when every replayed holding traded.

All deterministic + free (the shared price cache). Raises the shared 422/500
envelope codes for the no-portfolio / no-data cases.
"""

from __future__ import annotations

import math
from typing import Optional

import pandas as pd

from libs.mindmarket_core.crypto_assets import is_crypto_pair
from libs.mindmarket_core.market_calendar import (
    is_session,
    missed_sessions,
    sessions_after,
    spans,
)

from ..core.responses import APIError, server_error
from ._common import has_own_price, is_option_holding
from .quant_backtest import _resolve_active_holdings

# (label, start, end). Dates bracket the peak→trough of each crisis.
_EPISODES: list[tuple[str, str, str]] = [
    ("COVID-19 crash", "2020-02-19", "2020-03-23"),
    ("2022 bear market", "2022-01-03", "2022-10-12"),
    ("2018 Q4 selloff", "2018-09-20", "2018-12-24"),
    ("Global Financial Crisis", "2007-10-09", "2009-03-09"),
]

_BENCH = "SPY"
# Headroom before the oldest episode's start. The fetch window is derived from
# today (see _history_days): a fixed constant decays -- 6800 days only reached
# back to 2008-03 by late 2026, so the GFC window silently replayed from March
# 2008 instead of its 2007-10-09 peak.
_HISTORY_HEADROOM_DAYS = 30
# How long one holding may pause inside an episode, and how old a "current"
# price may be.
_TOLERANCE = pd.Timedelta(days=7)
# The way back is followed across a few missing days. Over a longer silence the
# holdings may have recovered and fallen again unseen.
_MAX_SILENT_SESSIONS = 5
_ROUNDING = 1e-9  # a weighted sum can land a hair under the level it started at


def _history_days(today=None) -> int:
    """Calendar days from the oldest episode start (minus headroom) to today."""
    from datetime import date

    today = today or date.today()
    oldest = min(date.fromisoformat(start) for _, start, _ in _EPISODES)
    return (today - oldest).days + _HISTORY_HEADROOM_DAYS


def _finite(v) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _mv_weights(holdings: dict, price_frame) -> tuple[dict[str, float], list[str]]:
    """``(weights, unpriced)``: today's market-value weights of the stocks and
    funds with a current price, and the names of those without one."""
    newest = price_frame.index[-1]
    mvs: dict[str, float] = {}
    unpriced: list[str] = []
    for tk, holding in sorted(holdings.items()):
        shares = _finite((holding or {}).get("shares"))
        if shares == 0:
            continue
        closes = price_frame[tk].dropna() if tk in price_frame.columns else pd.Series(dtype=float)
        current = not closes.empty and closes.index[-1] >= newest - _TOLERANCE
        if shares is None or shares < 0 or not current or closes.iloc[-1] <= 0:
            unpriced.append(tk)
        else:
            mvs[tk] = shares * float(closes.iloc[-1])
    total = sum(mvs.values())
    if total <= 0:
        raise APIError(
            status=422,
            code="no_priced_holdings",
            message="Could not price any holding (shares=0 or no quote).",
        )
    return {tk: v / total for tk, v in mvs.items()}, unpriced


def _episode(price_frame, weights: dict[str, float], start: str, end: str) -> Optional[dict]:
    """Replay one episode. ``None`` when the price history does not span it or
    no holding traded through it."""
    win = price_frame.loc[start:end]
    if len(win) < 2 or not spans(win.index, start, end):
        return None  # never report part of an episode under its label

    replayed = [t for t in weights if t in win.columns and _traded_through(win[t])]
    share = sum(weights[t] for t in replayed)
    if share <= 0:
        return None

    levels = _levels(price_frame[replayed].loc[start:], {t: weights[t] / share for t in replayed})
    inside = levels.loc[:end]
    market = None
    if _BENCH in win.columns:
        market = float(win[_BENCH].iloc[-1] / win[_BENCH].iloc[0] - 1.0)
    return {
        "portfolio_return": _finite(inside.iloc[-1] - 1.0),
        "market_return": _finite(market),
        "max_drawdown": _finite((inside / inside.cummax() - 1.0).min()),
        "coverage": _finite(share),
        "missing": sorted(set(weights) - set(replayed)),
        **_recovery(levels, end),
    }


def _traded_through(prices: pd.Series) -> bool:
    """A price at both ends, and no pause longer than a week in between."""
    if pd.isna(prices.iloc[0]) or pd.isna(prices.iloc[-1]):
        return False
    days = prices.dropna().index
    return bool((days[1:] - days[:-1]).max() <= _TOLERANCE)


def _levels(prices: pd.DataFrame, weights: dict[str, float]) -> pd.Series:
    """Value of the replayed holdings, 1.0 on the first day, on the days all of
    them have a price."""
    known = prices.dropna()
    return (known / known.iloc[0]).mul(pd.Series(weights)).sum(axis=1)


def _recovery(levels: pd.Series, end: str) -> dict:
    """The way back to the starting level after the lowest point INSIDE the
    episode, in trading days from its first day. A later, unrelated fall does
    not undo a recovery that already happened."""
    inside = levels.loc[:end]
    answer = {"recovery_days": None, "recovery_as_of": None, "recovery_note": None}
    if inside.min() >= 1.0 - _ROUNDING:
        return {**answer, "recovery_status": "did_not_fall"}
    after = levels.loc[inside.idxmin() :]
    regained = after[after >= 1.0 - _ROUNDING]
    back = None if regained.empty else regained.index[0]
    followed = after if back is None else after.loc[:back]
    silent = missed_sessions(followed.index)
    if (silent > _MAX_SILENT_SESSIONS).any():
        before = followed.index[int((silent > _MAX_SILENT_SESSIONS).argmax())]
        note = (
            f"There are no prices for {silent.max()} trading days after {before:%Y-%m-%d}, "
            "so a recovery in that time would not be seen."
        )
        return {**answer, "recovery_status": "unknown", "recovery_note": note}
    seen = back if back is not None else levels.index[-1]
    answer["recovery_as_of"] = f"{seen:%Y-%m-%d}"
    if back is None:
        return {**answer, "recovery_status": "not_recovered"}
    days = sessions_after(levels.index[0].date(), back.date())
    return {**answer, "recovery_status": "recovered", "recovery_days": days}


def run_historical_scenarios(user) -> dict:
    """Replay all episodes on the caller's active portfolio."""
    everything = _resolve_active_holdings(user)
    options = sorted(k for k, h in everything.items() if is_option_holding(h))
    holdings = {str(k).upper(): h for k, h in everything.items() if k not in options}

    from . import market_data

    prov: dict = {}
    try:
        priced = {t for t, h in holdings.items() if has_own_price(t, h)}
        price_frame = market_data.get_price_history(
            sorted({*priced, _BENCH}), days=_history_days(), provenance=prov
        )
    except Exception as exc:
        raise server_error("Market data fetch failed.", reason=type(exc).__name__) from exc
    if not price_frame.empty:
        # A pair that also trades at weekends is compared on stock-market days.
        price_frame = price_frame[[is_session(day.date()) for day in price_frame.index]]
    if price_frame.empty:
        raise APIError(status=422, code="no_market_data", message="Could not fetch prices.")

    weights, unpriced = _mv_weights(holdings, price_frame)

    scenarios = []
    for label, start, end in _EPISODES:
        try:
            episode = _episode(price_frame, weights, start, end)
        except Exception:  # noqa: BLE001 - one bad episode shouldn't sink the rest
            episode = None
        if episode is None:
            episode = {"missing": sorted(weights), "recovery_status": "unknown"}
        elif unpriced:
            episode["coverage"] = None  # a share of an unknown total is unknown
        episode["missing"] = sorted({*episode["missing"], *unpriced})
        scenarios.append({"label": label, "start": start, "end": end, **episode})

    return {
        "scenarios": scenarios,
        "unpriced": unpriced,
        "options_excluded": options,
        "notes": _notes(
            scenarios, options, prov.get("basis") or {}, coins=any(map(is_crypto_pair, holdings))
        ),
    }


def _notes(scenarios: list[dict], options: list[str], basis: dict, *, coins: bool) -> list[str]:
    held = "stocks, funds and coins" if coins else "stocks and funds"
    notes = [
        f"This replays the {held} you hold today, at today's weights. It is not "
        "what your account earned at the time.",
        (
            "Cash, any margin loan and your options are left out."
            if options
            else "Cash and any margin loan are left out."
        ),
    ]
    if any(row["missing"] and "portfolio_return" in row for row in scenarios):
        notes.append(
            "A holding without prices in a period is left out of it, and the others are "
            "scaled up to fill its place."
        )
    if basis:
        dividends = all(kind == "adjusted_close" for kind in basis.values())
        notes.append(
            "Dividends are included, for your holdings and for the S&P 500."
            if dividends
            else "These are price changes only: dividends are not included."
        )
    return notes
