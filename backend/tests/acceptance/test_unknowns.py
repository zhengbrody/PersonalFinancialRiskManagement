"""Unknown is not zero, and zero is not unknown."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import PUT, STOCKS, data, refused

HUNDRED = {t: {"shares": 100} for t in STOCKS}
WHOLE_ACCOUNT = ("net_equity", "total_value", "daily_return", "total_pnl", "total_return")


def incomplete(world, reason, ticker=None):
    o = data(world.overview())
    v = o["valuation"]
    assert v["status"] == "partial"
    assert v["net_equity"] is None and v["gross_assets"] is None
    assert v["known_value"] == pytest.approx(25000)
    assert [g["reason"] for g in v["gaps"]] == [reason]
    assert ticker is None or v["gaps"][0]["ticker"] == ticker
    assert o["scenario"]["covers_whole_account"] is False
    assert o["scenario"]["pct_of_net_equity"] is None


def test_unpriced_option_is_a_gap_even_when_a_model_could_guess(world, prices):
    world.book({**HUNDRED, "AAA270319P00090000": dict(PUT)}, cash=5000)
    incomplete(world, "option_unpriced")


def test_unpriced_stock_is_a_gap(world, prices):
    world.book({**HUNDRED, "ZZZ": {"shares": 50}}, cash=5000)
    incomplete(world, "no_price", "ZZZ")


def test_price_from_last_month_is_a_gap(world, prices):
    from backend.tests.acceptance.edges import closes

    world.market.close("OLD", closes("2026-11-04", 10.0))
    world.book({**HUNDRED, "OLD": {"shares": 50}}, cash=5000)
    incomplete(world, "stale_price", "OLD")


@pytest.mark.parametrize("quantity", [True, "NaN", "Infinity"])
def test_impossible_quantity_is_a_gap(world, prices, quantity):
    world.market.close("QTY", dict.fromkeys(["2026-12-07", "2026-12-08"], 10.0))
    world.book({**HUNDRED, "QTY": {"shares": quantity}}, cash=5000)
    incomplete(world, "invalid_quantity", "QTY")
    refused(world.compare({"changes": [{"ticker": "AAA", "amount_usd": -2000}]}))


UNKNOWN_PART = pytest.mark.parametrize(
    "extra", [{"AAA270319P00090000": dict(PUT)}, {"ZZZ": {"shares": 50}}], ids=["option", "stock"]
)


@UNKNOWN_PART
def test_score_gives_no_whole_account_figures_when_a_part_is_unknown(world, prices, extra):
    world.book({**HUNDRED, **extra}, cash=5000, contributed=20000)
    metrics = data(world.call("POST", "/risk/score_from_active", json={}))["metrics"]
    shown = {k: metrics.get(k) for k in WHOLE_ACCOUNT if k != "total_value"}
    assert shown == dict.fromkeys(shown)


@UNKNOWN_PART
def test_an_incomplete_value_never_becomes_part_of_the_history(world, prices, extra):
    world.book({**HUNDRED, **extra}, cash=5000, contributed=20000)
    data(world.call("POST", "/risk/score_from_active", json={}))
    path = f"/account/value_history?expected_portfolio_id={world.pid}"
    assert data(world.call("GET", path))["points"] == []


def test_options_worth_exactly_zero_are_known(world, prices):
    """One bought and one sold at the same $1.00 mark: 100 - 100 = 0."""
    for strike in (90.0, 85.0):
        world.market.option("AAA", "2027-03-19", "put", strike, bid=0.95, ask=1.05, last=1.0)
    world.book(
        {
            **HUNDRED,
            "AAA270319P00090000": dict(PUT),
            "AAA270319P00085000": {**PUT, "strike": 85.0, "option_side": "short"},
        },
        cash=5000,
    )
    o = data(world.overview())
    v = o["valuation"]
    assert v["status"] == "complete" and v["gaps"] == []
    assert v["option_value"] == 0 and v["option_value"] is not None
    assert v["net_equity"] == pytest.approx(25000)
    # The legs would move with the stock, so a stock-only move is not the account.
    s = o["scenario"]
    assert not (s["covers_whole_account"] and s["pnl_usd"] == pytest.approx(-2000))


def test_owing_more_than_the_account_holds(world, prices):
    world.book(HUNDRED, cash=5000, loan=30000)
    o = data(world.overview())
    assert o["valuation"]["net_equity"] == pytest.approx(-5000)  # 25,000 - 30,000
    assert o["scenario"]["pnl_usd"] == pytest.approx(-2000)
    assert o["scenario"]["pct_of_net_equity"] is None  # no meaningful percentage
    refused(world.compare({"changes": [{"ticker": "AAA", "amount_usd": -2000}]}))


def test_no_spy_price_changes_nothing_about_the_account(book1):
    del book1.market.daily["SPY"]
    o = data(book1.overview())
    assert o["valuation"]["net_equity"] == 25000
    assert o["scenario"]["pnl_usd"] == pytest.approx(-2000)
    c = data(book1.compare({"changes": [{"ticker": "AAA", "amount_usd": -2000}]}, limit=1800))
    assert c["plans"][0]["side"]["limit_remaining_usd"] == 0


def test_no_prices_at_all_is_unavailable_not_zero(world):
    world.book(HUNDRED, cash=5000)
    o = data(world.overview())
    assert o["valuation"]["status"] == "unavailable"
    assert o["valuation"]["net_equity"] is None
    assert o["valuation"]["known_value"] == 5000
    assert len(o["valuation"]["gaps"]) == 3
