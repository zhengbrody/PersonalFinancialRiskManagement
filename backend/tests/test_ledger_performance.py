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
    return lp.realized_pnl(lp.replay(events))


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


@pytest.mark.parametrize("kind", ["share_grant", "shares_transferred_in"])
def test_shares_that_arrived_without_a_price_have_no_known_gain(kind):
    result = realized(ev("2025-01-02", kind, "AAPL", 1), ev("2025-02-02", "sell", "AAPL", 1, 15))
    assert result["years"] == []
    assert result["excluded"] == [{"name": "AAPL", "reason": "cost_unknown"}]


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


def test_an_expiry_with_no_opening_trade_is_left_out():
    assert realized(ev("2026-06-19", "option_expired", "AAPL", None, None, CALL))["excluded"]


# ── account return ───────────────────────────────────────────────────────

TODAY = date(2026, 1, 1)
DEPOSIT = ev("2025-01-01", "deposit", amount=1000)
BUY = ev("2025-01-01", "buy", "AAPL", 10, -900)
AAPL = {"AAPL": {"shares": 10}}


def account(events, *, holdings=AAPL, cash=100.0, loan=0.0, equity=1100.0, today=TODAY):
    return lp.account_return(
        lp.replay(events),
        holdings=holdings,
        cash_balance=cash,
        margin_loan=loan,
        net_equity=equity,
        today=today,
    )


def test_one_deposit_held_for_a_year():
    # 1000 became 1100 in 365 days: 10%.
    result = account([DEPOSIT, BUY])
    assert result["available"] and result["reasons"] == []
    assert result["gain"] == 100.0
    assert result["since"] == date(2025, 1, 1)
    assert result["period_return"] == pytest.approx(0.10, abs=1e-6)
    assert result["annualized_return"] == pytest.approx(0.10, abs=1e-6)


def test_money_added_late_is_not_mistaken_for_a_gain():
    # 1000 for the year and 1000 for its last 73 days (a fifth of it), worth 2000.
    result = account(
        [DEPOSIT, BUY, ev("2025-10-20", "deposit", amount=1000)], cash=1100.0, equity=2000.0
    )
    assert result["gain"] == 0.0
    assert result["period_return"] == pytest.approx(0.0, abs=1e-9)


def test_the_return_weighs_money_by_how_long_it_was_there():
    # 1000(1+r) + 1000(1+r)^0.2 = 2100. At r=8.2%: 1082 + 1015.89 = 2097.9;
    # at r=8.4%: 1084 + 1016.26 = 2100.3. So r is between them.
    result = account(
        [DEPOSIT, BUY, ev("2025-10-20", "deposit", amount=1000)], cash=1100.0, equity=2100.0
    )
    assert 0.082 < result["annualized_return"] < 0.084


def test_a_withdrawal_counts_as_money_received_not_lost():
    # 1000 in; 500 out at mid-year; 500 left: nothing gained or lost.
    result = account(
        [DEPOSIT, ev("2025-07-02", "withdrawal", amount=-500)],
        holdings={},
        cash=500.0,
        equity=500.0,
    )
    assert result["net_contributions"] == 500.0
    assert result["gain"] == 0.0
    assert result["period_return"] == pytest.approx(0.0, abs=1e-9)


def test_a_loss_is_reported_as_one():
    result = account([DEPOSIT, BUY], equity=800.0)
    assert result["gain"] == -200.0
    assert result["period_return"] == pytest.approx(-0.20, abs=1e-6)


def test_a_part_year_return_is_not_extrapolated_to_a_full_year():
    # Half of 2025-01-01..2026-01-01 and 10% up: 10%, not 21% a year.
    result = account([DEPOSIT, BUY], today=date(2025, 7, 2))
    assert result["period_return"] == pytest.approx(0.10, abs=1e-6)
    assert result["annualized_return"] is None


def withheld(result):
    assert not result["available"]
    assert result["gain"] is result["period_return"] is result["annualized_return"] is None
    return result["reasons"]


def test_holdings_that_differ_from_the_history_withhold_the_return_and_are_named():
    result = account([DEPOSIT, BUY], holdings={"AAPL": {"shares": 9}, "MSFT": {"shares": 1}})
    assert withheld(result) == ["holdings_differ"]
    assert result["mismatched"] == ["AAPL", "MSFT"]


def test_cash_that_differs_withholds_the_return_and_both_figures_are_given():
    result = account([DEPOSIT, BUY], cash=400.0)
    assert withheld(result) == ["cash_differs"]
    assert (result["ledger_cash"], result["saved_cash"]) == (100.0, 400.0)


def test_small_cash_differences_still_reconcile():
    assert account([DEPOSIT, BUY], cash=120.0)["available"]
    assert not account([DEPOSIT, BUY], cash=130.0)["available"]


def test_a_margin_loan_is_negative_cash():
    # 1000 in, 1500 of stock: 500 borrowed.
    result = account(
        [DEPOSIT, ev("2025-01-01", "buy", "AAPL", 10, -1500)], cash=0.0, loan=500.0, equity=1100.0
    )
    assert result["available"]


def test_dividends_interest_and_fees_are_part_of_the_cash():
    result = account(
        [
            DEPOSIT,
            BUY,
            ev("2025-03-01", "dividend", "AAPL", None, 200),
            ev("2025-03-01", "margin_interest", amount=-30),
            ev("2025-03-01", "fee", amount=-20),
        ],
        cash=250.0,
    )
    assert result["ledger_cash"] == 250.0 and result["available"]


def test_saved_option_positions_are_reconciled_with_direction():
    opened = ev("2025-01-01", "option_sell_to_open", "AAPL", 1, 50, ("call", 150.0, "2026-06-19"))
    saved = {
        "AAPL260619C00150000": {
            "shares": 1,
            "option_side": "short",
            "option_type": "call",
            "underlying": "AAPL",
            "strike": 150,
            "expiry": "2026-06-19",
        }
    }
    assert account([DEPOSIT, opened], holdings=saved, cash=1050.0)["available"]
    long = {"X": {**saved["AAPL260619C00150000"], "option_side": "long"}}
    assert withheld(account([DEPOSIT, opened], holdings=long, cash=1050.0)) == ["holdings_differ"]


@pytest.mark.parametrize(
    "events,overrides,reason",
    [
        ([BUY], {"cash": 0.0, "loan": 900.0}, "no_deposits"),
        (
            [DEPOSIT, ev("2025-01-02", "shares_transferred_in", "AAPL", 10)],
            {"cash": 1000.0},
            "shares_transferred",
        ),
        ([DEPOSIT, ev("2025-01-01", "buy", "AAPL", 10)], {"cash": 1000.0}, "cash_not_stated"),
        ([DEPOSIT, BUY], {"equity": None}, "not_priced"),
        ([DEPOSIT, BUY], {"equity": -5.0}, "no_equity"),
        ([DEPOSIT, BUY], {"today": date(2025, 1, 30)}, "too_short"),
    ],
)
def test_each_gap_withholds_the_return(events, overrides, reason):
    assert withheld(account(events, **overrides)) == [reason]


def test_flows_with_no_single_rate_are_not_given_one():
    # −100, +230, −132: both 10% and 20% satisfy it.
    events = [
        ev("2024-01-02", "deposit", amount=100),
        ev("2025-01-01", "withdrawal", amount=-230),
        ev("2026-01-01", "deposit", amount=132),
    ]
    assert (
        lp._money_weighted_rate(
            [(date(2024, 1, 2), 100.0), (date(2025, 1, 1), -230.0)], -132.0, date(2026, 1, 1)
        )
        is None
    )
    assert lp.replay(events).cash == 2.0


def test_no_saved_events_says_so_rather_than_zero():
    result = account([], holdings={}, cash=0.0, equity=None)
    assert "no_deposits" in withheld(result)
    assert result["since"] is None
