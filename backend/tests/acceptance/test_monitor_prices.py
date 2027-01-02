"""When the prices are from, and what may be said about the whole account.

Written from the task and ``docs/risk-monitor-2027-01.md``; every expected
number is worked out next to it. Four questions, four separate answers: is
everything valued, are the prices from one day, are they recent, and what does
a price move cover.
"""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, PUT, STOCKS, data, refused
from backend.tests.acceptance.edges import Clock, closes
from backend.tests.acceptance.monitor_edges import Feed

CENT = 0.005
TUESDAY, MONDAY = "2026-12-08", "2026-12-07"
MIDDAY = "2026-12-09T17:00:00Z"  # Wednesday noon in New York
SELL = {"changes": [{"ticker": "AAA", "amount_usd": -2000}], "funding": "cash"}
REPAY = {**SELL, "funding": "margin"}


def eq(value):
    return pytest.approx(value, abs=CENT)


@pytest.fixture
def feed(world, monkeypatch):
    import yfinance

    stand_in = Feed(world.market)
    monkeypatch.setattr(yfinance, "download", stand_in.download)
    return stand_in


def value(world, prices="latest", shock=-0.10):
    return data(world.overview(shock=shock, prices=prices))


def no_whole_account_answer(scenario):
    """Nothing in it can be read as a result for the whole account."""
    if scenario is not None:
        assert scenario["covers_whole_account"] is False
        assert scenario["coverage"] != "whole"
        assert scenario["pct_of_net_equity"] is None
        assert scenario["net_equity_after"] is None


# ── one holding a minute old, the other two days old ───────────────


@pytest.fixture
def mixed(world, feed):
    """One AAA: $100 on Monday, $101 on Tuesday, $103 a minute ago.
    A hundred BBB: $1,000 on Monday and nothing since."""
    Clock.set(MIDDAY)
    world.market.close("AAA", closes(TUESDAY, 100.0, 101.0, count=400))
    world.market.quote("AAA", "2026-12-09T16:59:00Z", 103.0)
    world.market.close("BBB", closes(MONDAY, 1000.0, count=400, wave=2))
    world.market.close("SPY", closes(TUESDAY, 500.0, count=400, wave=3))
    world.book({"AAA": {"shares": 1}, "BBB": {"shares": 100}})
    return world


def test_mixed_days_every_holding_has_a_value_and_the_days_differ(mixed):
    v = value(mixed)["valuation"]
    # Every holding has a price: 1 x 103 + 100 x 1,000. That part is complete.
    assert v["status"] == "complete" and v["gaps"] == []
    assert v["net_equity"] == eq(100103) and v["known_value"] == eq(100103)
    # It is not one moment.
    t = v["timing"]
    assert t["alignment"] == "mixed"
    assert (t["oldest_session"], t["newest_session"]) == (MONDAY, "2026-12-09")
    # Tuesday is the one session completed since Monday's close.
    assert (t["sessions_behind"], t["freshness"]) == (1, "current")
    assert v["valued_at"] == "latest"


def test_mixed_days_name_the_holding_from_another_day_and_its_size(mixed):
    t = value(mixed)["valuation"]["timing"]
    assert t["session"] == "2026-12-09"
    assert t["off_session"] == [{"ticker": "BBB", "session": MONDAY, "market_value": eq(100000)}]
    assert (t["priced_count"], t["same_session_count"]) == (2, 1)
    # 103 of 100,103: about a tenth of one percent is from today.
    assert t["same_session_share"] == pytest.approx(103 / 100103, abs=1e-5)


def test_mixed_days_keep_the_estimate_but_settle_nothing(mixed):
    s = value(mixed)["scenario"]
    assert s["pnl_usd"] == eq(-10010.30)  # 100,103 x 10%
    assert s["coverage"] == "mixed_prices"
    no_whole_account_answer(s)


def test_mixed_days_settle_nothing_at_any_size_on_offer(mixed):
    o = value(mixed)
    assert len(o["scenarios"]) >= 3
    for s in o["scenarios"]:
        assert s["pnl_usd"] == eq(100103 * s["shock_pct"])
        assert s["coverage"] == "mixed_prices"
        no_whole_account_answer(s)


def test_mixed_days_common_close_is_the_newest_day_both_have(mixed):
    o = value(mixed, prices="close")
    v, s = o["valuation"], o["scenario"]
    assert v["valued_at"] == "close" and v["price_basis"] == "close"
    assert v["common_close"] == {"session": MONDAY, "missing": []}
    # Monday for both: 1 x 100 + 100 x 1,000. Not Tuesday's 101, not 103.
    assert v["net_equity"] == eq(100100)
    assert {p["ticker"]: p["price"] for p in o["positions"]} == {"AAA": 100, "BBB": 1000}
    assert {p["price_as_of"] for p in o["positions"]} == {MONDAY}
    assert v["timing"]["alignment"] == "one_session" and v["timing"]["off_session"] == []
    assert v["timing"]["same_session_share"] == pytest.approx(1.0)
    # One day for everything, so the account can be judged on it.
    assert s["coverage"] == "whole" and s["covers_whole_account"] is True
    assert s["pnl_usd"] == eq(-10010.00)
    assert s["pct_of_net_equity"] == pytest.approx(-0.10)
    assert s["net_equity_after"] == eq(90090.00)


def test_mixed_days_latest_view_says_which_close_is_available(mixed):
    assert value(mixed)["valuation"]["common_close"] == {"session": MONDAY, "missing": []}


def test_common_close_never_asks_for_minute_prices(mixed, feed):
    value(mixed, prices="close")
    assert feed.daily and feed.minute == []


def test_common_close_is_the_basis_of_the_what_if(mixed):
    close = value(mixed, prices="close")
    c = data(mixed.compare({"changes": [], "funding": "cash"}))
    assert c["snapshot"]["price_as_of"] == close["valuation"]["common_close"]["session"]
    assert c["baseline"]["net_equity"] == eq(close["valuation"]["net_equity"])
    assert c["baseline"]["scenario_pnl_usd"] == eq(close["scenario"]["pnl_usd"])


# ── how much of the account is from the other day ──────────────────


def test_share_divides_by_the_priced_holdings_not_by_net_equity(world, prices, feed):
    """BBB ($6,000) stopped on Friday; AAA ($10,000) and CCC ($4,000) have Tuesday."""
    world.market.close("BBB", closes("2026-12-04", 60.0, count=400, wave=2))
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000, loan=3000)
    o = value(world)
    t = o["valuation"]["timing"]
    assert o["valuation"]["net_equity"] == eq(22000)  # 20,000 + 5,000 - 3,000
    assert t["alignment"] == "mixed" and t["session"] == TUESDAY
    assert [h["ticker"] for h in t["off_session"]] == ["BBB"]
    # 14,000 / 20,000 = 70%. With cash it would be 56%, over net equity 64%.
    assert t["same_session_share"] == pytest.approx(0.70)
    assert o["scenario"]["pnl_usd"] == eq(-2000)
    assert o["scenario"]["coverage"] == "mixed_prices"
    no_whole_account_answer(o["scenario"])


def test_an_unpriced_holding_leaves_the_share_unknown(book3, feed):
    v = value(book3)["valuation"]
    assert v["status"] == "partial" and v["net_equity"] is None
    # ZZZ's value is unknown, so nobody can say what part of the total is recent.
    assert v["timing"]["same_session_share"] is None
    assert v["timing"]["priced_count"] == 3
    assert "ZZZ" in v["common_close"]["missing"] and v["common_close"]["session"] is None


def test_an_unpriced_holding_is_never_part_of_a_common_close(book3, feed):
    o = value(book3, prices="close")
    assert o["valuation"]["net_equity"] is None
    no_whole_account_answer(o["scenario"])
    assert o["scenario"]["coverage"] == "partial"


def test_nothing_priced_has_no_day_and_unknown_freshness(world, feed):
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000)
    o = value(world)
    t = o["valuation"]["timing"]
    assert (t["alignment"], t["freshness"], t["session"]) == ("none", "unknown", None)
    assert t["same_session_share"] is None and t["sessions_behind"] is None
    assert o["scenario"] is None and o["scenarios"] == []


# ── old prices ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "last,behind,freshness,coverage",
    [
        (TUESDAY, 0, "current", "whole"),
        (MONDAY, 1, "current", "whole"),
        # Monday and Tuesday have both closed since.
        ("2026-12-04", 2, "behind", "stale_prices"),
    ],
)
def test_prices_from_one_day_can_still_be_too_old(world, feed, last, behind, freshness, coverage):
    for i, (ticker, price) in enumerate(STOCKS.items(), 1):
        world.market.close(ticker, closes(last, price, wave=i))
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000)
    o = value(world)
    v, s = o["valuation"], o["scenario"]
    assert v["timing"]["alignment"] == "one_session" and v["timing"]["session"] == last
    assert (v["timing"]["sessions_behind"], v["timing"]["freshness"]) == (behind, freshness)
    assert v["net_equity"] == eq(25000) and s["pnl_usd"] == eq(-2000)
    assert s["coverage"] == coverage
    assert s["covers_whole_account"] is (coverage == "whole")
    if coverage != "whole":
        no_whole_account_answer(s)


def test_a_price_older_than_a_week_has_no_common_close(world, prices, feed):
    """1 December is eight days before the 9th."""
    world.market.close("BBB", closes("2026-12-01", 60.0, count=400, wave=2))
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000)
    for view in ("latest", "close"):
        o = value(world, prices=view)
        v = o["valuation"]
        assert v["net_equity"] is None and v["known_value"] == eq(19000)  # without BBB
        assert [(g["ticker"], g["reason"]) for g in v["gaps"]] == [("BBB", "stale_price")]
        assert v["gaps"][0]["last_price_date"] == "2026-12-01"
        assert v["common_close"] == {"session": None, "missing": ["BBB"]}
        no_whole_account_answer(o["scenario"])


def test_a_week_old_close_is_still_used_for_everything(world, prices, feed):
    """2 December is exactly seven days before the 9th. AAA has four newer closes;
    none of them may slip in."""
    world.market.close("AAA", closes("2026-12-08", 90.0, 91.0, 92.0, 93.0, 94.0, count=400))
    world.market.close("BBB", closes("2026-12-02", 60.0, count=400, wave=2))
    world.book({"AAA": {"shares": 100}, "BBB": {"shares": 100}}, cash=5000)
    o = value(world, prices="close")
    v = o["valuation"]
    assert v["common_close"] == {"session": "2026-12-02", "missing": []}
    assert {p["ticker"]: p["price"] for p in o["positions"]} == {"AAA": 90.0, "BBB": 60.0}
    assert v["net_equity"] == eq(20000) and v["timing"]["alignment"] == "one_session"
    # 3, 4, 7 and 8 December have closed since.
    assert (v["timing"]["sessions_behind"], v["timing"]["freshness"]) == (4, "behind")
    assert o["scenario"]["coverage"] == "stale_prices"
    no_whole_account_answer(o["scenario"])


def test_no_shared_day_is_said_and_nothing_is_filled_in(world, prices, feed):
    """NEW first traded on Tuesday; BBB has not traded since Monday."""
    world.market.close("BBB", closes(MONDAY, 60.0, count=400, wave=2))
    world.market.close("NEW", {TUESDAY: 50.0})
    world.book({"AAA": {"shares": 100}, "BBB": {"shares": 100}, "NEW": {"shares": 10}})
    o = value(world, prices="close")
    common = o["valuation"]["common_close"]
    assert common["session"] is None
    assert common["missing"] and set(common["missing"]) <= {"BBB", "NEW"}
    no_whole_account_answer(o["scenario"])


@pytest.mark.parametrize(
    "last,alignment,behind,freshness",
    [
        # Both have the 30th, so that is the day used. Only the 31st has closed since.
        ("2026-12-30", "one_session", 1, "current"),
        ("2026-12-29", "mixed", 2, "behind"),
    ],
)
def test_new_year_a_holiday_is_not_a_missed_session(
    world, feed, last, alignment, behind, freshness
):
    """Monday 4 January 2027 before the open. 1 January was a holiday."""
    Clock.set("2027-01-04T13:00:00Z")
    world.market.close("AAA", closes("2026-12-31", 100.0))
    world.market.close("BBB", closes(last, 60.0, wave=2))
    world.book({"AAA": {"shares": 100}, "BBB": {"shares": 100}})
    v = value(world)["valuation"]
    assert (v["timing"]["alignment"], v["timing"]["oldest_session"]) == (alignment, last)
    assert (v["timing"]["sessions_behind"], v["timing"]["freshness"]) == (behind, freshness)
    assert v["common_close"] == {"session": last, "missing": []}


# ── a recent listing, options and a coin ───────────────────────────


def test_a_stock_listed_yesterday_can_be_valued_with_the_rest(world, prices, feed):
    world.market.close("NEW", {TUESDAY: 50.0})
    world.book({"AAA": {"shares": 100}, "NEW": {"shares": 10}}, cash=5000)
    o = value(world, prices="close")
    assert o["valuation"]["common_close"]["session"] == TUESDAY
    assert o["valuation"]["net_equity"] == eq(15500)  # 10,000 + 500 + 5,000
    assert o["scenario"]["coverage"] == "whole"
    assert o["scenario"]["pnl_usd"] == eq(-1050)
    # It has no earlier close, and that is said instead of shown as no move.
    assert "NEW" in o["price_change"]["excluded"]


def test_options_are_valued_but_never_part_of_the_move(world, prices, feed):
    """$10,000 of AAA, one put at a $1.00 mark, $5,000 of cash."""
    world.market.option("AAA", "2027-03-19", "put", 90.0, bid=0.95, ask=1.05, last=1.0)
    world.book({"AAA": {"shares": 100}, "AAA270319P00090000": dict(PUT)}, cash=5000)
    for view in ("latest", "close"):
        o = value(world, prices=view)
        v, s = o["valuation"], o["scenario"]
        assert v["net_equity"] == eq(15100)  # 10,000 + 100 x 1.00 + 5,000
        assert v["timing"]["untimed"] == ["AAA270319P00090000"]
        assert v["timing"]["priced_count"] == 1  # an option quote has no trade time
        # The put would gain as AAA falls. Leaving it out is not an answer for it.
        assert s["coverage"] == "partial" and s["excluded"] == ["AAA270319P00090000"]
        assert s["pnl_usd"] == eq(-1000)
        no_whole_account_answer(s)
        for other in o["scenarios"]:
            no_whole_account_answer(other)


@pytest.fixture
def coin(world, feed):
    """Ten AAA at $100 and 0.1 Bitcoin: $90,000 on Friday, then the weekend."""
    world.market.close("AAA", closes("2026-12-04", 100.0))
    bars = closes("2026-12-04", 90000.0, wave=2)
    world.market.close("BTC-USD", {**bars, "2026-12-05": 80000.0, "2026-12-06": 70000.0})
    world.book(
        {"AAA": {"shares": 10}, "BTC-USD": {"shares": 0.1, "asset_type": "crypto"}},
    )
    return world


@pytest.mark.parametrize("view", ["latest", "close"])
@pytest.mark.parametrize("now", ["2026-12-05T16:00:00Z", "2026-12-07T05:30:00Z"])
def test_a_coin_is_valued_on_fridays_session_all_weekend(coin, now, view):
    """1,000 + 0.1 x 90,000. The weekend's 80,000 and 70,000 are on no session."""
    Clock.set(now)
    coin.market.quote("BTC-USD", now, 69000.0)
    o = value(coin, prices=view)
    v = o["valuation"]
    assert v["net_equity"] == eq(10000)
    assert v["timing"]["alignment"] == "one_session"
    assert v["timing"]["session"] == "2026-12-04" and v["timing"]["freshness"] == "current"
    assert v["common_close"]["session"] == "2026-12-04"
    assert o["scenario"]["coverage"] == "whole" and o["scenario"]["pnl_usd"] == eq(-1000)


def test_a_coins_day_is_not_final_until_midnight_utc(coin):
    """17:30 on Friday in New York: AAA has closed, the coin's day is still open."""
    coin.market.add_close("2026-12-03", AAA=98.0, **{"BTC-USD": 88000.0})
    Clock.set("2026-12-04T22:30:00Z")
    v = value(coin, prices="close")["valuation"]
    assert v["common_close"]["session"] == "2026-12-03"
    assert v["net_equity"] == eq(9780)  # 10 x 98 + 0.1 x 88,000
    coin.fresh_market()
    Clock.set("2026-12-05T00:30:00Z")
    v = value(coin, prices="close")["valuation"]
    assert v["common_close"]["session"] == "2026-12-04"
    assert v["net_equity"] == eq(10000)


def test_monday_without_a_coin_trade_everything_stays_on_friday(coin):
    """Assumed from ``account_valuation``: the day before is used when it covers
    more of the holdings. One day for both, so AAA's 103 is not in the value."""
    Clock.set("2026-12-07T17:00:00Z")
    coin.market.quote("AAA", "2026-12-07T16:59:00Z", 103.0)
    v = value(coin)["valuation"]
    assert v["net_equity"] == eq(10000)
    assert v["timing"]["alignment"] == "one_session"
    assert v["timing"]["session"] == "2026-12-04" and v["timing"]["off_session"] == []


# ── one snapshot behind everything on the page ─────────────────────


def test_another_size_comes_from_the_same_snapshot(book1, feed):
    first = value(book1)
    ten = next(s for s in first["scenarios"] if s["shock_pct"] == pytest.approx(-0.10))
    assert ten == first["scenario"]
    assert len({s["shock_pct"] for s in first["scenarios"]}) == len(first["scenarios"]) >= 3
    for s in first["scenarios"]:
        assert s["pnl_usd"] == eq(20000 * s["shock_pct"])
        assert s["net_equity_after"] == eq(25000 + 20000 * s["shock_pct"])
    again = value(book1, shock=-0.20)
    assert first["snapshot_id"] and again["snapshot_id"] == first["snapshot_id"]


def test_a_new_price_an_edit_or_another_basis_is_another_snapshot(mixed):
    seen = [value(mixed)["snapshot_id"], value(mixed, prices="close")["snapshot_id"]]
    mixed.db.edit(mixed.pid, cash_balance=1.0)
    seen.append(value(mixed)["snapshot_id"])
    mixed.market.quote("AAA", "2026-12-09T17:29:00Z", 104.0)
    Clock.set("2026-12-09T17:30:00Z")
    mixed.fresh_market()
    seen.append(value(mixed)["snapshot_id"])
    assert all(seen) and len(set(seen)) == 4


# ── the worked examples of section 6 ───────────────────────────────


def test_example_25000_falls_2000_which_is_200_over_an_1800_limit(book1, feed):
    o = value(book1, prices="close")
    # 10,000 + 6,000 + 4,000 + 5,000; the 20,000 of stock falls by a tenth.
    assert o["valuation"]["net_equity"] == eq(25000)
    assert o["valuation"]["common_close"]["session"] == LAST_CLOSE
    assert o["scenario"]["pnl_usd"] == eq(-2000) and o["scenario"]["coverage"] == "whole"
    now = data(book1.compare(SELL, limit=1800))["baseline"]
    assert now["scenario_pnl_usd"] == eq(-2000) and now["limit_remaining_usd"] == eq(-200)


def test_example_moving_2000_to_cash_reaches_the_limit_and_gives_up_200(book1):
    c = data(book1.compare(SELL, limit=1800))
    now, then = c["baseline"], c["plans"][0]["side"]
    assert (then["net_equity"], then["cash"]) == (eq(25000), eq(7000))  # no tax, no fee
    assert then["scenario_pnl_usd"] == eq(-1800)  # 18,000 x 10%
    assert then["limit_remaining_usd"] == 0
    # A rise of a tenth: 2,000 before, 1,800 after.
    assert now["opposite_pnl_usd"] - then["opposite_pnl_usd"] == eq(200)


def test_example_a_3000_loan_kept_or_repaid(book2):
    c = data(book2.compare(SELL, REPAY, limit=1800))
    keep, repay = (p["side"] for p in c["plans"])
    assert keep["net_equity"] == repay["net_equity"] == eq(22000)  # 25,000 - 3,000
    assert (keep["cash"], keep["margin_loan"]) == (eq(7000), eq(3000))
    assert (repay["cash"], repay["margin_loan"]) == (eq(5000), eq(1000))
    assert keep["scenario_pnl_usd"] == repay["scenario_pnl_usd"] == eq(-1800)


def test_example_no_interest_figure_without_a_known_rate(book2):
    c = data(book2.compare(SELL, REPAY, limit=1800))
    assert c["snapshot"]["borrowing_rate_known"] is False

    def figures(part, name=""):
        if isinstance(part, dict):
            for key, inner in part.items():
                yield from figures(inner, key)
        elif isinstance(part, list):
            for inner in part:
                yield from figures(inner, name)
        elif isinstance(part, (int, float)) and not isinstance(part, bool):
            yield name

    assert not [n for n in figures(c) if "interest" in n or "apr" in n.split("_")]


def test_example_an_old_or_unpriced_holding_gets_no_verdict(world, prices, feed):
    """CCC is the largest holding and has had no price for two weeks."""
    world.market.close("CCC", closes("2026-11-24", 400.0, count=400, wave=3))
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000)
    o = value(world)
    assert o["valuation"]["net_equity"] is None
    gap = o["valuation"]["gaps"][0]
    assert gap["ticker"] == "CCC" and gap["last_price_date"] == "2026-11-24" and gap["fix"]
    no_whole_account_answer(o["scenario"])
    refused(world.compare(SELL, limit=1800))
