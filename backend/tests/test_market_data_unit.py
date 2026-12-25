"""Unit tests for ``backend.app.services.market_data._extract_close_series``.

Locks the yfinance shape-tolerance contract in place. This function
exists because yfinance's column shape changed over versions:

  * Old: single-index columns (``Close``, ``High``…).
  * New (yf 0.2.x): MultiIndex columns (``('Close', 'AA')``, …) even
    on a single-ticker download.

If the unwrap regresses, every multi-ticker ``score_from_active`` and
``report_from_active`` call 500s in production with "If using all
scalar values, you must pass an index" — which is exactly the bug we
hit in Phase 9 staging."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

from backend.app.services.market_data import (
    _extract_close_series,
    get_price_history,
)


def _make_simple_close_df(ticker: str, n: int = 5) -> pd.DataFrame:
    """yfinance "old" shape — single-level columns."""
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    return pd.DataFrame(
        {
            "Close": [100.0 + i for i in range(n)],
            "Open": [99.0 + i for i in range(n)],
            "High": [101.0 + i for i in range(n)],
            "Low": [98.0 + i for i in range(n)],
            "Volume": [1_000_000 + i for i in range(n)],
        },
        index=idx,
    )


def _make_multiindex_close_df(ticker: str, n: int = 5) -> pd.DataFrame:
    """yfinance "new" shape — MultiIndex columns even for one ticker."""
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=n)
    cols = pd.MultiIndex.from_tuples(
        [
            ("Close", ticker),
            ("High", ticker),
            ("Low", ticker),
            ("Open", ticker),
            ("Volume", ticker),
        ]
    )
    return pd.DataFrame(
        [[100.0 + i, 101.0 + i, 98.0 + i, 99.0 + i, 1_000_000 + i] for i in range(n)],
        index=idx,
        columns=cols,
    )


# ── unit: _extract_close_series ──────────────────────────────────


def test_extract_close_handles_single_index_columns():
    df = _make_simple_close_df("AA")
    s = _extract_close_series(df)
    assert isinstance(s, pd.Series)
    assert len(s) == 5
    assert s.iloc[0] == pytest.approx(100.0)


def test_extract_close_handles_multiindex_columns():
    """The yf-0.2.x shape that broke Phase 9 cutover."""
    df = _make_multiindex_close_df("AA")
    s = _extract_close_series(df)
    # Must be a Series (not a DataFrame), or pd.DataFrame({...}) blows
    # up in the caller.
    assert isinstance(s, pd.Series)
    assert len(s) == 5
    assert s.iloc[-1] == pytest.approx(104.0)


def test_extract_close_handles_fallback_first_column():
    """Some pre-flattened cache entries have a single un-named column."""
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=3)
    df = pd.DataFrame({"price": [10.0, 11.0, 12.0]}, index=idx)
    s = _extract_close_series(df)
    assert isinstance(s, pd.Series)
    assert list(s) == [10.0, 11.0, 12.0]


def test_extract_close_returns_none_on_empty_frame():
    s = _extract_close_series(pd.DataFrame())
    assert s is None


# ── integration: get_price_history end-to-end with MultiIndex ────


def test_get_price_history_assembles_dataframe_from_multiindex_inputs(monkeypatch):
    """Reproduces the Phase-9 production bug: multi-ticker request →
    yfinance hands back MultiIndex DataFrames per ticker → the
    extractor must collapse them so the outer DataFrame builds cleanly.
    """

    class _FakeCache:
        def fetch_with_cache(self, ticker, start, end, **kw):
            return _make_multiindex_close_df(ticker)

    frame = get_price_history(["SPY", "AA", "GLD"], days=90, cache_provider=_FakeCache())
    assert isinstance(frame, pd.DataFrame)
    assert sorted(frame.columns) == ["AA", "GLD", "SPY"]
    # Each column carries the same fixture values (1 col per ticker,
    # length 5) so we just check the shape + a sample value.
    assert frame.shape == (5, 3)
    assert frame["SPY"].iloc[0] == pytest.approx(100.0)


def test_get_price_history_prefers_massive_when_configured(monkeypatch):
    """Production path: Massive is the primary OHLC source; yfinance is not
    called when Massive resolves every requested ticker."""
    from backend.app.schemas.providers import PriceBar, ProviderResult
    from backend.app.services import market_data as md
    from backend.app.services.providers import massive_provider as mp

    monkeypatch.setattr(mp, "is_configured", lambda: True)

    def fake_massive_history(ticker, *, days=365):
        return ProviderResult(
            data=[
                PriceBar(date="2026-06-01", close=10.0),
                PriceBar(date="2026-06-02", close=11.0),
            ],
            source="massive",
        )

    class _NoYfinance:
        def fetch_with_cache(self, *a, **k):
            raise AssertionError("yfinance should not be called when Massive has coverage")

    monkeypatch.setattr(mp, "get_daily_history", fake_massive_history)
    monkeypatch.setattr(md, "_build_cache_provider", lambda: _NoYfinance())

    prov: dict = {}
    frame = md.get_price_history(["SPY", "BND"], days=30, provenance=prov)

    assert sorted(frame.columns) == ["BND", "SPY"]
    assert prov["by_ticker"] == {"BND": "massive", "SPY": "massive"}
    assert prov["missing"] == []


def test_get_price_history_falls_back_to_yfinance_when_massive_missing(monkeypatch):
    """If Massive misses or is rate-limited for a ticker, yfinance fills that
    ticker and the provenance marks it as fallback."""
    from backend.app.schemas.providers import PriceBar, ProviderResult
    from backend.app.services import market_data as md
    from backend.app.services.providers import massive_provider as mp

    monkeypatch.setattr(mp, "is_configured", lambda: True)

    def fake_massive_history(ticker, *, days=365):
        if ticker == "SPY":
            return ProviderResult(
                data=[
                    PriceBar(date="2026-06-01", close=100.0),
                    PriceBar(date="2026-06-02", close=101.0),
                ],
                source="massive",
            )
        return ProviderResult(data=None, source="massive", warnings=["no_history"])

    class _FallbackYfinance:
        def fetch_with_cache(self, ticker, start, end, **kw):
            return _make_simple_close_df(ticker, n=2)

    monkeypatch.setattr(mp, "get_daily_history", fake_massive_history)
    monkeypatch.setattr(md, "_build_cache_provider", lambda: _FallbackYfinance())

    prov: dict = {}
    frame = md.get_price_history(["SPY", "BND"], days=30, provenance=prov)

    assert sorted(frame.columns) == ["BND", "SPY"]
    assert prov["by_ticker"] == {"SPY": "massive", "BND": "yfinance"}
    assert md.yfinance_fallback_tickers(prov["by_ticker"]) == ["BND"]


def test_get_price_history_returns_empty_when_no_ticker_resolves(monkeypatch):
    """Cache returns None for every ticker — the route must see
    ``frame.empty`` so it can emit a clean 422 envelope."""

    class _FakeCache:
        def fetch_with_cache(self, ticker, start, end, **kw):
            return None

    frame = get_price_history(["XYZ"], days=30, cache_provider=_FakeCache())
    assert frame.empty


@pytest.mark.parametrize(
    "ticker,hour,end",
    [
        ("AAA", 17, "2026-12-16"),  # noon in New York: today is still trading
        ("AAA", 22, "2026-12-17"),  # 17:00: today's close is in
        ("BTC-USD", 22, "2026-12-16"),  # trades on, so it has no close yet
    ],
)
def test_todays_bar_is_asked_for_once_the_session_is_over(monkeypatch, ticker, hour, end):
    from backend.app.services import market_data as md

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 16, hour, tzinfo=timezone.utc).astimezone(tz)

    asked = []

    class _Cache:
        def fetch_with_cache(self, ticker, start, stop, **kw):
            asked.append((ticker, stop))

    monkeypatch.setattr(md, "datetime", At)
    md.get_price_history([ticker], cache_provider=_Cache())
    assert asked == [(ticker, end)]


# ── intraday overlay for get_latest_prices (the live quote) ─────────


def _latest(monkeypatch, closes, quote):
    from backend.app.services import market_data as md

    frame = pd.DataFrame({"SPY": list(closes.values())}, index=pd.to_datetime(list(closes)))
    monkeypatch.setattr(md, "get_price_history", lambda tickers, **k: frame)
    monkeypatch.setattr(md, "_intraday_quotes", lambda tickers: {"SPY": quote})
    return md.get_latest_prices(["SPY"])[0]


def test_get_latest_prices_overlays_a_later_trade(monkeypatch):
    """A trade after the last finished close wins and keeps its exact time; the
    closes behind it stay available to compare with."""
    from backend.app.services.market_data import Quote

    at = datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)
    closes = {"2026-12-14": 503.0, "2026-12-15": 504.0}
    row = _latest(monkeypatch, closes, Quote(510.5, "2026-12-16", at))
    assert (row.price, row.as_of, row.quote_time) == (510.5, "2026-12-16", at)
    assert row.closes == (("2026-12-14", 503.0), ("2026-12-15", 504.0))


def test_get_latest_prices_keeps_a_finished_close_over_a_trade_of_that_day(monkeypatch):
    from backend.app.services.market_data import Quote

    at = datetime(2026, 12, 15, 20, 59, tzinfo=timezone.utc)
    row = _latest(monkeypatch, {"2026-12-15": 504.0}, Quote(503.2, "2026-12-15", at))
    assert (row.price, row.as_of, row.quote_time) == (504.0, "2026-12-15", None)


def test_a_quote_is_dated_by_the_exchange_not_by_utc():
    """20:30 in New York is already the next day in UTC."""
    from backend.app.services.market_data import _last_quote

    late = pd.Series([1.0, 2.0], index=pd.to_datetime(["2026-07-15 23:00", "2026-07-16 00:30"]))
    quote = _last_quote(late.tz_localize("UTC"))
    assert (quote.price, quote.as_of) == (2.0, "2026-07-15")
    assert quote.time == datetime(2026, 7, 16, 0, 30, tzinfo=timezone.utc)
    assert _last_quote(late).time is None  # no zone: the time cannot be verified


def test_get_latest_prices_falls_back_to_daily_close(monkeypatch):
    """No intraday (off-hours / rate-limited) → the daily close, never empty."""
    from backend.app.services import market_data as md

    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=3)
    frame = pd.DataFrame({"SPY": [500, 501, 502.0]}, index=idx)
    monkeypatch.setattr(md, "get_price_history", lambda tickers, **k: frame)
    monkeypatch.setattr(md, "_intraday_quotes", lambda tickers: {})

    rows = md.get_latest_prices(["SPY"])
    assert rows[0].price == 502.0


def test_intraday_quotes_fail_soft(monkeypatch):
    """A throwing yfinance download → {} (never raises)."""
    from backend.app.services import market_data as md

    md.reset_quote_cache()

    class _Boom:
        def download(self, *a, **k):
            raise RuntimeError("rate limited")

    monkeypatch.setitem(__import__("sys").modules, "yfinance", _Boom())
    assert md._intraday_quotes(["SPY"]) == {}


# ── coins: yfinance only, UTC days, session closes ─────────────────


def _daily(start: str, end: str, freq: str) -> pd.DataFrame:
    days = pd.date_range(start, end, freq=freq)
    return pd.DataFrame({"Close": [100.0 + i for i in range(len(days))]}, index=days)


@pytest.mark.parametrize(
    "days,legacy",
    [(30, False), (2000, False), (30, True)],
    ids=["massive_first", "long_window", "test_cache_backfill"],
)
def test_a_coin_is_never_sent_to_massive(monkeypatch, days, legacy):
    """Whichever path asks Massive, it is asked for the stock only, even when
    yfinance has nothing for the coin either."""
    from backend.app.schemas.providers import ProviderResult
    from backend.app.services import market_data as md
    from backend.app.services.providers import massive_provider as mp

    asked: list[str] = []
    monkeypatch.setattr(mp, "is_configured", lambda: True)
    monkeypatch.setattr(
        mp,
        "get_daily_history",
        lambda t, *, days=365: asked.append(t) or ProviderResult(data=None, source="massive"),
    )

    class _Nothing:
        def fetch_with_cache(self, *a, **k):
            return None

    monkeypatch.setattr(md, "_build_cache_provider", lambda: _Nothing())
    prov: dict = {}
    md.get_price_history(
        ["AAA", "BTC-USD"],
        days=days,
        cache_provider=_Nothing() if legacy else None,
        provenance=prov,
    )
    assert asked == ["AAA"]
    assert "BTC-USD" in prov["missing"]


def test_a_coins_prices_come_from_yfinance(monkeypatch):
    from backend.app.schemas.providers import PriceBar, ProviderResult
    from backend.app.services import market_data as md
    from backend.app.services.providers import massive_provider as mp

    monkeypatch.setattr(mp, "is_configured", lambda: True)
    monkeypatch.setattr(
        mp,
        "get_daily_history",
        lambda t, *, days=365: ProviderResult(
            data=[PriceBar(date="2026-12-15", close=10.0)], source="massive"
        ),
    )

    class _Yfinance:
        def fetch_with_cache(self, ticker, start, end, **kw):
            return _daily("2026-12-01", "2026-12-15", "D")

    monkeypatch.setattr(md, "_build_cache_provider", lambda: _Yfinance())
    prov: dict = {}
    frame = md.get_price_history(["AAA", "BTC-USD"], days=30, provenance=prov)
    assert prov["by_ticker"] == {"AAA": "massive", "BTC-USD": "yfinance"}
    assert frame["BTC-USD"].dropna().iloc[-1] == 114.0


@pytest.mark.parametrize(
    "now_utc, stock_end, coin_end",
    [
        # 21:00 New York on Wednesday is Thursday in UTC: Wednesday's coin bar is
        # final, and so is the stock's Wednesday close. Both end the same day.
        (datetime(2026, 12, 17, 2, 0, tzinfo=timezone.utc), "2026-12-17", "2026-12-17"),
        # 17:00 New York on Thursday is still Thursday in UTC: the stock's close
        # is final, the coin's Thursday bar is not. Only this hour tells the two
        # rules apart.
        (datetime(2026, 12, 17, 22, 0, tzinfo=timezone.utc), "2026-12-18", "2026-12-17"),
    ],
)
def test_a_coins_day_ends_at_utc_midnight_not_at_the_us_close(
    monkeypatch, now_utc, stock_end, coin_end
):
    """The window's end is exclusive: the last bar asked for is the day before."""
    from backend.app.services import market_data as md

    class At(datetime):
        @classmethod
        def now(cls, tz=None):
            return now_utc.astimezone(tz)

    asked = []

    class _Cache:
        def fetch_with_cache(self, ticker, start, stop, **kw):
            asked.append((ticker, stop))

    monkeypatch.setattr(md, "datetime", At)
    md.get_price_history(["BTC-USD", "AAA"], cache_provider=_Cache())
    assert sorted(asked) == [("AAA", stock_end), ("BTC-USD", coin_end)]


def test_a_coins_weekend_closes_never_reach_the_frame():
    from backend.app.services import market_data as md

    class _Cache:
        def fetch_with_cache(self, ticker, start, end, **kw):
            return _daily("2026-12-10", "2026-12-15", "D")

    frame = md.get_price_history(["BTC-USD"], days=30, cache_provider=_Cache())
    assert [d.date().isoformat() for d in frame.index] == [
        "2026-12-10",
        "2026-12-11",
        "2026-12-14",
        "2026-12-15",
    ]
    # Monday's close carries the weekend: 104 is the close dated Monday.
    assert frame["BTC-USD"].tolist() == [100.0, 101.0, 104.0, 105.0]
