"""One valuation for the overview, the score and the snapshots.

Wednesday 16 Dec 2026 unless a case says otherwise. Expected values are hand
arithmetic: 10 shares, closes 100 (Mon) and 101 (Tue), then 103 intraday.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from backend.app.services.account_valuation import value_account
from backend.app.services.market_data import LatestPrice

NOON_WED = datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)  # 12:00 in New York
MON, TUE, WED = "2026-12-14", "2026-12-15", "2026-12-16"


def price(ticker, closes, *, quote=None, at=None):
    closes = tuple(closes)
    return LatestPrice(
        ticker=ticker,
        price=quote if quote is not None else closes[-1][1],
        as_of=closes[-1][0] if closes else WED,
        source="yfinance",
        quote_time=at,
        closes=closes,
        close_source="massive",
    )


def value(holdings, *rows, now=NOON_WED, options=None, cash=0.0, loan=0.0):
    return value_account(
        holdings,
        prices={row.ticker: row for row in rows},
        option_values=options or {},
        cash=cash,
        margin_loan=loan,
        now=now,
    )


TEN = {"AAA": {"shares": 10}}


def test_the_move_so_far_today_starts_at_yesterdays_close():
    result = value(TEN, price("AAA", [(MON, 100), (TUE, 101)], quote=103, at=NOON_WED))
    assert result.change.amount == 20
    assert (result.change.from_date, result.change.to_date) == (TUE, WED)
    assert (result.basis, result.quote_time) == ("intraday", NOON_WED)
    assert result.net_equity == 1030


def test_without_a_later_price_it_is_the_last_two_closes():
    result = value(TEN, price("AAA", [(MON, 100), (TUE, 101)]))
    assert result.change.amount == 10
    assert (result.change.from_date, result.change.to_date) == (MON, TUE)
    assert (result.basis, result.quote_time) == ("close", None)


def test_a_price_without_a_verified_time_is_not_used():
    result = value(TEN, price("AAA", [(MON, 100), (TUE, 101)], quote=103, at=None))
    assert (result.change.amount, result.net_equity, result.basis) == (10, 1010, "close")


@pytest.mark.parametrize(
    "now,at",
    [
        # Before the open the newest trade is still Tuesday's.
        (datetime(2026, 12, 16, 13, 0, tzinfo=timezone.utc), (2026, 12, 15, 20, 59)),
        # A clock ahead of ours is not a verified time.
        (NOON_WED, (2026, 12, 16, 18, 0)),
    ],
)
def test_a_trade_already_covered_by_a_close_or_from_the_future_is_ignored(now, at):
    at = datetime(*at, tzinfo=timezone.utc)
    result = value(TEN, price("AAA", [(MON, 100), (TUE, 101)], quote=103, at=at), now=now)
    assert (result.change.amount, result.basis) == (10, "close")


def test_monday_is_compared_with_friday_across_a_weekend_and_a_holiday():
    # Tue 8 Sep 2026 follows Labor Day; the last close is Fri 4 Sep.
    now = datetime(2026, 9, 8, 15, 0, tzinfo=timezone.utc)
    row = price("AAA", [("2026-09-03", 90), ("2026-09-04", 100)], quote=103, at=now)
    result = value(TEN, row, now=now)
    assert (result.change.amount, result.change.from_date) == (30, "2026-09-04")


def test_a_bar_still_trading_is_not_a_close():
    closes = [(MON, 100), (TUE, 101), (WED, 102)]
    assert value(TEN, price("AAA", closes)).change.to_date == TUE
    after_close = datetime(2026, 12, 16, 21, 21, tzinfo=timezone.utc)  # 16:21, winter time
    assert value(TEN, price("AAA", closes), now=after_close).change.to_date == WED


def test_the_final_close_replaces_the_last_trade_of_the_day():
    evening = datetime(2026, 12, 16, 23, 0, tzinfo=timezone.utc)
    traded = datetime(2026, 12, 16, 20, 59, tzinfo=timezone.utc)
    row = price("AAA", [(TUE, 101), (WED, 104)], quote=103, at=traded)
    result = value(TEN, row, now=evening)
    assert (result.net_equity, result.change.amount, result.basis) == (1040, 30, "close")


def test_a_missed_session_is_not_a_one_day_move():
    row = price("AAA", [("2026-12-11", 90), (MON, 100)], quote=103, at=NOON_WED)
    result = value(TEN, row)
    assert result.net_equity == 1030
    assert (result.change.amount, result.change.unavailable) == (None, "no_prior_close")


def test_one_day_for_every_stock():
    """BBB has no trade today, so AAA's live price is not added to its close."""
    holdings = {"AAA": {"shares": 10}, "BBB": {"shares": 1}}
    result = value(
        holdings,
        price("AAA", [(MON, 100), (TUE, 101)], quote=103, at=NOON_WED),
        price("BBB", [(MON, 50), (TUE, 52)]),
    )
    assert (result.change.amount, result.change.to_date) == (12, TUE)
    assert result.net_equity == 1010 + 52


def test_a_lagging_holding_keeps_its_close_and_leaves_the_change():
    holdings = {"AAA": {"shares": 10}, "OLD": {"shares": 1}}
    result = value(
        holdings,
        price("AAA", [(MON, 100), (TUE, 101)]),
        price("OLD", [("2026-12-09", 40), ("2026-12-10", 41)]),
    )
    assert result.net_equity == 1010 + 41
    assert result.as_of == "2026-12-10"  # only as recent as its oldest input
    assert (result.change.amount, result.change.excluded) == (10, ("OLD",))


def test_a_move_of_a_small_part_of_the_stocks_is_not_shown_as_the_holdings():
    holdings = {"AAA": {"shares": 1}, "OLD": {"shares": 10}}
    result = value(
        holdings,
        price("AAA", [(MON, 100), (TUE, 101)]),
        price("OLD", [("2026-12-09", 400), ("2026-12-10", 410)]),
    )
    assert (result.change.amount, result.change.unavailable) == (None, "dates_differ")


def test_a_stock_with_one_close_has_a_value_but_no_change():
    result = value(TEN, price("AAA", [(TUE, 101)]))
    assert result.net_equity == 1010
    assert (result.change.amount, result.change.unavailable) == (None, "no_prior_close")


def test_duplicate_closes_for_one_day_count_once():
    result = value(TEN, price("AAA", [(MON, 100), (TUE, 99), (TUE, 101)]))
    assert result.change.amount == 10


# ── unknown is not zero ──────────────────────────────────────────────

CALL = {
    "asset_type": "option",
    "shares": 1,
    "option_side": "short",
    "option_type": "call",
    "underlying": "AAA",
    "strike": 110,
    "expiry": "2027-01-15",
}
FLAT = [(MON, 100), (TUE, 100)]


def test_no_options_a_worthless_option_and_an_unpriced_one_are_three_answers():
    none = value(TEN, price("AAA", FLAT), cash=500, loan=200)
    worthless = value({**TEN, "C1": CALL}, price("AAA", FLAT), options={"C1": 0.0}, cash=500)
    unknown = value({**TEN, "C1": CALL}, price("AAA", FLAT), options={"C1": None}, cash=500)
    assert (none.option_value, none.net_equity) == (0, 1300)
    assert (worthless.option_value, worthless.net_equity) == (0, 1500)
    assert (unknown.option_value, unknown.net_equity, unknown.gross_assets) == (None, None, None)
    assert unknown.known_value == 1500
    assert [(h.ticker, h.gap) for h in unknown.gaps] == [("C1", "option_unpriced")]


def test_a_written_option_is_subtracted():
    result = value({**TEN, "C1": CALL}, price("AAA", FLAT), options={"C1": -250.0})
    assert result.net_equity == 750
    assert result.change.excluded == ("C1",)  # no earlier price for the contract


@pytest.mark.parametrize(
    "ticker,holding,closes,gap",
    [
        ("ZZZ", {"shares": 1}, None, "no_price"),
        ("ZZZ", {"shares": 1}, [("2026-12-01", 5.0)], "stale_price"),
        ("ZZZ", {}, FLAT, "invalid_quantity"),
        ("ZZZ", {"shares": -3}, FLAT, "invalid_quantity"),
        ("ZZZ", {"shares": float("nan")}, FLAT, "invalid_quantity"),
        ("0700.HK", {"shares": 1}, FLAT, "unsupported_asset"),
        ("ZZZ", {"shares": 1, "currency": "EUR"}, FLAT, "unsupported_asset"),
        ("CASH", {"shares": 5000, "asset_type": "cash"}, FLAT, "unsupported_asset"),
    ],
)
def test_a_holding_that_cannot_be_valued_is_a_named_gap(ticker, holding, closes, gap):
    rows = [price("AAA", FLAT)] + ([price(ticker, closes)] if closes else [])
    result = value({**TEN, ticker: holding}, *rows, cash=100)
    assert [(h.ticker, h.gap) for h in result.gaps] == [(ticker, gap)]
    assert result.net_equity is None
    assert result.known_value == 1100


def test_a_week_old_price_still_counts_and_an_older_one_does_not():
    assert value(TEN, price("AAA", [("2026-12-09", 5)])).net_equity == 50
    assert value(TEN, price("AAA", [("2026-12-08", 5)])).net_equity is None


def test_rows_with_no_shares_are_ignored_and_share_classes_are_supported():
    result = value(
        {"BRK.B": {"shares": 2}, "GONE": {"shares": 0}}, price("BRK.B", [(MON, 5), (TUE, 6)])
    )
    assert [h.ticker for h in result.holdings] == ["BRK.B"]
    assert (result.net_equity, result.change.amount) == (Decimal(12), 2)


# ── coins: a UTC day, valued on the stocks' session ────────────────

THU, FRI, SAT, SUN = "2026-12-17", "2026-12-18", "2026-12-19", "2026-12-20"


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def test_a_coin_is_valued_on_the_session_the_stocks_are_valued_on():
    """Sunday: Saturday's coin bar is final but no session; a weekend trade is
    no session either. Both are valued at Friday's close."""
    now = utc(2026, 12, 20, 12, 0)
    result = value(
        {"AAA": {"shares": 10}, "BTC-USD": {"shares": 0.5}},
        price("AAA", [(THU, 100), (FRI, 102)]),
        price(
            "BTC-USD",
            [(THU, 60000), (FRI, 62000), (SAT, 70000)],
            quote=71000,
            at=utc(2026, 12, 20, 11, 0),
        ),
        now=now,
    )
    coin = {h.ticker: h for h in result.holdings}["BTC-USD"]
    assert (coin.price, coin.price_as_of, coin.asset_class) == (62000, FRI, "crypto")
    assert (result.basis, result.as_of) == ("close", FRI)
    assert (result.change.from_date, result.change.to_date) == (THU, FRI)
    assert result.net_equity == Decimal("1020") + Decimal("31000")


def test_a_coin_missing_the_sessions_close_falls_back_to_a_session_not_the_weekend():
    """No Friday bar (it happens): the newest session close is Thursday's. The
    final Saturday bar and a Sunday trade are no session, so neither is used."""
    now = utc(2026, 12, 20, 12, 0)
    result = value(
        {"AAA": {"shares": 10}, "BTC-USD": {"shares": 1}},
        price("AAA", [(THU, 100), (FRI, 102)]),
        price("BTC-USD", [(THU, 60000), (SAT, 70000)], quote=71000, at=utc(2026, 12, 20, 11, 0)),
        now=now,
    )
    coin = {h.ticker: h for h in result.holdings}["BTC-USD"]
    assert (coin.price, coin.price_as_of) == (60000, THU)


def test_a_coin_bar_still_running_is_not_a_close():
    """17:00 in New York: Wednesday's stock close is in, but the coin's
    Wednesday runs until midnight UTC. Both are valued on Tuesday."""
    now = utc(2026, 12, 16, 22, 0)
    result = value(
        {"AAA": {"shares": 10}, "BTC-USD": {"shares": 1}},
        price("AAA", [(MON, 100), (TUE, 101), (WED, 104)]),
        price("BTC-USD", [(MON, 60000), (TUE, 61000), (WED, 99000)]),
        now=now,
    )
    coin = {h.ticker: h for h in result.holdings}["BTC-USD"]
    assert (coin.price, coin.price_as_of) == (61000, TUE)
    assert result.change.to_date == TUE


def test_mondays_move_carries_the_coins_weekend():
    """Monday 20:00 in New York is Tuesday in UTC, so Monday's coin bar is
    final. The move is Friday's close to Monday's, weekend included."""
    now = utc(2026, 12, 15, 1, 0)
    fri, sat, sun, mon = "2026-12-11", "2026-12-12", "2026-12-13", "2026-12-14"
    result = value(
        {"BTC-USD": {"shares": 0.12345678}},
        price("BTC-USD", [(fri, 100), (sat, 105), (sun, 110), (mon, 120)]),
        now=now,
    )
    assert (result.change.from_date, result.change.to_date) == (fri, mon)
    assert result.change.amount == Decimal("0.12345678") * 20


def test_a_coin_trade_during_a_session_is_used_like_a_stock_trade():
    result = value(
        {"BTC-USD": {"shares": 1}},
        price("BTC-USD", [(MON, 60000), (TUE, 61000)], quote=61500, at=utc(2026, 12, 16, 16, 30)),
    )
    assert (result.basis, result.net_equity, result.change.amount) == ("intraday", 61500, 500)


def test_a_coin_that_is_not_listed_is_a_named_gap_and_the_total_is_unknown():
    result = value(
        {
            "AAA": {"shares": 10},
            "FOO-USD": {"shares": 3, "asset_type": "crypto"},
            "BTC-USD": {"shares": 1, "asset_type": "equity"},  # the pair decides
        },
        price("AAA", [(MON, 100), (TUE, 101)]),
        price("FOO-USD", [(MON, 1), (TUE, 1)]),
        price("BTC-USD", [(MON, 60000), (TUE, 61000)]),
    )
    rows = {h.ticker: h for h in result.holdings}
    assert (rows["FOO-USD"].gap, rows["FOO-USD"].asset_class) == ("unsupported_asset", "crypto")
    assert (rows["BTC-USD"].asset_class, rows["BTC-USD"].value) == ("crypto", 61000)
    assert result.net_equity is None
