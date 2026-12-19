"""A daily return covers one day, and prices on different bases say so."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, data
from backend.tests.acceptance.edges import closes


def halted(world):
    """AAA stops for five sessions at $100 and reopens at $50."""
    bars = closes(LAST_CLOSE, 100.0, count=400)
    days = list(bars)
    for d in days[-60:]:
        bars[d] = bars[d] / 2
    for d in days[-65:-60]:
        del bars[d]
    world.market.close("AAA", bars)


@pytest.mark.parametrize("others", [["BBB"], []], ids=["with-another-stock", "alone"])
def test_a_halt_is_not_one_days_loss(world, prices, others):
    halted(world)
    world.book({t: {"shares": 100} for t in ["AAA", *others]})
    out = data(world.call("POST", "/risk/var_backtest"))
    # Every other daily move is under 2%; AAA is at least 45% of the book, so
    # the six-day halving would show as a daily loss of more than 20%.
    worst = min(b["x"] for b in out["histogram"] if b["count"])
    assert worst > -0.10


@pytest.mark.parametrize("others", [["BBB"], []], ids=["with-another-stock", "alone"])
def test_a_halt_does_not_set_the_scores_daily_risk(world, prices, others):
    halted(world)
    world.book({t: {"shares": 100} for t in ["AAA", *others]})
    m = data(world.call("POST", "/risk/score_from_active", json={}))["metrics"]
    # Daily moves under 2% annualise to less than 32%.
    assert m["annual_volatility"] < 0.32
    assert m["cvar_95_daily"] < 0.02


def test_a_real_one_day_crash_is_kept(world, prices):
    bars = closes(LAST_CLOSE, 100.0, count=400)
    for d in list(bars)[-60:]:
        bars[d] = bars[d] * 0.55  # -45%, which no ordinary split looks like
    world.market.close("AAA", bars)
    world.book({"AAA": {"shares": 100}})
    out = data(world.call("POST", "/risk/var_backtest"))
    assert min(b["x"] for b in out["histogram"] if b["count"]) < -0.40


def test_mixed_price_bases_are_labelled(book1, monkeypatch):
    """AAA from Massive (splits only), the rest from Yahoo (splits and dividends)."""
    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    book1.market.massive["AAA"] = closes(LAST_CLOSE, 100.0, count=400)
    book1.fresh_market()
    c = data(book1.compare({"changes": [{"ticker": "AAA", "amount_usd": -2000}]}))
    snap = c["snapshot"]
    # What each provider was really asked for: dividends in the price, or not.
    with_dividends = {
        snap["sources"][t] == "yfinance" and book1.market.adjusted[t] for t in ("AAA", "BBB", "CCC")
    }
    if len(with_dividends) > 1:
        assert snap["price_basis"] == "mixed"
    else:
        assert snap["price_basis"] == (
            "adjusted_close" if with_dividends == {True} else "split_adjusted_price"
        )
    if snap["price_basis"] != "adjusted_close":
        assert "dividends" in " ".join(c["limitations"])


def test_one_price_basis_is_named(book1):
    snap = data(book1.compare({"changes": []}))["snapshot"]
    assert set(snap["sources"][t] for t in ("AAA", "BBB", "CCC")) == {"yfinance"}
    assert snap["price_basis"] == "split_adjusted_price"
