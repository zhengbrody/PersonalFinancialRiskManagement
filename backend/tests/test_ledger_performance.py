"""Realized P&L and account return. Expected values are worked out by hand in
the comments, not recomputed with the code under test."""

from datetime import date

import pytest

from backend.app.services import ledger_performance as lp


def ev(day, kind, ticker=None, qty=None, amount=None, contract=None):
    option_type, strike, expiry = contract or (None, None, None)
    return {
        "occurred_on": day,
        "kind": kind,
        "ticker": ticker,
        "quantity": qty,
        "price": None,
        "amount": amount,
        "option_type": option_type,
        "strike": strike,
        "expiry": expiry,
    }


CALL = ("call", 150, "2026-06-19")


def realized(*events):
    return lp.realized_pnl(lp.replay(events), [])


def totals(*events):
    result = realized(*events)
    assert result["excluded"] == []
    return {y["year"]: (y["stocks"], y["options"]) for y in result["years"]}


# ── realized P&L ─────────────────────────────────────────────────────────


def test_a_sale_takes_the_oldest_shares_first():
    # 10 @ $10, then 10 @ $20; sell 15 @ $30 → 10×(30−10) + 5×(30−20) = 250.
    assert totals(
        ev("2025-01-02", "buy", "AAPL", 10, -100),
        ev("2025-02-02", "buy", "AAPL", 10, -200),
        ev("2025-03-02", "sell", "AAPL", 15, 450),
    ) == {2025: (250.0, 0.0)}


def test_gains_belong_to_the_year_of_the_sale_newest_first():
    result = realized(
        ev("2024-01-02", "buy", "AAPL", 10, -100),
        ev("2024-06-02", "sell", "AAPL", 5, 40),  # 5×(8−10) = −10
        ev("2025-06-02", "sell", "AAPL", 5, 75),  # 5×(15−10) = +25
    )
    assert [(y["year"], y["total"]) for y in result["years"]] == [(2025, 25.0), (2024, -10.0)]


def test_nothing_sold_means_nothing_realized():
    assert realized(ev("2025-01-02", "buy", "AAPL", 10, -100)) == {"years": [], "excluded": []}


@pytest.mark.parametrize("buy_first", [True, False])
def test_same_day_order_does_not_change_the_result(buy_first):
    buy = ev("2025-03-02", "buy", "AAPL", 5, -150)  # $30
    sell = ev("2025-03-02", "sell", "AAPL", 10, 200)  # $20
    today = [buy, sell] if buy_first else [sell, buy]
    # The 10 sold are the ten bought at $10: +100, whatever the file's order.
    assert totals(ev("2025-01-02", "buy", "AAPL", 10, -100), *today) == {2025: (100.0, 0.0)}


def test_a_same_day_round_trip_recorded_sell_first_still_matches():
    assert totals(
        ev("2025-03-02", "sell", "AAPL", 5, 110),
        ev("2025-03-02", "buy", "AAPL", 5, -100),
    ) == {2025: (10.0, 0.0)}


def test_a_split_changes_the_share_count_not_the_money():
    # 10 @ $100 → 4:1 split adds 30 → 40 @ $25. Sell 20 @ $30: 20×5 = 100.
    assert totals(
        ev("2025-01-02", "buy", "NVDA", 10, -1000),
        ev("2025-02-02", "split", "NVDA", 30),
        ev("2025-03-02", "sell", "NVDA", 20, 600),
    ) == {2025: (100.0, 0.0)}


def test_a_reverse_split_arriving_as_a_removal_and_an_addition():
    # 100 @ $1; −100 then +10 → 10 @ $10. Sell 10 @ $12: +20.
    assert totals(
        ev("2025-01-02", "buy", "XYZ", 100, -100),
        ev("2025-02-02", "split", "XYZ", -100),
        ev("2025-02-02", "split", "XYZ", 10),
        ev("2025-03-02", "sell", "XYZ", 10, 120),
    ) == {2025: (20.0, 0.0)}


def test_a_split_applies_before_that_days_sale():
    assert totals(
        ev("2025-01-02", "buy", "NVDA", 10, -1000),
        ev("2025-02-02", "sell", "NVDA", 40, 1200),
        ev("2025-02-02", "split", "NVDA", 30),
    ) == {2025: (200.0, 0.0)}


def test_a_security_sold_without_its_purchase_is_left_out_and_named():
    result = realized(
        ev("2025-01-02", "buy", "AAPL", 1, -10),
        ev("2025-02-02", "sell", "AAPL", 1, 15),
        ev("2025-03-02", "sell", "TSLA", 4, 400),
    )
    assert result["excluded"] == [{"name": "TSLA", "reason": "history_starts_mid_position"}]
    assert [(y["year"], y["total"]) for y in result["years"]] == [(2025, 5.0)]


def test_selling_more_than_was_ever_bought_drops_the_whole_security():
    result = realized(
        ev("2025-01-02", "buy", "AAPL", 1, -10), ev("2025-02-02", "sell", "AAPL", 3, 45)
    )
    assert result["years"] == []
    assert result["excluded"][0]["reason"] == "history_starts_mid_position"


def test_transferred_shares_have_no_known_gain():
    result = realized(
        ev("2025-01-02", "shares_transferred_in", "AAPL", 1),
        ev("2025-02-02", "sell", "AAPL", 1, 15),
    )
    assert result["years"] == []
    assert result["excluded"] == [{"name": "AAPL", "reason": "cost_unknown"}]


def test_free_shares_cost_nothing_and_do_not_hide_the_rest_of_the_holding():
    # 1 free + 2 bought at 10. The free one goes first: 15 - 0, then 15 - 10.
    result = realized(
        ev("2025-01-02", "share_grant", "AAPL", 1),
        ev("2025-01-03", "buy", "AAPL", 2, -20),
        ev("2025-02-02", "sell", "AAPL", 2, 30),
    )
    assert result["excluded"] == []
    assert [(y["year"], y["stocks"]) for y in result["years"]] == [(2025, 20.0)]


@pytest.mark.parametrize("unstated", ["buy", "sell"])
def test_a_trade_with_no_stated_amount_has_no_known_gain(unstated):
    result = realized(
        ev("2025-01-02", "buy", "AAPL", 1, None if unstated == "buy" else -10),
        ev("2025-02-02", "sell", "AAPL", 1, None if unstated == "sell" else 15),
    )
    assert result["excluded"] == [{"name": "AAPL", "reason": "cost_unknown"}]


def test_shares_transferred_out_realize_nothing():
    assert (
        totals(
            ev("2025-01-02", "buy", "AAPL", 10, -100),
            ev("2025-02-02", "shares_transferred_out", "AAPL", 10),
        )
        == {}
    )


def test_options_are_totalled_apart_from_stocks():
    assert totals(
        ev("2025-01-02", "option_buy_to_open", "AAPL", 2, -300, CALL),
        ev("2025-02-02", "option_sell_to_close", "AAPL", 1, 250, CALL),  # 250−150
        ev("2025-01-02", "buy", "AAPL", 1, -10),
        ev("2025-02-02", "sell", "AAPL", 1, 15),
    ) == {2025: (5.0, 100.0)}


def test_a_short_option_bought_back():
    # Received 200, paid 80 to close: +120.
    assert totals(
        ev("2025-01-02", "option_sell_to_open", "AAPL", 1, 200, CALL),
        ev("2025-02-02", "option_buy_to_close", "AAPL", 1, -80, CALL),
    ) == {2025: (0.0, 120.0)}


@pytest.mark.parametrize(
    "opening,amount,expected",
    [("option_buy_to_open", -300, -300.0), ("option_sell_to_open", 200, 200.0)],
)
def test_expiry_settles_whichever_side_was_open(opening, amount, expected):
    assert totals(
        ev("2025-01-02", opening, "AAPL", 1, amount, CALL),
        ev("2026-06-19", "option_expired", "AAPL", None, None, CALL),
    ) == {2026: (0.0, expected)}


def test_partial_expiry_only_settles_what_expired():
    assert totals(
        ev("2025-01-02", "option_buy_to_open", "AAPL", 2, -300, CALL),
        ev("2026-06-19", "option_expired", "AAPL", 1, None, CALL),
    ) == {2026: (0.0, -150.0)}


def test_an_assigned_short_option_keeps_its_premium():
    assert totals(
        ev("2025-01-02", "option_sell_to_open", "AAPL", 1, 200, CALL),
        ev("2025-02-02", "option_assigned", "AAPL", 1, None, CALL),
    ) == {2025: (0.0, 200.0)}


def test_an_assignment_that_does_not_say_how_many_is_left_out():
    result = realized(
        ev("2025-01-02", "option_sell_to_open", "AAPL", 2, 200, CALL),
        ev("2025-02-02", "option_assigned", "AAPL", None, None, CALL),
    )
    assert result == {
        "years": [],
        "excluded": [{"name": "AAPL 2026-06-19 150 call", "reason": "quantity_unknown"}],
    }


@pytest.mark.parametrize("orphan_on", ["2025-01-02", "2025-04-02"])
def test_a_contract_left_out_is_left_out_on_both_sides(orphan_on):
    # +200 on the bought side, but a buy-to-close shows sales this file lacks.
    result = realized(
        ev("2025-02-02", "option_buy_to_open", "AAPL", 1, -500, CALL),
        ev("2025-03-02", "option_sell_to_close", "AAPL", 1, 700, CALL),
        ev(orphan_on, "option_buy_to_close", "AAPL", 1, -100, CALL),
    )
    assert result["years"] == [] and len(result["excluded"]) == 1


def test_an_expiry_with_no_opening_trade_is_left_out():
    assert realized(ev("2026-06-19", "option_expired", "AAPL", None, None, CALL))["excluded"]


def test_same_day_purchases_are_pooled_so_row_order_cannot_matter():
    # 10 @ $10 and 10 @ $20 on one day: $15 each. Sell 10 for $150: nothing made.
    buys = [ev("2025-03-02", "buy", "AAPL", 10, -100), ev("2025-03-02", "buy", "AAPL", 10, -200)]
    sell = ev("2025-03-02", "sell", "AAPL", 10, 150)
    for order in ([*buys, sell], [*buys[::-1], sell], [sell, *buys]):
        assert totals(*order) == {2025: (0.0, 0.0)}


def test_pooling_with_an_unstated_purchase_leaves_the_cost_unknown():
    result = realized(
        ev("2025-03-02", "buy", "AAPL", 10, -100),
        ev("2025-03-02", "buy", "AAPL", 10),
        ev("2025-04-02", "sell", "AAPL", 10, 150),
    )
    assert result["excluded"] == [{"name": "AAPL", "reason": "cost_unknown"}]


@pytest.mark.parametrize("expiry_first", [True, False])
def test_expiry_settles_what_that_days_trades_left(expiry_first):
    # 2 contracts cost 300. One sold for 100 (−50); the other expires (−150).
    day = [
        ev("2026-06-19", "option_expired", "AAPL", None, None, CALL),
        ev("2026-06-19", "option_sell_to_close", "AAPL", 1, 100, CALL),
    ]
    assert totals(
        ev("2025-01-02", "option_buy_to_open", "AAPL", 2, -300, CALL),
        *(day if expiry_first else day[::-1]),
    ) == {2026: (0.0, -200.0)}


def test_a_contract_opened_and_closed_the_same_day_in_either_order():
    opened = ev("2025-01-02", "option_sell_to_open", "AAPL", 1, 200, CALL)
    closed = ev("2025-01-02", "option_buy_to_close", "AAPL", 1, -80, CALL)
    assert totals(closed, opened) == totals(opened, closed) == {2025: (0.0, 120.0)}


def test_an_option_settled_in_cash_counts_the_cash():
    assert totals(
        ev("2025-01-02", "option_buy_to_open", "SPXW", 1, -1000, CALL),
        ev("2026-06-19", "option_exercised", "SPXW", 1, 5000, CALL),
    ) == {2026: (0.0, 4000.0)}


def test_a_security_that_does_not_add_up_to_the_holdings_is_left_out():
    events = [
        ev("2025-01-02", "buy", "AAPL", 5, -1000),
        ev("2025-02-02", "sell", "AAPL", 5, 1050),
        ev("2025-01-02", "buy", "MSFT", 1, -10),
        ev("2025-02-02", "sell", "MSFT", 1, 12),
    ]
    result = lp.realized_pnl(lp.replay(events), ["AAPL"])
    assert result["excluded"] == [{"name": "AAPL", "reason": "holdings_differ"}]
    assert [(y["year"], y["total"]) for y in result["years"]] == [(2025, 2.0)]


# ── account return ───────────────────────────────────────────────────────

TODAY = date(2026, 1, 1)
DEPOSIT = ev("2025-01-01", "deposit", amount=1000)
BUY = ev("2025-01-01", "buy", "AAPL", 10, -900)
AAPL = {"AAPL": {"shares": 10}}


def account(events, *, holdings=AAPL, saved_cash=100.0, equity=1100.0, today=TODAY):
    state = lp.replay(events)
    return lp.account_return(
        state,
        mismatched=lp.mismatches(state, holdings, today),
        saved_cash=saved_cash,
        price_account=lambda: equity,
        today=today,
    )


def test_one_deposit_held_for_a_year():
    # 1000 became 1100 in 365 days.
    result = account([DEPOSIT, BUY])
    assert result["available"] and result["reasons"] == []
    assert (result["gain"], result["return_on_deposits"]) == (100.0, pytest.approx(0.10))
    assert result["annualized_return"] == pytest.approx(0.10, abs=1e-6)
    assert (result["since"], result["deposited"]) == (date(2025, 1, 1), 1000.0)
    assert result["withdrawn"] == 0 and result["includes_free_shares"] is False


def test_a_deposit_is_not_a_return():
    """1,000 paid in and flat prices: nothing was earned."""
    result = account([DEPOSIT], holdings={}, saved_cash=1000.0, equity=1000.0)
    assert (result["gain"], result["return_on_deposits"]) == (0.0, 0.0)
    assert result["annualized_return"] == pytest.approx(0.0, abs=1e-9)


def test_the_gain_is_the_sum_of_its_parts_and_nothing_is_counted_twice():
    """10 shares at 50 split into 20 at 25. Five are sold at 30 and 15 are worth 28."""
    events = [
        DEPOSIT,
        ev("2025-01-02", "buy", "AAPL", 10, -500),
        ev("2025-03-03", "split", "AAPL", 10),
        ev("2025-04-01", "dividend", "AAPL", None, 20),
        ev("2025-04-02", "fee", amount=-5),
        ev("2025-05-01", "sell", "AAPL", 5, 150),
    ]
    cash = 1000 - 500 + 20 - 5 + 150
    result = account(
        events,
        holdings={"AAPL": {"shares": 15}},
        saved_cash=float(cash),
        equity=15 * 28.0 + cash,
    )
    (year,) = lp.realized_pnl(lp.replay(events), [])["years"]
    realized, unrealized = year["total"], 15 * (28.0 - 25.0)
    assert realized == 25.0
    assert result["gain"] == realized + unrealized + 20 - 5 == 85.0


def test_a_late_large_deposit_does_not_make_the_percentage_absurd():
    # 500 long ago, 20000 last month, worth 18000: 2500 of 20500 lost, 12.2%.
    result = account(
        [ev("2023-01-03", "deposit", amount=500), ev("2025-12-01", "deposit", amount=20000)],
        holdings={},
        saved_cash=20500.0,
        equity=18000.0,
    )
    assert result["gain"] == -2500.0
    assert result["return_on_deposits"] == pytest.approx(-2500 / 20500)
    assert result["since"] == date(2023, 1, 3)
    assert result["annualized_return"] is None


def test_the_yearly_rate_weighs_money_by_how_long_it_was_there():
    # 1000 for two years and 1000 for one, worth 2300: 1000(1+r)² + 1000(1+r).
    # At 9.7%: 1203.4 + 1097 = 2300.4; at 9.6%: 1201.2 + 1096 = 2297.2.
    result = account(
        [
            ev("2024-01-02", "deposit", amount=1000),
            BUY,
            ev("2025-01-01", "deposit", amount=1000),
        ],
        saved_cash=1100.0,
        equity=2300.0,
    )
    assert 0.096 < result["annualized_return"] < 0.097


@pytest.mark.parametrize("start,given", [("2025-01-01", True), ("2025-01-02", False)])
def test_under_a_year_is_not_extrapolated_to_one(start, given):
    result = account([ev(start, "deposit", amount=1000), {**BUY, "occurred_on": start}])
    assert (result["annualized_return"] is not None) is given


def test_money_taken_out_is_not_a_loss():
    result = account(
        [DEPOSIT, ev("2025-07-02", "withdrawal", amount=-500)],
        holdings={},
        saved_cash=500.0,
        equity=500.0,
    )
    assert (result["deposited"], result["withdrawn"], result["gain"]) == (1000.0, 500.0, 0.0)
    assert result["annualized_return"] == pytest.approx(0.0, abs=1e-9)


def test_a_deposit_that_bounced_was_neither_put_in_nor_taken_out():
    """5,000 arrived and was returned. Only the 1,000 that stayed is the base:
    counted as a withdrawal it would read as 100 made on 6,000."""
    bounced = [
        ev("2025-03-01", "deposit", amount=5000),
        ev("2025-03-04", "deposit", amount=-5000),
    ]
    result = account([DEPOSIT, BUY, *bounced])
    assert (result["deposited"], result["withdrawn"]) == (1000.0, 0.0)
    assert (result["gain"], result["return_on_deposits"]) == (100.0, pytest.approx(0.10))
    # Nor does it touch the yearly rate, or make the money look younger than it
    # is and withhold the rate.
    assert result["annualized_return"] == pytest.approx(0.10, abs=1e-6)


def test_money_that_bounced_neither_starts_the_clock_nor_ages_the_deposits():
    """5,000 came and went in 2023, but the 1,000 invested has been here for
    two months: "since" is its date, and there is no yearly rate to give."""
    bounced = [
        ev("2023-01-01", "deposit", amount=5000),
        ev("2023-01-08", "deposit", amount=-5000),
    ]
    start = "2025-11-01"
    result = account([*bounced, dict(DEPOSIT, occurred_on=start), dict(BUY, occurred_on=start)])
    assert (str(result["since"]), result["annualized_return"]) == (start, None)
    assert result["return_on_deposits"] == pytest.approx(0.10)


def test_deposits_that_cancel_to_the_cent_leave_nothing_to_measure_from():
    # In floating point 979.81 + 1593.14 − 2572.95 is not quite zero, and the
    # free share would show a return of trillions of percent.
    events = [
        ev("2025-01-01", "deposit", amount=979.81),
        ev("2025-01-02", "deposit", amount=1593.14),
        ev("2025-01-05", "deposit", amount=-2572.95),
        ev("2025-01-06", "share_grant", "AAPL", 10),
    ]
    assert withheld(account(events, saved_cash=0.0)) == ["no_deposits"]


def test_a_change_that_was_not_applied_withholds_the_return_and_hides_that_holdings_gain():
    """100 shares bought for 900, an exchange the file does not explain, then 5
    sold for 500. As if nothing had happened, that is a gain of 455."""
    events = [
        DEPOSIT,
        ev("2025-01-01", "buy", "HALF", 100, -900),
        ev("2025-02-03", "unapplied_change", "HALF"),
        ev("2025-03-03", "sell", "HALF", 5, 500),
        ev("2025-03-03", "buy", "OTHR", 1, -10),
        ev("2025-04-03", "sell", "OTHR", 1, 15),
    ]
    state = lp.replay(events)
    result = lp.realized_pnl(state, [])
    assert [y["total"] for y in result["years"]] == [5.0]
    assert result["excluded"] == [{"name": "HALF", "reason": "change_not_applied"}]
    saved = account(events, holdings={"HALF": {"shares": 95}}, saved_cash=605.0)
    assert withheld(saved) == ["change_not_applied"]
    # A change the file ties to no ticker is still a change.
    unnamed = account([DEPOSIT, BUY, ev("2025-02-03", "unapplied_change")])
    assert withheld(unnamed) == ["change_not_applied"]


def test_a_withdrawal_that_was_cancelled_never_left():
    result = account(
        [
            DEPOSIT,
            BUY,
            ev("2025-05-01", "withdrawal", amount=-50),
            ev("2025-05-02", "withdrawal", amount=50),
        ]
    )
    assert (result["deposited"], result["withdrawn"], result["gain"]) == (1000.0, 0.0, 100.0)


def test_a_broker_bonus_is_gain_not_money_put_in():
    result = account([DEPOSIT, BUY, ev("2025-06-01", "bonus", amount=25)], saved_cash=125.0, equity=1125.0)  # fmt: skip
    assert result["ledger_cash"] == 125.0
    assert (result["deposited"], result["gain"]) == (1000.0, 125.0)


@pytest.mark.parametrize("equity,expected", [(800.0, -0.2), (-50.0, -1.05)])
def test_a_loss_is_reported_as_one(equity, expected):
    assert account([DEPOSIT, BUY], equity=equity)["return_on_deposits"] == pytest.approx(expected)


def test_a_near_total_loss_and_a_huge_gain_both_have_a_yearly_rate():
    assert account([DEPOSIT, BUY], equity=1.0)["annualized_return"] == pytest.approx(-0.999)
    assert account([DEPOSIT, BUY], equity=100_000.0)["annualized_return"] == pytest.approx(99.0)


def test_flows_that_fit_two_yearly_rates_are_given_neither():
    # 100 in, 230 out, 132 in: both 10% and 20% a year leave exactly nothing,
    # so being worth 0 fits both.
    result = account(
        [
            ev("2024-01-02", "deposit", amount=100),
            ev("2025-01-01", "withdrawal", amount=-230),
            ev("2025-01-01", "deposit", amount=0.01),
        ],
        holdings={},
        saved_cash=-129.99,
        equity=-132.0,
    )
    assert result["available"]
    assert result["annualized_return"] is None


def withheld(result):
    assert not result["available"]
    assert result["gain"] is None and result["since"] is None
    assert result["return_on_deposits"] is None and result["annualized_return"] is None
    return result["reasons"]


def test_holdings_that_differ_from_the_history_withhold_the_return_and_are_named():
    result = account([DEPOSIT, BUY], holdings={"AAPL": {"shares": 9}, "MSFT": {"shares": 1}})
    assert withheld(result) == ["holdings_differ"]
    assert result["mismatched"] == ["AAPL", "MSFT"]


def test_a_position_only_the_history_has_is_a_mismatch_too():
    assert account([DEPOSIT, BUY], holdings={})["mismatched"] == ["AAPL"]


@pytest.mark.parametrize(
    "today,open_ended", [(date(2026, 6, 20), True), (date(2026, 6, 19), False)]
)
def test_an_option_left_open_past_its_expiry_is_a_mismatch(today, open_ended):
    opened = ev("2025-01-01", "option_buy_to_open", "AAPL", 1, -50, CALL)
    saved = {"X": {**SAVED_CALL, "option_side": "long"}}
    result = account([DEPOSIT, opened], holdings=saved, saved_cash=950.0, today=today)
    assert bool(result["mismatched"]) is open_ended


def test_cash_that_differs_withholds_the_return_and_both_figures_are_given():
    result = account([DEPOSIT, BUY], saved_cash=400.0)
    assert withheld(result) == ["cash_differs"]
    assert (result["ledger_cash"], result["saved_cash"]) == (100.0, 400.0)


@pytest.mark.parametrize(
    "off,deposit,fine", [(20, 1000, True), (30, 1000, False), (90, 20000, True)]
)
def test_small_cash_differences_still_reconcile(off, deposit, fine):
    # $25, or half a percent of what was put in.
    events = [ev("2025-01-01", "deposit", amount=deposit)]
    result = account(events, holdings={}, saved_cash=deposit + off)
    assert result["available"] is fine


def test_dividends_interest_and_fees_are_part_of_the_cash():
    result = account(
        [
            DEPOSIT,
            BUY,
            ev("2025-03-01", "dividend", "AAPL", None, 200),
            ev("2025-03-01", "margin_interest", amount=-30),
            ev("2025-03-01", "fee", amount=-20),
        ],
        saved_cash=250.0,
    )
    assert result["ledger_cash"] == 250.0 and result["available"]


SAVED_CALL = {
    "shares": 1,
    "option_side": "short",
    "option_type": "call",
    "underlying": "AAPL",
    "strike": 150,
    "expiry": "2026-06-19",
}


def test_saved_option_positions_are_reconciled_with_direction():
    opened = ev("2025-01-01", "option_sell_to_open", "AAPL", 1, 50, ("call", 150.0, "2026-06-19"))
    short = {"AAPL260619C00150000": SAVED_CALL}
    assert account([DEPOSIT, opened], holdings=short, saved_cash=1050.0)["available"]
    long = {"X": {**SAVED_CALL, "option_side": "long"}}
    assert withheld(account([DEPOSIT, opened], holdings=long, saved_cash=1050.0)) == [
        "holdings_differ"
    ]


@pytest.mark.parametrize(
    "events,overrides,reason",
    [
        ([BUY], {"saved_cash": -900.0}, "no_deposits"),
        (
            [DEPOSIT, ev("2025-01-02", "shares_transferred_in", "AAPL", 10)],
            {"saved_cash": 1000.0},
            "shares_transferred",
        ),
        (
            [DEPOSIT, BUY, ev("2025-01-02", "shares_transferred_out", "AAPL", 10)],
            {"holdings": {}},
            "shares_transferred",
        ),
        ([DEPOSIT, ev("2025-01-01", "buy", "AAPL", 10)], {"saved_cash": 1000.0}, "cash_not_stated"),
        (
            [DEPOSIT, ev("2025-01-01", "option_buy_to_open", "AAPL", 1, None, CALL)],
            {"saved_cash": 1000.0, "holdings": {"X": {**SAVED_CALL, "option_side": "long"}}},
            "cash_not_stated",
        ),
        ([DEPOSIT, BUY], {"equity": None}, "not_priced"),
    ],
)
def test_each_gap_withholds_the_return(events, overrides, reason):
    assert withheld(account(events, **overrides)) == [reason]


def test_nothing_is_priced_when_the_return_is_already_ruled_out():
    lp.account_return(
        lp.replay([BUY]),
        mismatched=[],
        saved_cash=-900.0,
        price_account=lambda: pytest.fail("priced for nothing"),
        today=TODAY,
    )


def test_free_shares_are_disclosed_as_part_of_the_gain():
    result = account([DEPOSIT, ev("2025-01-02", "share_grant", "AAPL", 10)], saved_cash=1000.0)
    assert result["available"] and result["includes_free_shares"] is True


def test_the_percentage_is_of_everything_put_in_even_after_a_withdrawal():
    # 1000 in, 500 out, 600 left: 100 made on the 1000.
    result = account(
        [DEPOSIT, ev("2025-07-02", "withdrawal", amount=-500)],
        holdings={},
        saved_cash=500.0,
        equity=600.0,
    )
    assert (result["gain"], result["return_on_deposits"]) == (100.0, pytest.approx(0.1))


def test_two_deposits_on_one_day_both_count():
    result = account([DEPOSIT, DEPOSIT, BUY], saved_cash=1100.0, equity=2200.0)
    assert result["annualized_return"] == pytest.approx(0.10, abs=1e-6)


def test_a_split_of_shares_the_history_never_saw_is_left_out():
    result = realized(
        ev("2025-01-02", "split", "NVDA", 30), ev("2025-02-02", "sell", "NVDA", 30, 600)
    )
    assert result["years"] == []
    assert result["excluded"] == [{"name": "NVDA", "reason": "history_starts_mid_position"}]


def test_granted_shares_sold_the_same_day_are_all_gain_not_oversold():
    result = realized(
        ev("2025-01-02", "sell", "AAPL", 1, 15), ev("2025-01-02", "share_grant", "AAPL", 1)
    )
    assert result["excluded"] == []
    assert result["years"][0]["stocks"] == 15.0
