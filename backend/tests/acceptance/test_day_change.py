"""The price change of ten AAA shares since the previous completed close."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import data
from backend.tests.acceptance.edges import Clock, closes

TEN = {"AAA": {"shares": 10}}


def setup_aaa(world, last_close, now, *extra):
    """Closes of $100 then $101, the second one on ``last_close``."""
    Clock.set(now)
    world.market.close("AAA", closes(last_close, 100.0, 101.0))
    world.market.close("SPY", closes(last_close, 500.0, 500.0, wave=3))
    for day, price in extra:
        world.market.add_close(day, AAA=price)
    world.book(TEN, cash=1000)


def observed(world):
    o = data(world.overview())
    c = o["price_change"]
    return c["amount_usd"], c["from_date"], c["to_date"], o["valuation"]["price_basis"]


def daily_pnl(world):
    """The same figure as the score response tells it."""
    return data(world.call("POST", "/risk/score_from_active", json={}))["metrics"]["daily_pnl"]


# (last close, now, minute bars, unfinished daily bars, expected)
CASES = {
    # Wed 103 against Tue 101: 10 x 2 = 20. Not 10 x (103 - 100) = 30.
    "intraday": (
        "2026-12-08",
        "2026-12-09T17:00:00Z",
        [("2026-12-09T16:59:00Z", 103.0)],
        [],
        (20, "2026-12-08", "2026-12-09", "intraday"),
    ),
    # The same, when the provider also lists today's unfinished bar.
    "intraday-with-partial-bar": (
        "2026-12-08",
        "2026-12-09T17:00:00Z",
        [("2026-12-09T16:59:00Z", 103.0)],
        [("2026-12-09", 103.0)],
        (20, "2026-12-08", "2026-12-09", "intraday"),
    ),
    # Nothing after the second close: 10 x (101 - 100) = 10.
    "ends-at-second-close": (
        "2026-12-08",
        "2026-12-09T13:00:00Z",
        [],
        [],
        (10, "2026-12-07", "2026-12-08", "close"),
    ),
    # Saturday: Friday against Thursday, whatever Friday's minute bars say.
    "weekend": (
        "2026-12-04",
        "2026-12-05T16:00:00Z",
        [("2026-12-04T20:59:00Z", 101.0)],
        [],
        (10, "2026-12-03", "2026-12-04", "close"),
    ),
    # Monday against Friday, across the weekend.
    "monday": (
        "2026-12-04",
        "2026-12-07T17:00:00Z",
        [("2026-12-07T16:59:00Z", 103.0)],
        [],
        (20, "2026-12-04", "2026-12-07", "intraday"),
    ),
    # Thanksgiving Day, Thursday 26 November 2026: Wednesday against Tuesday.
    "holiday": (
        "2026-11-25",
        "2026-11-26T17:00:00Z",
        [("2026-11-25T20:59:00Z", 101.0)],
        [],
        (10, "2026-11-24", "2026-11-25", "close"),
    ),
    # The Friday after it: against Wednesday.
    "after-holiday": (
        "2026-11-25",
        "2026-11-27T16:00:00Z",
        [("2026-11-27T15:59:00Z", 103.0)],
        [],
        (20, "2026-11-25", "2026-11-27", "intraday"),
    ),
    # Clocks went back on Sunday 1 November 2026. 20:30 UTC on Monday is 15:30
    # in New York, still open; it would be 16:30 on Friday's offset.
    "clocks-back-last-hour": (
        "2026-10-30",
        "2026-11-02T20:30:00Z",
        [("2026-11-02T20:29:00Z", 103.0)],
        [("2026-11-02", 103.0)],
        (20, "2026-10-30", "2026-11-02", "intraday"),
    ),
    # Clocks went forward on Sunday 8 March 2026. 13:45 UTC on Monday is 09:45,
    # already open; it would be 08:45 on Friday's offset.
    "clocks-forward-first-hour": (
        "2026-03-06",
        "2026-03-09T13:45:00Z",
        [("2026-03-09T13:44:00Z", 103.0)],
        [],
        (20, "2026-03-06", "2026-03-09", "intraday"),
    ),
    # Minute bars left over from last week are not today's price.
    "stale-quote": (
        "2026-12-08",
        "2026-12-09T17:00:00Z",
        [("2026-12-02T20:59:00Z", 150.0)],
        [],
        (10, "2026-12-07", "2026-12-08", "close"),
    ),
}


@pytest.mark.parametrize("case", CASES)
def test_overview_price_change(world, case):
    last, now, minutes, extra, expected = CASES[case]
    setup_aaa(world, last, now, *extra)
    for stamp, price in minutes:
        world.market.quote("AAA", stamp, price)
    assert observed(world) == expected


@pytest.mark.parametrize("case", CASES)
def test_score_price_change_agrees(world, case):
    last, now, minutes, extra, expected = CASES[case]
    setup_aaa(world, last, now, *extra)
    for stamp, price in minutes:
        world.market.quote("AAA", stamp, price)
    assert daily_pnl(world) == pytest.approx(expected[0])


def test_percentage_divides_by_the_earlier_value_of_the_holdings(world):
    setup_aaa(world, "2026-12-08", "2026-12-09T17:00:00Z")
    world.market.quote("AAA", "2026-12-09T16:59:00Z", 103.0)
    o = data(world.overview())
    # 20 / (10 x 101); the $1,000 of cash is not in it
    assert o["price_change"]["pct"] == pytest.approx(20 / 1010, abs=5e-5)
    assert o["price_change"]["covered_count"] == o["price_change"]["total_count"] == 1
    assert o["valuation"]["net_equity"] == pytest.approx(2030)  # 10 x 103 + 1,000


def test_quote_before_the_open(world):
    """08:00 in New York. Either ignore it or label it; never count two days."""
    setup_aaa(world, "2026-12-08", "2026-12-09T13:00:00Z")
    world.market.quote("AAA", "2026-12-09T12:59:00Z", 103.0)
    assert observed(world) in (
        (10, "2026-12-07", "2026-12-08", "close"),
        (20, "2026-12-08", "2026-12-09", "intraday"),
    )


def test_quote_after_the_close(world):
    """17:00 in New York: Tuesday's $101 close is final, a late trade is at $103."""
    setup_aaa(world, "2026-12-08", "2026-12-08T22:00:00Z")
    world.market.quote("AAA", "2026-12-08T21:58:00Z", 103.0)
    assert observed(world) in (
        (10, "2026-12-07", "2026-12-08", "close"),
        (20, "2026-12-08", "2026-12-08", "intraday"),
    )


def test_duplicate_bar_is_counted_once(world):
    """The second close arrives twice: still $101 against $100."""
    setup_aaa(world, "2026-12-08", "2026-12-09T13:00:00Z")
    bars = [(d.strftime("%Y-%m-%d"), p) for d, p in world.market.daily["AAA"].items()]
    world.market.close("AAA", bars + [bars[-1]])
    assert observed(world) == (10, "2026-12-07", "2026-12-08", "close")


@pytest.fixture
def uneven(world):
    """BBB stops a day before AAA, up $5 on its own last day. The fixture's
    value is the change over the last day both have, Friday to Monday."""
    setup_aaa(world, "2026-12-08", "2026-12-09T13:00:00Z")
    world.market.close("BBB", closes("2026-12-07", 50.0, 55.0, wave=2))
    world.db.edit(world.pid, holdings={**TEN, "BBB": {"shares": 10}})
    friday = world.market.daily["AAA"]["2026-12-04"]
    return pytest.approx(10 * (100 - friday) + 50, abs=0.01)  # AAA to $100, BBB 10 x 5


def test_overview_does_not_add_changes_of_different_days(world, uneven):
    c = data(world.overview())["price_change"]
    assert c["total_count"] == 2
    if c["amount_usd"] is None:
        assert c["unavailable_reason"] == "dates_differ"
    elif c["to_date"] == "2026-12-07":
        assert c["from_date"] == "2026-12-04" and c["amount_usd"] == uneven
    else:  # AAA alone, and it says so; never 10 + 50
        assert c["amount_usd"] == pytest.approx(10)
        assert c["covered_count"] == 1 and c["excluded"] == ["BBB"]


def test_score_does_not_add_changes_of_different_days(world, uneven):
    told = daily_pnl(world)
    assert told is None or told == pytest.approx(10) or told == uneven  # not 10 + 50


def test_a_single_close_has_no_change(world):
    setup_aaa(world, "2026-12-08", "2026-12-09T13:00:00Z")
    world.market.close("AAA", {"2026-12-08": 101.0})
    o = data(world.overview())
    assert o["price_change"]["amount_usd"] is None
    assert o["price_change"]["unavailable_reason"] == "no_prior_close"
    assert o["valuation"]["net_equity"] == pytest.approx(2010)


def test_a_change_is_typed_and_tested_at_the_same_prices(world):
    """Noon, AAA trades at $103 and last closed at $101. Today shows the trade;
    the test-a-change form has to show the close, which the comparison uses, or
    selling all that the form shows would be refused."""
    setup_aaa(world, "2026-12-08", "2026-12-09T17:00:00Z")
    world.market.quote("AAA", "2026-12-09T16:59:00Z", 103.0)
    live = data(world.overview())
    assert live["positions"][0]["market_value"] == 1030
    form = data(world.overview(prices="close"))
    assert form["positions"][0]["market_value"] == 1010
    assert (form["valuation"]["price_basis"], form["valuation"]["as_of"]) == ("close", "2026-12-08")
    sell_all = {"changes": [{"ticker": "AAA", "amount_usd": -1010}], "funding": "cash"}
    compared = data(world.compare(sell_all))
    assert compared["baseline"]["net_equity"] == form["valuation"]["net_equity"] == 2010
    assert compared["baseline"]["scenario_pnl_usd"] == form["scenario"]["pnl_usd"] == -101
    assert compared["plans"][0]["side"]["positions"] == []
