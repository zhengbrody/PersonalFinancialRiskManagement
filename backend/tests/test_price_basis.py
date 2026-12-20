"""Which adjustment a price carries, where it came from, and how old it is."""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd
import pytest

import data_provider
from backend.app.schemas.providers import PriceBar, ProviderResult
from backend.app.services import market_data as md
from backend.app.services.providers import massive_provider as mp

from .market_rows import LAST_CLOSE, NOON, Clock

DAYS = pd.bdate_range(end=LAST_CLOSE, periods=3)


@pytest.fixture
def sources(monkeypatch):
    """Yahoo pays a dividend: its default close is 49, its split-only one 50.
    Massive serves whatever is put in ``massive`` at 80."""
    state = {"massive": set(), "asked": []}

    class _Yahoo:
        def fetch_with_cache(self, ticker, start, end, *, data_type="prices"):
            state["asked"].append((ticker, data_type))
            if ticker == "ONLY":
                return None
            price = 49.0 if data_type == "prices" else 50.0
            return pd.DataFrame({"Close": [price] * 3}, index=DAYS)

        def fetched_at(self, ticker, start, end, data_type):
            return NOON

    def massive(ticker, *, days):
        if ticker not in state["massive"]:
            return ProviderResult(data=None, source="massive", warnings=["no_history"])
        return ProviderResult(
            data=[PriceBar(date=str(d.date()), close=80.0) for d in DAYS], source="massive"
        )

    monkeypatch.setattr(mp, "is_configured", lambda: True)
    monkeypatch.setattr(mp, "get_daily_history", massive)
    monkeypatch.setattr(md, "_build_cache_provider", lambda: _Yahoo())
    monkeypatch.setattr(md, "datetime", Clock)
    return state


def _prices(tickers, **kw):
    prov: dict = {}
    frame = md.get_price_history(tickers, provenance=prov, **kw)
    return frame.iloc[-1].to_dict(), prov


def test_one_frame_has_one_basis(sources):
    last, prov = _prices(["AAA", "BBB"], days=30)
    assert last == {"AAA": 49.0, "BBB": 49.0}
    assert set(prov["basis"].values()) == {"adjusted_close"}

    sources["massive"] = {"BBB"}
    last, prov = _prices(["AAA", "BBB"], days=30)
    assert last == {"AAA": 50.0, "BBB": 80.0}
    assert set(prov["basis"].values()) == {"split_adjusted_price"}
    assert prov["by_ticker"] == {"AAA": "yfinance", "BBB": "massive"}


def test_a_late_backfill_moves_the_whole_frame_to_its_basis(sources):
    """A long window asks Yahoo first; only Massive knows ONLY."""
    sources["massive"] = {"ONLY"}
    last, prov = _prices(["AAA", "ONLY"], days=6800)
    assert last == {"AAA": 50.0, "ONLY": 80.0}
    assert set(prov["basis"].values()) == {"split_adjusted_price"}


def test_what_a_holding_is_worth_never_uses_a_dividend_adjusted_close(sources, monkeypatch):
    monkeypatch.setattr(md, "_intraday_quotes", lambda tickers: {})
    (row,) = md.get_latest_prices(["AAA"])
    assert row.price == 50.0
    assert sources["asked"] == [("AAA", data_provider.SPLIT_ADJUSTED)]


def test_each_ticker_says_how_old_it_is(sources, monkeypatch):
    _, prov = _prices(["AAA"], days=30)
    assert prov["as_of"] == {"AAA": LAST_CLOSE} and prov["stale"] == {}
    assert prov["fetched_at"] == {"AAA": NOON}

    class NextWeek(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 22, 17, tzinfo=timezone.utc).astimezone(tz)

    monkeypatch.setattr(md, "datetime", NextWeek)
    _, prov = _prices(["AAA"], days=30)
    assert prov["stale"] == {"AAA": f"last price is from {LAST_CLOSE}"}


# ── the disk cache ──────────────────────────────────────────────────


def test_the_disk_cache_keeps_symbols_and_bases_apart(tmp_path, monkeypatch):
    def download(ticker, *, auto_adjust, **kw):
        price = {"CLF": 12.0, "CL=F": 70.0}[ticker] + (0.0 if auto_adjust else 1.0)
        return pd.DataFrame({"Close": [price] * 3}, index=DAYS)

    monkeypatch.setattr(data_provider.yf, "download", download)
    cache = data_provider.CachedDataProvider(str(tmp_path))

    def close(ticker, **kw):
        return cache.fetch_with_cache(ticker, "2026-12-01", "2026-12-16", **kw)["Close"].iloc[-1]

    for _ in range(2):  # the second round is served from disk
        assert (close("CL=F"), close("CLF")) == (70.0, 12.0)
        assert close("CLF", data_type=data_provider.SPLIT_ADJUSTED) == 13.0


def test_yahoo_auto_adjust_takes_dividends_out_of_old_closes():
    """The installed yfinance: a 1.00 dividend on a 50.00 share."""
    from yfinance import utils

    raw = pd.DataFrame(
        {
            "Open": [50.0, 49.0],
            "High": [50.0, 49.0],
            "Low": [50.0, 49.0],
            "Close": [50.0, 49.0],
            "Adj Close": [49.0, 49.0],
            "Volume": [1, 1],
        },
        index=DAYS[:2],
    )
    assert utils.auto_adjust(raw)["Close"].tolist() == [49.0, 49.0]


# ── Massive's daily bars ────────────────────────────────────────────


@pytest.fixture
def massive_http(monkeypatch):
    state = {"days": ["2026-12-14", "2026-12-15", "2026-12-16"], "calls": 0, "status": 200}

    class _Resp:
        def __init__(self):
            self.status_code = state["status"]

        def json(self):
            return {
                "results": [
                    {"t": int(pd.Timestamp(day, tz="UTC").timestamp() * 1000), "c": 10.0}
                    for day in state["days"]
                ]
            }

        def raise_for_status(self):
            if self.status_code >= 400:
                raise RuntimeError(self.status_code)

    def get(*a, **k):
        state["calls"] += 1
        return _Resp()

    import requests

    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    monkeypatch.setattr(requests, "get", get)
    monkeypatch.setattr(mp, "datetime", Clock)
    state["clock"] = NOON.timestamp()
    monkeypatch.setattr(mp.time, "time", lambda: state["clock"])
    mp.reset_cache()
    yield state
    mp.reset_cache()


def test_a_session_still_trading_has_no_daily_bar(massive_http):
    got = mp.get_daily_history("AAA", days=30)
    assert [bar.date for bar in got.data] == ["2026-12-14", "2026-12-15"]


@pytest.mark.parametrize("status", [429, 500])
def test_a_history_behind_the_last_session_is_asked_for_again(massive_http, status):
    massive_http["days"] = ["2026-12-14"]
    mp.get_daily_history("AAA", days=30)
    mp.get_daily_history("AAA", days=30)
    assert massive_http["calls"] == 1  # not on every request

    massive_http["clock"] += 31 * 60
    massive_http["status"] = status
    kept = mp.get_daily_history("AAA", days=30)
    assert massive_http["calls"] == 2
    assert [bar.date for bar in kept.data] == ["2026-12-14"]  # a failed refresh keeps it

    massive_http.update(status=200, days=["2026-12-14", "2026-12-15"])
    assert mp.get_daily_history("AAA", days=30).as_of == "2026-12-15"
    mp.get_daily_history("AAA", days=30)
    assert massive_http["calls"] == 3  # up to date: served from the cache
