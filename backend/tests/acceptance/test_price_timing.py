"""When the prices are from: one session, several, or too long ago.

Driven over HTTP with real minute and daily downloads behind it. AAA is 1 share,
BBB 100 shares; 9 December 2026 is a Wednesday."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import data
from backend.tests.acceptance.edges import Clock, closes

MON, TUE, WED = "2026-12-07", "2026-12-08", "2026-12-09"
NO_CHANGE = {"changes": [], "funding": "cash"}


@pytest.fixture
def two_days(world):
    """AAA trades now at $103 after closing at $101; BBB's only price is Monday's."""
    Clock.set("2026-12-09T16:59:00Z")
    world.market.close("AAA", closes(TUE, 100.0, 101.0))
    world.market.quote("AAA", "2026-12-09T16:58:00Z", 103.0)
    world.market.close("BBB", {MON: 1000.0})
    world.book({"AAA": {"shares": 1}, "BBB": {"shares": 100}})
    return world


def test_prices_from_two_days_are_an_estimate_not_a_whole_account_answer(two_days):
    o = data(two_days.overview())
    v, t, s = o["valuation"], o["valuation"]["timing"], o["scenario"]
    # Every holding has a price, so there is a total, and it is still shown.
    assert (v["status"], v["net_equity"], v["valued_at"]) == ("complete", 100_103, "latest")
    assert (t["alignment"], t["session"]) == ("mixed", WED)
    assert (t["oldest_session"], t["newest_session"]) == (MON, WED)
    assert (t["priced_count"], t["same_session_count"]) == (2, 1)
    assert t["same_session_share"] == pytest.approx(103 / 100_103)
    assert t["off_session"] == [{"ticker": "BBB", "session": MON, "market_value": 100_000}]
    # Monday is only one completed session back: recent, and still another day.
    assert (t["sessions_behind"], t["freshness"]) == (1, "current")

    assert (s["pnl_usd"], s["coverage"]) == (-10_010.3, "mixed_prices")
    assert s["covers_whole_account"] is False
    assert s["pct_of_net_equity"] is None and s["net_equity_after"] is None
    (note,) = [n for n in o["notes"] if "BBB" in n]
    assert MON in note and WED in note


def test_the_common_close_puts_both_on_one_day_without_minute_prices(two_days):
    o = data(two_days.overview(prices="close"))
    v, t = o["valuation"], o["valuation"]["timing"]
    assert v["common_close"] == {"session": MON, "missing": []}
    assert (v["net_equity"], v["valued_at"], v["price_basis"]) == (100_100, "close", "close")
    assert (t["alignment"], t["session"], t["off_session"]) == ("one_session", MON, [])
    assert (o["scenario"]["coverage"], o["scenario"]["pct_of_net_equity"]) == ("whole", -0.1)
    assert two_days.market.minute_downloads == 0


def test_an_amount_from_the_common_close_is_one_the_comparison_accepts(two_days):
    held = {p["ticker"]: p for p in data(two_days.overview(prices="close"))["positions"]}
    everything = held["BBB"]["market_value"]
    plan = {"changes": [{"ticker": "BBB", "amount_usd": -everything}], "funding": "cash"}
    result = data(two_days.compare(plan))
    assert result["snapshot"]["price_as_of"] == MON
    assert result["baseline"]["net_equity"] == 100_100
    assert {p["ticker"] for p in result["plans"][0]["side"]["positions"]} == {"AAA"}


def test_a_coin_and_a_stock_share_the_close_the_comparison_uses(world):
    """17:30 in New York: Wednesday's stock close is in, but a coin's Wednesday
    runs until midnight UTC, so the newest close both have is Tuesday's."""
    Clock.set("2026-12-09T22:30:00Z")
    world.market.close("AAA", closes(WED, 101.0, 104.0))
    world.market.close("BTC-USD", closes(WED, 60_000.0, 99_000.0, wave=2))
    world.market.quote("BTC-USD", "2026-12-09T22:29:00Z", 61_000.0)
    world.book({"AAA": {"shares": 10}, "BTC-USD": {"shares": 0.5, "asset_type": "crypto"}})

    close = data(world.overview(prices="close"))
    assert close["valuation"]["common_close"]["session"] == TUE
    assert close["valuation"]["timing"]["alignment"] == "one_session"
    assert close["valuation"]["net_equity"] == 1_010 + 30_000
    compared = data(world.compare(NO_CHANGE))
    assert compared["snapshot"]["price_as_of"] == TUE
    assert compared["baseline"]["net_equity"] == close["valuation"]["net_equity"]
    assert world.market.minute_downloads == 0

    # Latest: the stock's close and the coin's trade are both Wednesday's.
    latest = data(world.overview())["valuation"]
    assert (latest["timing"]["alignment"], latest["timing"]["session"]) == ("one_session", WED)
    assert latest["net_equity"] == 1_040 + 30_500


def test_without_a_common_close_each_keeps_its_own_and_the_gap_is_named(world):
    Clock.set("2026-12-09T13:00:00Z")
    world.market.close("AAA", {TUE: 101.0})
    world.market.close("CCC", closes(TUE, 50.0, 50.0))
    world.market.close("BBB", {MON: 1000.0})
    world.book({"AAA": {"shares": 1}, "BBB": {"shares": 100}, "CCC": {"shares": 1}})
    o = data(world.overview(prices="close"))
    v = o["valuation"]
    assert v["common_close"] == {"session": None, "missing": ["BBB"]}
    assert (v["status"], v["net_equity"]) == ("complete", 101 + 100_000 + 50)
    assert (v["timing"]["alignment"], v["timing"]["session"]) == ("mixed", TUE)
    assert o["scenario"]["coverage"] == "mixed_prices"
    # The comparison refuses the same account instead of guessing a day.
    refused = world.compare(NO_CHANGE)
    assert (refused.status_code, refused.json()["error"]["code"]) == (503, "prices_unavailable")


def test_an_evening_after_a_week_old_close_reads_the_same_in_both(world):
    """20:30 in New York is the next day in UTC, which is how the comparison
    counts a price's age."""
    Clock.set("2026-12-17T01:30:00Z")
    world.market.close("AAA", closes(WED, 100.0, 101.0))
    world.book({"AAA": {"shares": 1}})
    o = data(world.overview(prices="close"))
    assert o["valuation"]["common_close"] == {"session": None, "missing": ["AAA"]}
    assert o["scenario"]["coverage"] == "stale_prices"
    refused = world.compare(NO_CHANGE)
    assert (refused.status_code, refused.json()["error"]["code"]) == (422, "account_incomplete")


# ── what else reads the same valuation ───────────────────────────────


@pytest.fixture
def borrowed_two_days(world):
    """The same two dates with a year of prices behind them, and a loan."""
    Clock.set("2026-12-09T16:59:00Z")
    world.market.close("AAA", closes(TUE, 100.0, 101.0))
    world.market.quote("AAA", "2026-12-09T16:58:00Z", 103.0)
    world.market.close("BBB", closes(MON, 1000.0, wave=2))
    world.market.close("SPY", closes(TUE, 500.0, wave=3))
    world.book({"AAA": {"shares": 1}, "BBB": {"shares": 100}}, loan=40_000)
    return world


def score(world):
    return data(world.call("POST", "/risk/score_from_active", json={}))


def test_no_margin_verdict_from_prices_of_two_days(borrowed_two_days):
    outlook = score(borrowed_two_days)["risk_outlook"]
    assert (outlook["margin"]["status"], outlook["margin"]["unavailable_reason"]) == (
        "unavailable",
        None,
    )
    assert outlook["margin"]["decline_to_call_pct"] is None
    assert any("BBB" in n and MON in n and "margin call" in n for n in outlook["notes"])

    report = data(borrowed_two_days.call("POST", "/risk/report_from_active", json={}))
    assert report["losses"]["margin_buffer"]["status"] == "n/a"
    assert any("BBB" in n and MON in n for n in report["data_quality_notes"])


def test_the_margin_verdict_is_back_once_the_prices_are_from_one_day(borrowed_two_days):
    borrowed_two_days.market.add_close(TUE, BBB=1000.0)
    borrowed_two_days.fresh_market()
    outlook = score(borrowed_two_days)["risk_outlook"]
    assert outlook["margin"]["status"] == "comfortable"
    assert not any("BBB" in n for n in outlook["notes"])


def test_cash_that_covers_the_loan_does_so_at_any_price(borrowed_two_days):
    borrowed_two_days.db.edit(borrowed_two_days.pid, cash_balance=45_000.0)
    assert score(borrowed_two_days)["risk_outlook"]["margin"]["status"] == "covered_by_cash"


def test_a_recorded_value_remembers_that_its_prices_were_mixed(borrowed_two_days):
    score(borrowed_two_days)
    (row,) = borrowed_two_days.db.table("portfolio_snapshots")
    assert row["net_equity"] == 60_103
    assert row["data_quality"]["prices"] == {
        "alignment": "mixed",
        "session": WED,
        "oldest_session": MON,
    }
