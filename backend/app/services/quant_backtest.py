"""Quant Lab backtesting service.

Resolves the caller's active portfolio, dispatches to the right
``backtest_engine`` strategy, and projects the heavy ``BacktestResult``
dataclass down to the JSON-safe ``BacktestResponse`` shape.

All the math is reused from ``backtest_engine`` — this module is the thin
adapter that:

  1. loads the active holdings (token-scoped, RLS-applied),
  2. derives market-value weights for the ``static`` strategy,
  3. computes the ISO date window from a pinnable ``today``,
  4. calls the engine, and
  5. serialises pandas Series → ``[{date, value}, ...]`` (NaN/Inf dropped).

Error codes mirror ``risk.py``:
  * 422 ``no_active_portfolio``  — signed-in but no holdings,
  * 422 ``no_priced_holdings``   — nothing but options, or static: couldn't
    price any ticker,
  * 422 ``no_market_data``       — static: market-data fetch returned empty,
  * 422 ``not_enough_history``   — too few days on which every holding has a price,
  * 422 ``not_enough_holdings``  — momentum: fewer holdings than it picks,
  * 500 ``server_error``         — download / engine blew up (text never leaked).
"""

from __future__ import annotations

import logging
import math
from datetime import date, timedelta
from typing import TYPE_CHECKING, Optional

from ..core.responses import APIError, server_error
from ._common import has_own_price, is_option_holding

if TYPE_CHECKING:  # pragma: no cover - typing only
    import pandas as pd

    from backtest_engine import SharedWindow

    from ..core.deps_auth import AuthedUser

_log = logging.getLogger(__name__)


# ── small finite guard (mirrors risk.py's _finite) ─────────────────────
def _finite(v) -> Optional[float]:
    """Coerce to a finite float or ``None`` (drops NaN/Inf/non-numeric)."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _series_to_points(series) -> list[dict]:
    """Project a pandas Series indexed by a DatetimeIndex into a list of
    ``{date, value}`` dicts. The index is ISO-formatted (``YYYY-MM-DD``),
    values are floated, and any NaN/Inf point is dropped."""
    if series is None:
        return []
    points: list[dict] = []
    for idx, val in series.items():
        v = _finite(val)
        if v is None:
            continue
        # idx is a pd.Timestamp; .date() → datetime.date → ISO string.
        try:
            iso = idx.date().isoformat()
        except AttributeError:
            iso = str(idx)
        points.append({"date": iso, "value": v})
    return points


def _resolve_active_holdings(user: "AuthedUser") -> dict:
    """Load the caller's active holdings, token-scoped. Raises the shared
    422 ``no_active_portfolio`` when the user has none — same contract as
    ``risk.py``'s ``_resolve_active_or_raise``."""
    try:
        from libs.auth.active_portfolio import get_active_holdings
    except Exception as exc:  # pragma: no cover - import guard
        raise server_error("active_portfolio module unavailable.", reason=str(exc)) from exc

    try:
        holdings = get_active_holdings(access_token=user.access_token)
    except TypeError:
        raise server_error(
            "active_portfolio.get_active_holdings does not accept "
            "access_token yet. Update libs/auth/active_portfolio.py."
        ) from None
    except Exception as exc:
        raise server_error("Could not load active portfolio.", reason=type(exc).__name__) from exc

    holdings = holdings or {}
    if not holdings:
        raise APIError(
            status=422,
            code="no_active_portfolio",
            message="No active portfolio. Create one before backtesting.",
        )
    return holdings


def _static_weights(holdings: dict, tickers: list[str]) -> dict[str, float]:
    """Derive market-value weights for the ``static`` strategy from the
    latest close of each ticker (shares × last_close, normalised to sum=1).

    Mirrors ``risk.py``'s ``_compute_weights`` pattern: tickers the
    market-data layer can't resolve are dropped; raises 422 codes when
    nothing is usable.
    """
    # Pull just enough history to read a current price per ticker. The
    # same file-backed cache underpins /risk/* and /market/prices.
    from . import market_data

    try:
        # ~5 trading days of buffer so a holiday/weekend doesn't yield an
        # empty frame; we only need the most-recent close.
        price_frame = market_data.get_price_history(tickers, days=10)
    except Exception as exc:
        raise server_error("Market data fetch failed.", reason=type(exc).__name__) from exc

    if price_frame.empty:
        raise APIError(
            status=422,
            code="no_market_data",
            message="Could not fetch prices for any holding.",
            details={"tickers": tickers},
        )

    mvs: dict[str, float] = {}
    for tk in tickers:
        if tk not in price_frame.columns:
            continue
        closes = price_frame[tk].dropna()
        if closes.empty:
            continue
        last_close = float(closes.iloc[-1])
        h = holdings.get(tk, {}) or {}
        shares = float(h.get("shares") or 0.0)
        if shares <= 0 or last_close <= 0:
            continue
        mvs[tk] = shares * last_close

    total = sum(mvs.values())
    if total <= 0:
        raise APIError(
            status=422,
            code="no_priced_holdings",
            message="Could not price any holding (shares=0 or no quote).",
        )
    return {tk: v / total for tk, v in mvs.items()}


def _names(tickers: list[str]) -> str:
    return " and ".join([", ".join(tickers[:-1]), tickers[-1]] if tickers[1:] else tickers)


def _day(when: "pd.Timestamp") -> str:
    return f"{when:%b} {when.day}, {when.year}"


def window_notes(window: "SharedWindow") -> list[str]:
    """Why the replayed period is not the one that was asked for, in plain words."""
    notes = []
    if window.start_limited_by:
        whose = f"{_names(window.start_limited_by)}'s prices begin"
        if window.ranking_days:
            notes.append(
                f"Starts on {_day(window.start)}. Momentum ranks holdings on their previous "
                f"{window.ranking_days} trading days, and {whose} on {_day(window.prices_begin)}."
            )
        else:
            notes.append(f"Starts on {_day(window.start)}, when {whose}.")
    if window.end_limited_by:
        has = "have" if window.end_limited_by[1:] else "has"
        notes.append(
            f"Ends on {_day(window.end)}, the last day {_names(window.end_limited_by)} "
            f"{has} a price."
        )
    if window.days_left_out:
        one = window.days_left_out == 1
        notes.append(
            f"{window.days_left_out} trading {'day is' if one else 'days are'} skipped because "
            f"a price was missing. The total includes the change across {'it' if one else 'them'}; "
            "figures built from daily moves, such as volatility, do not."
        )
    return notes


def unused_holdings(holdings: dict, tickers: list[str], used) -> list[str]:
    """Owned tickers the figures do not cover. A row with no shares owns nothing."""
    return [t for t in tickers if t not in used and (holdings[t] or {}).get("shares")]


def left_out_notes(holdings: dict, tickers: list[str], used) -> list[str]:
    """Which holdings the replay does not cover: priced ones without usable
    prices, coins we do not support, and options."""
    notes = []
    unpriced = unused_holdings(holdings, tickers, used)
    if unpriced:
        many = bool(unpriced[1:])
        notes.append(
            f"{_names(unpriced)} {'are' if many else 'is'} left out because "
            f"{'they have' if many else 'it has'} no usable prices here. The other holdings "
            f"fill {'their' if many else 'its'} place."
        )
    coins = sorted(
        k
        for k, h in holdings.items()
        if not has_own_price(k, h) and not is_option_holding(h) and (h or {}).get("shares")
    )
    if coins:
        many = bool(coins[1:])
        notes.append(
            f"{_names(coins)} {'are' if many else 'is'} left out: "
            f"{'these coins are' if many else 'this coin is'} not supported yet."
        )
    if any(is_option_holding(h) for h in holdings.values()):
        notes.append("Your options are left out.")
    return notes


def too_short(window: "SharedWindow") -> str:
    """Why there is too little shared history to show any number."""
    from backtest_engine import MIN_RETURNS

    reasons = []
    if window.start_limited_by:
        reasons.append(
            f"{_names(window.start_limited_by)}'s prices begin on {_day(window.prices_begin)}."
        )
    if window.end_limited_by:
        reasons.append(
            f"{_names(window.end_limited_by)}'s prices stop on {_day(window.prices_stop)}."
        )
    if window.ranking_days:
        reasons.append(
            f"Momentum uses the first {window.ranking_days} trading days to rank holdings."
        )
    days = f"{window.returns} trading {'day' if window.returns == 1 else 'days'}"
    return " ".join(
        [*reasons, f"That leaves {days} to measure, and at least {MIN_RETURNS} are needed."]
        if reasons
        else [f"Only {days} can be measured, and at least {MIN_RETURNS} are needed."]
    )


def run_active_backtest(
    user: "AuthedUser",
    *,
    strategy: str,
    years: int,
    rebalance_freq: str,
    benchmark: str,
    lookback: int,
    top_n: int,
    today: Optional[date] = None,
) -> dict:
    """Backtest the caller's active portfolio and return a
    ``BacktestResponse``-shaped dict (ready for ``ok(...)``).

    ``today`` is injectable so tests can pin the date window
    deterministically; production callers leave it ``None`` →
    ``date.today()``.
    """
    today = today or date.today()
    end_date = today.isoformat()
    # 365-day calendar years is fine — the engine snaps to trading days.
    start_date = (today - timedelta(days=365 * years)).isoformat()

    holdings = _resolve_active_holdings(user)
    # An option has no history to replay as a share, and would end the window
    # at its own listing. A coin we do not support is never priced as a stock.
    tickers = sorted(k for k, h in holdings.items() if has_own_price(k, h))
    if not tickers:
        raise APIError(
            status=422,
            code="no_priced_holdings",
            message="No holding has a share price history to replay. Options and unsupported coins are left out.",
        )

    # Lazy import: keeps the heavy numpy/yfinance import off the hot path
    # of unrelated endpoints, and lets tests monkeypatch _download_prices.
    try:
        import backtest_engine
    except Exception as exc:  # pragma: no cover - import guard
        raise server_error("backtest engine unavailable.", reason=str(exc)) from exc

    window = {
        "start_date": start_date,
        "end_date": end_date,
        "rebalance_freq": rebalance_freq,
        "benchmark": benchmark,
        "initial_capital": 1.0,  # the curve is the growth of $1
    }
    try:
        if strategy == "equal_weight":
            result = backtest_engine.run_equal_weight_backtest(tickers, **window)
        elif strategy == "momentum":
            result = backtest_engine.run_momentum_backtest(
                tickers, lookback=lookback, top_n=top_n, **window
            )
        elif strategy == "static":
            result = backtest_engine.run_backtest(_static_weights(holdings, tickers), **window)
        else:  # pragma: no cover - schema already constrains the literal
            raise APIError(
                status=422,
                code="unprocessable",
                message=f"Unknown strategy {strategy!r}.",
            )
    except APIError:
        # Our own typed 422s (no_priced_holdings / no_market_data, etc.)
        # must pass through unchanged — only engine/IO failures become 500.
        raise
    except backtest_engine.NotEnoughHistory as exc:
        raise APIError(
            status=422,
            code="not_enough_history",
            message=too_short(exc.window),
            details={"limited_by": exc.window.start_limited_by or exc.window.end_limited_by},
        ) from exc
    except backtest_engine.NotEnoughHoldings as exc:
        raise APIError(
            status=422,
            code="not_enough_holdings",
            message=(
                f"Momentum picks the {exc.top_n} strongest holdings, and this portfolio has "
                f"{exc.available} with prices."
            ),
        ) from exc
    except Exception as exc:
        # Download failure or engine math blow-up — a 500 with the exception
        # TYPE only (never the raw message, which may leak ticker/path detail).
        raise server_error("Backtest failed.", reason=type(exc).__name__) from exc

    notes = window_notes(result.window) + left_out_notes(holdings, tickers, result.tickers)
    return _serialize_result(result, strategy=strategy, benchmark=benchmark, notes=notes)


def _serialize_result(result, *, strategy: str, benchmark: str, notes: list[str]) -> dict:
    """Project a ``backtest_engine.BacktestResult`` into the
    ``BacktestResponse`` wire shape (plain dict)."""
    stats = {
        "total_return": _finite(result.total_return),
        "annual_return": _finite(result.annual_return),
        "annual_volatility": _finite(result.annual_volatility),
        "sharpe_ratio": _finite(result.sharpe_ratio),
        "sortino_ratio": _finite(result.sortino_ratio),
        "calmar_ratio": _finite(result.calmar_ratio),
        "max_drawdown": _finite(result.max_drawdown),
        "win_rate": _finite(result.win_rate),
        "alpha": _finite(result.alpha),
        "beta": _finite(result.beta),
    }
    equity_curve = _series_to_points(result.equity_curve)
    return {
        "strategy": strategy,
        # Prefer the engine's actual curve boundaries (snapped to trading
        # days); fall back to the requested window if absent.
        "start_date": result.start_date,
        "end_date": result.end_date,
        "benchmark": benchmark,
        "stats": stats,
        "equity_curve": equity_curve,
        "drawdown_series": _series_to_points(result.drawdown_series),
        "benchmark_total_return": _finite(result.benchmark_total_return),
        "start_limited_by": result.window.start_limited_by,
        "notes": notes,
        # Provenance: the curve's last trading day + daily observations used.
        "as_of": result.end_date,
        "observations": len(equity_curve),
    }
