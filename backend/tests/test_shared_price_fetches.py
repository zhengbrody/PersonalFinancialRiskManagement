"""Simultaneous requests share one download. Real threads; only the two price
sources are replaced, by ones that answer when the test lets them."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

import pandas as pd
import pytest

from backend.app.services import market_data as md
from backend.app.services import metrics

WAIT = 10  # seconds before a test gives up on a thread


class SlowYahoo:
    """``yf.download`` that records what it was asked and waits to be let go."""

    def __init__(self):
        self.calls: list[tuple[str, ...]] = []
        self.started = threading.Semaphore(0)
        self.go = threading.Event()
        self.answer = self.quotes

    def __call__(self, tickers, **kw):
        asked = (tickers,) if isinstance(tickers, str) else tuple(tickers)
        self.calls.append(asked)
        self.started.release()
        assert self.go.wait(WAIT), "the test never let this download finish"
        return self.answer(asked, **kw)

    @staticmethod
    def quotes(asked, **_):
        index = pd.DatetimeIndex(["2026-12-09T15:30:00Z"])
        return pd.concat({"Close": pd.DataFrame({t: [100.0] for t in asked}, index)}, axis=1)


@pytest.fixture
def yahoo(monkeypatch):
    fake = SlowYahoo()
    monkeypatch.setattr("yfinance.download", fake)
    md.reset_quote_cache()
    metrics.reset()
    yield fake
    md.reset_quote_cache()


@pytest.fixture
def pool(yahoo):
    with ThreadPoolExecutor(max_workers=8) as threads:
        yield threads
        yahoo.go.set()  # or a failed test would wait for its own threads


def let_others_arrive():
    """Long enough for threads that would download to have started doing so."""
    threading.Event().wait(0.3)


def test_six_identical_cold_requests_make_one_download(yahoo, pool):
    asked = [pool.submit(md._intraday_quotes, ["AAA", "BBB"]) for _ in range(6)]
    assert yahoo.started.acquire(timeout=WAIT)
    let_others_arrive()
    yahoo.go.set()
    answers = [f.result(WAIT) for f in asked]
    assert yahoo.calls == [("AAA", "BBB")]
    assert all(a.keys() == {"AAA", "BBB"} for a in answers)
    # The next one is served from what they fetched.
    assert md._intraday_quotes(["BBB"]).keys() == {"BBB"}
    assert len(yahoo.calls) == 1


def test_a_ticker_two_portfolios_share_is_fetched_once(yahoo, pool):
    first = pool.submit(md._intraday_quotes, ["AAA", "BBB"])
    assert yahoo.started.acquire(timeout=WAIT)
    second = pool.submit(md._intraday_quotes, ["BBB", "CCC", "DDD"])
    assert yahoo.started.acquire(timeout=WAIT)
    yahoo.go.set()
    assert first.result(WAIT).keys() == {"AAA", "BBB"}
    assert second.result(WAIT).keys() == {"BBB", "CCC", "DDD"}
    assert yahoo.calls == [("AAA", "BBB"), ("CCC", "DDD")]


def test_when_the_download_fails_everyone_uses_the_close(yahoo, pool, monkeypatch):
    close = pd.DataFrame({"AAA": [99.0]}, index=pd.DatetimeIndex(["2026-12-08"]))
    monkeypatch.setattr(md, "get_price_history", lambda tickers, **_: close)

    def down(*_, **__):
        raise ConnectionError("down")

    yahoo.answer = down
    asked = [pool.submit(md.get_latest_prices, ["AAA"]) for _ in range(4)]
    assert yahoo.started.acquire(timeout=WAIT)
    let_others_arrive()
    yahoo.go.set()
    for (row,) in (f.result(WAIT) for f in asked):
        assert (row.price, row.quote_time) == (99.0, None)
    assert len(yahoo.calls) == 1
    # A failing source is not asked again straight away.
    md.get_latest_prices(["AAA"])
    assert len(yahoo.calls) == 1
    (row,) = [c for c in metrics.snapshot()["caches"] if c["name"] == "intraday_quotes"]
    assert (row["load"], row["error"], row["coalesced"], row["backoff"]) == (1, 1, 3, 1)


# ── daily history ────────────────────────────────────────────────────


def daily(asked, *, start, end, auto_adjust, **_):
    """What Yahoo sends for a window: a close a day, lower when adjusted for
    dividends, so a mix-up shows in the numbers."""
    days = pd.bdate_range(start, pd.Timestamp(end) - pd.Timedelta(days=1))
    return pd.DataFrame({("Close", t): 90.0 if auto_adjust else 100.0 for t in asked}, index=days)


@pytest.fixture
def cold(yahoo, monkeypatch, tmp_path):
    """No Massive key and an empty file cache."""
    import data_provider

    monkeypatch.delenv("MASSIVE_API_KEY", raising=False)
    real = data_provider.CachedDataProvider
    monkeypatch.setattr(md, "_build_cache_provider", lambda: real(str(tmp_path / "prices")))
    yahoo.answer = daily
    return yahoo


def test_six_identical_cold_histories_download_each_ticker_once(cold, pool):
    asked = [pool.submit(md.get_price_history, ["AAA", "BBB"], days=90) for _ in range(6)]
    assert cold.started.acquire(timeout=WAIT)
    let_others_arrive()
    cold.go.set()
    for frame in (f.result(WAIT) for f in asked):
        assert set(frame.columns) == {"AAA", "BBB"} and len(frame) > 30
    assert sorted(cold.calls) == [("AAA",), ("BBB",)]


def test_another_window_or_price_basis_is_another_download(cold, pool):
    asked = {
        (days, total): pool.submit(md.get_price_history, ["AAA"], days=days, total_return=total)
        for days in (60, 300)
        for total in (True, False)
    }
    for _ in asked:
        assert cold.started.acquire(timeout=WAIT)
    cold.go.set()
    for (days, total), future in asked.items():
        frame = future.result(WAIT)
        assert set(frame["AAA"]) == {90.0 if total else 100.0}
        assert (frame.index[-1] - frame.index[0]).days > days - 10


class SlowMassive:
    """Massive's HTTP call, held until the test lets it go."""

    def __init__(self, limited=()):
        self.calls: list[str] = []
        self.started = threading.Semaphore(0)
        self.go = threading.Event()
        self.limited = set(limited)

    def __call__(self, path, params):
        from backend.app.services.providers import massive_provider

        ticker = path.split("/ticker/")[1].split("/")[0]
        self.calls.append(ticker)
        self.started.release()
        assert self.go.wait(WAIT)
        if ticker in self.limited:
            raise massive_provider._RateLimited()
        day = datetime.now(timezone.utc).date() - timedelta(days=40)
        return {"results": [{"t": _noon(day + timedelta(days=i)), "c": 100.0} for i in range(35)]}


def _noon(day: date) -> float:
    return datetime(day.year, day.month, day.day, 12, tzinfo=timezone.utc).timestamp() * 1000


@pytest.fixture
def massive(cold, monkeypatch):
    from backend.app.services.providers import massive_provider

    fake = SlowMassive()
    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    monkeypatch.setattr(massive_provider, "_get", fake)
    massive_provider.reset_cache()
    cold.go.set()
    yield fake
    fake.go.set()
    massive_provider.reset_cache()


def test_the_paid_source_is_asked_once_for_simultaneous_requests(massive, pool):
    """Its budget is five calls a minute."""
    asked = [pool.submit(md.get_price_history, ["AAA"], days=90) for _ in range(6)]
    assert massive.started.acquire(timeout=WAIT)
    let_others_arrive()
    massive.go.set()
    assert all(list(f.result(WAIT).columns) == ["AAA"] for f in asked)
    assert massive.calls == ["AAA"]


def test_a_rate_limit_stops_everyone_who_was_waiting(massive, pool, cold):
    """The one 429 tells all of them: nobody goes on to spend calls on BBB."""
    massive.limited = {"AAA"}
    asked = [pool.submit(md.get_price_history, ["AAA", "BBB"], days=90) for _ in range(4)]
    assert massive.started.acquire(timeout=WAIT)
    let_others_arrive()
    massive.go.set()
    for frame in (f.result(WAIT) for f in asked):
        assert set(frame.columns) == {"AAA", "BBB"}
    assert massive.calls == ["AAA"]
    assert sorted(cold.calls) == [("AAA",), ("BBB",)]
