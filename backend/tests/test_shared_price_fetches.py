"""Simultaneous requests share one download. Real threads; only the two price
sources are replaced, by ones that answer when the test lets them."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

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
