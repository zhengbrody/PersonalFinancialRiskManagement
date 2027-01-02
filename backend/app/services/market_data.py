"""Backend-side market data orchestrator.

Wraps the existing ``CachedDataProvider`` (file-cached yfinance) so the
FastAPI layer never reaches the network directly. Two public helpers:

* ``get_latest_prices(tickers)`` — last available close per ticker.
  Used by the public ``GET /api/v1/market/prices`` endpoint.

* ``get_price_history(tickers, days)`` — full price DataFrame for a
  trailing window. Used internally by ``/api/v1/risk/score_from_active``
  to compute both ``market_value`` and the returns matrix in one shot.

When Massive is configured, daily history is attempted there first because it
is the registry's primary price/OHLC source. yfinance stays as the free
fallback and still backs local tests through the optional ``cache_provider``
hook. Both paths cache aggressively, so the second user to ask for SPY's price
within the TTL pays no network cost.

**Adjustment basis.** Massive adjusts closes for splits only; yfinance's
default also adjusts for dividends. Their returns are different things (price
return, total return), so one frame uses one basis: as soon as Massive serves
any ticker, yfinance fills the rest with split-adjusted closes too. The basis
actually used is reported per ticker in ``provenance["basis"]``. What a holding
is worth always comes from split-adjusted closes (``get_latest_prices``): an
old dividend-adjusted close is below what the share really traded at.

**Coins.** A dollar pair (``BTC-USD``) is priced by yfinance only: Massive
serves US stocks. Its daily bar covers a UTC day, so only bars before today's
UTC date are asked for, and only its session-dated closes are kept: a coin is
measured on the same days as the stocks, and a weekend move shows up in the
next session's close-to-close change.

This module is the only place that talks to ``data_provider``
internals; routes and schemas don't import yfinance / pandas
directly. That keeps the seam between "external market data" and
"app business logic" sharp.
"""

from __future__ import annotations

import logging
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterable, NamedTuple, Optional

import pandas as pd

from libs.mindmarket_core.crypto_assets import trades_every_day
from libs.mindmarket_core.market_calendar import (
    close_is_final,
    exchange_time,
    last_completed_session,
    previous_session,
    session_rows,
)

from .coalescing_cache import CoalescingCache

_logger = logging.getLogger(__name__)

# Intraday quote cache: the daily-close path is 24h-file-cached (right for the
# risk math, stale for a live quote). For the /market/prices DISPLAY price we
# overlay a ~15-min-delayed intraday last price from free yfinance, with a tiny
# in-process TTL so a volatile-session refresh storm doesn't get us rate-limited.
_QUOTE_TTL_SECONDS = 90
# How long a request waits for a download another one started. The close is
# there to fall back on.
_QUOTE_WAIT_SECONDS = 8.0
# Nothing stands in for a missing history, so wait as long as a slow download.
_HISTORY_WAIT_SECONDS = 30.0


SPLIT_ADJUSTED_PRICE = "split_adjusted_price"
ADJUSTED_CLOSE = "adjusted_close"


class Quote(NamedTuple):
    price: float
    as_of: str  # the trade's date on the exchange's calendar
    time: Optional[datetime]  # None when the feed did not say which zone it is in


# A page with several cards asks for the same tickers at once; portfolios overlap.
_quotes: CoalescingCache[Quote] = CoalescingCache(
    "intraday_quotes", ttl=_QUOTE_TTL_SECONDS, wait=_QUOTE_WAIT_SECONDS
)


# ``data_provider`` caches daily files; this only keeps simultaneous requests
# from downloading, and writing, the same one. Its counters include file reads.
_histories: CoalescingCache[Optional[pd.DataFrame]] = CoalescingCache(
    "daily_history", ttl=0, wait=_HISTORY_WAIT_SECONDS
)
# A file kept for a day can be from the evening before a close was published.
# One that lacks it is downloaded again after this long, whatever comes back.
_LATE_CLOSE_RETRY = timedelta(minutes=30)
_late_closes: CoalescingCache[bool] = CoalescingCache(
    "late_close", ttl=_LATE_CLOSE_RETRY.total_seconds(), wait=_HISTORY_WAIT_SECONDS
)


def reset_quote_cache() -> None:
    """Test hook."""
    _quotes.reset()
    _late_closes.reset()


def _last_quote(series: pd.Series) -> Optional[Quote]:
    trades = series.dropna()
    if trades.empty:
        return None
    stamp = pd.Timestamp(trades.index[-1])
    at = None if stamp.tzinfo is None else stamp.to_pydatetime()
    day = stamp.date() if at is None else exchange_time(at).date()
    return Quote(float(trades.iloc[-1]), day.isoformat(), at)


def _intraday_quotes(tickers: list[str]) -> dict[str, Quote]:
    """Best-effort last regular-hours trade per ticker, with its time.

    A ticker without one (off-hours, rate limit, delisted, or not in time) is not
    in the answer, and callers use its daily close. Kept ~90s per ticker."""
    return _quotes.get_many(tickers, _download_quotes)


def _download_quotes(tickers: list[str]) -> dict[str, Quote]:
    """One batched 1-minute download."""
    import yfinance as yf

    from . import metrics

    try:
        raw = yf.download(
            tickers,
            period="1d",
            interval="1m",
            progress=False,
            threads=True,
            auto_adjust=False,
        )
    except Exception:
        metrics.record_provider("yfinance", "error")
        raise
    out: dict[str, Quote] = {}
    if raw is not None and not raw.empty and "Close" in raw.columns:
        close = raw["Close"]
        if isinstance(close, pd.Series):  # single ticker
            close = close.to_frame(tickers[0])
        for col in close.columns:
            quote = _last_quote(close[col])
            if quote is not None:
                out[str(col)] = quote
    metrics.record_provider("yfinance", "ok" if out else "empty")
    return out


# Ticker validation — uppercase letters / digits, a few common punctuation
# chars that show up in real symbols (BRK.B, ^TNX, CL=F, BTC-USD). Anything
# else is almost certainly bad input.
_TICKER_RE = re.compile(r"^[A-Z0-9.\^=\-]{1,20}$")

# Cap per-request work so a buggy client can't ask for 10_000 tickers.
MAX_TICKERS_PER_CALL = 50


# How many yfinance-missing tickers we'll try to backfill from Massive in the
# legacy/test path. Normal production flow is Massive-first, then yfinance
# fallback. Massive Basic is 5 calls/min; each fallback ticker is one history
# call (then cached), so we cap and LOG the overflow rather than silently
# truncating.
_MAX_MASSIVE_FALLBACK = 5


@dataclass(frozen=True)
class LatestPrice:
    """One ticker's most recent observation, and the closes before it."""

    ticker: str
    price: float
    as_of: str  # ISO date YYYY-MM-DD of the bar
    source: str = "massive"  # "massive" | "yfinance" — where ``price`` came from
    # When ``price`` traded. None: it is a daily close, or its time is unknown.
    quote_time: Optional[datetime] = None
    # Recent split-adjusted daily closes, oldest first, as (ISO date, close).
    closes: tuple[tuple[str, float], ...] = ()
    close_source: Optional[str] = None


def massive_fallback_tickers(by_ticker: dict) -> list[str]:
    """Deprecated compatibility helper for the old ``massive_fallback_used``
    field. It now means "Massive-sourced tickers" because Massive is the
    primary source when configured."""
    return sorted(t for t, s in by_ticker.items() if s == "massive")


def yfinance_fallback_tickers(by_ticker: dict) -> list[str]:
    """The tickers served by yfinance because Massive was unavailable, capped,
    or missing that symbol."""
    return sorted(t for t, s in by_ticker.items() if s == "yfinance")


def is_ticker(raw: object) -> bool:
    """Whether a symbol is worth asking a price source for."""
    return bool(_TICKER_RE.match(str(raw or "").strip().upper()))


def _normalise_tickers(tickers: Iterable[str]) -> list[str]:
    """Uppercase, dedupe, validate, sort.

    Sorting makes the underlying cache key stable across callers, and
    dedup keeps a careless ``?tickers=SPY,SPY,SPY`` from triggering
    three network calls under cache miss.
    """
    seen: set[str] = set()
    out: list[str] = []
    for raw in tickers:
        t = str(raw or "").strip().upper()
        if not is_ticker(t):
            raise ValueError(f"Invalid ticker: {raw!r}")
        if t in seen:
            continue
        seen.add(t)
        out.append(t)
    if not out:
        raise ValueError("At least one ticker is required.")
    if len(out) > MAX_TICKERS_PER_CALL:
        raise ValueError(f"Too many tickers ({len(out)}); cap is {MAX_TICKERS_PER_CALL}.")
    out.sort()
    return out


def _build_cache_provider():
    """Lazy import so a notebook can import this module without yfinance."""
    from data_provider import CachedDataProvider

    return CachedDataProvider()


def _fetch_one_history(
    cache_provider, ticker: str, start: str, end: str, data_type: str = "prices"
) -> Optional[pd.DataFrame]:
    """Fetch one ticker's price history through the cache. Returns
    None when yfinance has nothing for the symbol (delisted, typo)."""
    # The file it is cached in: same window, same price basis, same place.
    place = getattr(cache_provider, "cache_dir", id(cache_provider))
    return _histories.get(
        (place, ticker, start, end, data_type),
        lambda: _download_history(cache_provider, ticker, start, end, data_type),
    )


def _download_history(
    cache_provider, ticker: str, start: str, end: str, data_type: str
) -> Optional[pd.DataFrame]:
    from . import metrics

    window = (ticker, start, end, data_type)
    fetched_at = getattr(cache_provider, "fetched_at", None)

    def fetch(**how) -> Optional[pd.DataFrame]:
        return cache_provider.fetch_with_cache(ticker, start, end, data_type=data_type, **how)

    try:
        df = fetch()
        if fetched_at and _lacks_last_close(df, ticker, end, fetched_at(*window)):
            place = (getattr(cache_provider, "cache_dir", None), *window)
            if _late_closes.get(place, lambda: fetch(force_refresh=True) is not None):
                df = fetch()
        metrics.record_provider("yfinance", "ok" if df is not None and not df.empty else "empty")
        return df
    except Exception as exc:
        _logger.warning("market_data.fetch_failed ticker=%s err=%s", ticker, exc)
        metrics.record_provider("yfinance", "error")
        return None


def _lacks_last_close(
    df: Optional[pd.DataFrame], ticker: str, end: str, fetched: Optional[datetime]
) -> bool:
    """The last finished session belongs in this window and is not there, and the
    download is old enough to ask again. A pair's file has a new name every day."""
    if df is None or df.empty or fetched is None or trades_every_day(ticker):
        return False
    now = datetime.now(timezone.utc)
    last = last_completed_session(now)
    return df.index.max().date() < last < date.fromisoformat(end) and (
        now - fetched >= _LATE_CLOSE_RETRY
    )


def _bars_to_series(bars) -> Optional[pd.Series]:
    """Massive ``PriceBar`` list → a date-indexed close Series (best-effort)."""
    pairs = {}
    for b in bars or []:
        try:
            pairs[pd.Timestamp(b.date)] = float(b.close)
        except Exception:  # noqa: BLE001 - skip an unparseable bar, keep the rest
            continue
    if not pairs:
        return None
    return pd.Series(pairs).sort_index()


def _is_rate_limited(res: object) -> bool:
    """True when Massive answered 429. The provider surfaces it as an explicit
    ``massive_rate_limited`` warning and never retries, so the caller decides."""
    return "massive_rate_limited" in (getattr(res, "warnings", None) or [])


def _keep_massive(ticker: str, res: object, frames: dict, src_map: dict) -> None:
    series = _bars_to_series(getattr(res, "data", None))
    if series is not None and not series.empty:
        frames[ticker] = series
        src_map[ticker] = "massive"


def _window(ticker: str, days: int) -> tuple[str, str]:
    """``(start, end)`` of a daily history, ``end`` not included. Today is in it
    once the session is over; a pair's day is a UTC day, so every bar before
    today's UTC date is final and today's is not."""
    now = datetime.now(timezone.utc)
    if trades_every_day(ticker):
        end = now.date()
    else:
        end = exchange_time(now).date()
        if close_is_final(end, now):
            end += timedelta(days=1)
    return (end - timedelta(days=days)).isoformat(), end.isoformat()


def _fill_from_yfinance(
    provider, tickers: list[str], days: int, data_type: str, frames, src_map, meta
) -> None:
    """Fetch ``tickers`` in parallel. A ticker yfinance cannot serve is left as
    it was."""
    if not tickers:
        return
    windows = {t: _window(t, days) for t in tickers}
    fetched_at = getattr(provider, "fetched_at", None)
    with ThreadPoolExecutor(max_workers=min(8, len(tickers))) as pool:
        futures = {
            pool.submit(_fetch_one_history, provider, t, *windows[t], data_type): t for t in tickers
        }
        for fut in as_completed(futures):
            t = futures[fut]
            df = fut.result()
            series = None if df is None or df.empty else _extract_close_series(df)
            if series is not None and trades_every_day(t):
                series = session_rows(series)
            if series is None or series.empty:
                continue
            frames[t] = series
            src_map[t] = "yfinance"
            split_only = data_type != "prices"
            meta["basis"][t] = SPLIT_ADJUSTED_PRICE if split_only else ADJUSTED_CLOSE
            meta["fetched_at"][t] = fetched_at(t, *windows[t], data_type) if fetched_at else None


def _describe_massive(src_map: dict, meta: dict) -> None:
    from .providers import massive_provider as massive

    for t, source in src_map.items():
        if source == "massive":
            meta["basis"][t] = SPLIT_ADJUSTED_PRICE
            meta["fetched_at"][t] = massive.history_fetched_at(t)


def _describe_dates(frames: dict, meta: dict) -> None:
    """Each ticker's last close, and which are more than a session behind."""
    expected = previous_session(last_completed_session(datetime.now(timezone.utc)))
    for t, series in frames.items():
        last = pd.Timestamp(series.index[-1]).date()
        meta["as_of"][t] = last.isoformat()
        if last < expected:
            meta["stale"][t] = f"last price is from {last.isoformat()}"


def _massive_fallback(missing: list[str], days: int, frames: dict, src_map: dict) -> None:
    """Backfill yfinance-missing tickers from Massive (fallback only). Mutates
    ``frames``/``src_map`` in place. Fail-soft: a dead Massive just leaves the
    ticker missing. Capped at ``_MAX_MASSIVE_FALLBACK`` calls; overflow logged."""
    try:
        from .providers import massive_provider as massive
    except Exception:  # noqa: BLE001 - provider import must never break pricing
        return
    if not missing or not massive.is_configured():
        return
    if len(missing) > _MAX_MASSIVE_FALLBACK:
        _logger.warning(
            "market_data.massive_fallback_capped requested=%d cap=%d dropped=%s",
            len(missing),
            _MAX_MASSIVE_FALLBACK,
            missing[_MAX_MASSIVE_FALLBACK:],
        )
    for t in missing[:_MAX_MASSIVE_FALLBACK]:
        try:
            res = massive.get_daily_history(t, days=days)
        except Exception as exc:  # noqa: BLE001 - provider should fail-soft; double-guard anyway
            _logger.warning(
                "market_data.massive_fallback_error ticker=%s err=%s", t, type(exc).__name__
            )
            continue
        _keep_massive(t, res, frames, src_map)
        if _is_rate_limited(res):
            _logger.warning("market_data.massive_fallback_budget_exhausted")
            return


def _massive_max_days() -> float:
    """Longest window Massive can serve in full. Unknown (provider import
    failed) is treated as unlimited, which keeps the historic Massive-first
    ordering -- and with no provider, Massive is skipped anyway."""
    try:
        from .providers import massive_provider as massive
    except Exception:  # noqa: BLE001 - provider import must never break pricing
        return float("inf")
    return getattr(massive, "_MAX_HISTORY_DAYS", float("inf"))


def _massive_primary(tickers: list[str], days: int, frames: dict, src_map: dict) -> None:
    """Populate ``frames`` from Massive first. Fail-soft per ticker; yfinance
    fills whatever remains missing. This is the production path when
    ``MASSIVE_API_KEY`` is configured and no explicit test cache provider is
    supplied."""
    try:
        from .providers import massive_provider as massive
    except Exception:  # noqa: BLE001 - provider import must never break pricing
        return
    if not tickers or not massive.is_configured():
        return
    # Free Basic is ~5 calls/min. A cache hit costs nothing, so we do NOT cap the
    # ticker count -- we stop at the first 429, because every call after the
    # budget is gone is a wasted round-trip that also starves the other Massive
    # consumers in that minute (the admin live check, /market/prices). Before
    # this, the ONLY cap lived in _massive_fallback, which the production branch
    # never reaches, so a 26-holding book fired 26 serial calls.
    for t in tickers:
        try:
            res = massive.get_daily_history(t, days=days)
        except Exception as exc:  # noqa: BLE001 - provider should fail-soft; double-guard anyway
            _logger.warning(
                "market_data.massive_primary_error ticker=%s err=%s", t, type(exc).__name__
            )
            continue
        _keep_massive(t, res, frames, src_map)
        if _is_rate_limited(res):
            _logger.warning(
                "market_data.massive_primary_budget_exhausted served=%d remaining=%d",
                len(frames),
                len(tickers) - len(frames),
            )
            return


def get_price_history(
    tickers: Iterable[str],
    *,
    days: int = 365,
    cache_provider=None,
    provenance: Optional[dict] = None,
    total_return: bool = True,
) -> pd.DataFrame:
    """Return a date-indexed DataFrame of adjusted close, one column
    per ticker, with no price filled in.

    Massive is attempted first when configured; yfinance fills whatever remains
    missing. Windows longer than Massive can serve (~2y) are the exception:
    yfinance goes first and Massive only backfills, so a long request is never
    silently truncated.

    ``total_return=False`` asks for split-adjusted closes: what a share traded
    at, which is what a holding is worth. Dividends are in the default basis
    only when yfinance serves every ticker (see the module docstring).

    Pass a ``provenance`` dict to receive, per ticker, ``by_ticker`` (source),
    ``basis``, ``as_of``, ``fetched_at`` and ``stale`` (a reason, only when
    behind), plus the ``missing`` list. We do NOT raise on partial coverage —
    most risk-engine math handles missing columns.
    """
    tk = _normalise_tickers(tickers)
    days = max(days, 30)

    frames: dict[str, pd.Series] = {}
    src_map: dict[str, str] = {}

    # Production: configured Massive is the primary OHLC source. Tests and
    # callers that pass an explicit cache_provider keep the old deterministic
    # yfinance-first path so provider tests stay hermetic.
    #
    # Massive serves at most ``_massive_max_days()`` of daily bars and silently
    # TRUNCATES longer requests. yfinance only runs for tickers Massive left
    # missing, so letting Massive go first on a long window handed every caller
    # ~2 years no matter what it asked for (the historical replay lost every
    # episode before ~2024). Long windows therefore go to yfinance first; Massive
    # only backfills what yfinance could not serve (a short series beats none,
    # and provenance still says "massive" for those).
    long_window = days > _massive_max_days()
    stocks = [t for t in tk if not trades_every_day(t)]
    if cache_provider is None and not long_window:
        _massive_primary(stocks, days, frames, src_map)

    from data_provider import SPLIT_ADJUSTED

    meta: dict[str, dict] = {"basis": {}, "fetched_at": {}, "as_of": {}, "stale": {}}
    provider = cache_provider or _build_cache_provider()
    asked_split_only = not total_return or bool(frames)
    _fill_from_yfinance(
        provider,
        [t for t in tk if t not in frames],
        days,
        SPLIT_ADJUSTED if asked_split_only else "prices",
        frames,
        src_map,
        meta,
    )

    # Legacy/test path: if a test cache provider produced gaps and Massive is
    # configured, preserve the old backfill behaviour.
    missing = [t for t in stocks if t not in frames]
    if cache_provider is not None:
        _massive_fallback(missing, days, frames, src_map)
    elif long_window:
        _massive_primary(missing, days, frames, src_map)
    if not asked_split_only and "massive" in src_map.values():
        # A late backfill brought in split-only prices: match the rest to it.
        _fill_from_yfinance(
            provider,
            [t for t, source in src_map.items() if source == "yfinance"],
            days,
            SPLIT_ADJUSTED,
            frames,
            src_map,
            meta,
        )
    if provenance is not None:
        _describe_massive(src_map, meta)
        _describe_dates(frames, meta)
        provenance.update(meta)
        provenance["by_ticker"] = src_map
        provenance["missing"] = [t for t in tk if t not in frames]

    if not frames:
        return pd.DataFrame()
    return pd.DataFrame(frames).sort_index()


def _extract_close_series(df: pd.DataFrame) -> Optional[pd.Series]:
    """Pull the adjusted-close Series out of whatever shape yfinance
    handed back.

    Three shapes seen in the wild (yfinance keeps changing this):
      1. Single-index columns: ``Close``, ``High``, ``Low``, ``Open``.
         → ``df["Close"]`` returns a Series. Easy path.
      2. **MultiIndex columns** (current default for yf 0.2.x even on a
         single-ticker download): ``('Close', 'AA')``, ``('High', 'AA')``.
         → ``df["Close"]`` returns a DataFrame with one sub-column,
         NOT a Series; we extract that sub-column.
      3. Single unnamed column (very old or already-flattened cache
         entries): take the first column.
    """
    cols = df.columns
    # Path 1 or 2 — top-level "Close" present.
    if "Close" in cols:
        close = df["Close"]
        if isinstance(close, pd.DataFrame):
            # MultiIndex: ('Close', '<ticker>'). The sub-DataFrame has
            # exactly one column; collapse to that Series.
            if close.shape[1] == 0:
                return None
            return close.iloc[:, 0].dropna()
        return close.dropna()
    # Path 3 — pre-flattened.
    if df.shape[1] > 0:
        return df.iloc[:, 0].dropna()
    return None


_CLOSES_KEPT = 25


def get_latest_prices(
    tickers: Iterable[str],
    *,
    days: int = 30,
    cache_provider=None,
    provenance: Optional[dict] = None,
    intraday: bool = True,
) -> list[LatestPrice]:
    """Return each ticker's most recent price and the closes behind it.

    ``price`` is the last regular-hours trade (free yfinance, ~15 min delayed)
    when it is from a later day than the last finished close, else that close,
    so this never fails for a missing quote. With ``intraday=False`` it is always
    that close, and no minute prices are downloaded. Risk math still uses daily
    closes via ``get_price_history``.

    ``days`` is how far back a last close is looked for: a ticker silent for
    longer is absent. ``closes`` are the last few, split-adjusted from either
    source. ``source`` names whoever
    supplied ``price``; ``close_source`` whoever supplied the closes. Pass
    ``provenance`` to also receive the per-ticker summary.
    """
    inner_prov: dict = {}
    frame = get_price_history(
        tickers,
        days=days,
        cache_provider=cache_provider,
        provenance=inner_prov,
        total_return=False,
    )
    src_by_ticker: dict = inner_prov.get("by_ticker", {})
    if provenance is not None:
        provenance.update(inner_prov)  # carries by_ticker + missing
    if frame.empty:
        return []

    quotes = _intraday_quotes([str(t) for t in frame.columns]) if intraday else {}

    out: list[LatestPrice] = []
    for ticker in frame.columns:
        tk = str(ticker)
        source = src_by_ticker.get(tk, "yfinance")
        series = frame[ticker].dropna().iloc[-_CLOSES_KEPT:]
        closes = tuple((_iso(day), float(value)) for day, value in series.items())
        fresh = quotes.get(tk)
        if fresh is not None and (not closes or fresh.as_of > closes[-1][0]):
            price, as_of, quote_time, priced_by = *fresh, "yfinance"
        elif closes:
            (as_of, price), quote_time, priced_by = closes[-1], None, source
        else:
            continue
        out.append(
            LatestPrice(
                ticker=tk,
                price=price,
                as_of=as_of,
                source=priced_by,
                quote_time=quote_time,
                closes=closes,
                close_source=source,
            )
        )
    return out


def _iso(day) -> str:
    stamp = pd.Timestamp(day)
    return date(stamp.year, stamp.month, stamp.day).isoformat()
