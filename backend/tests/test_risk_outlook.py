"""Risk outlook: expected values are worked out by hand, in the comments."""

from __future__ import annotations

import pytest

from backend.app.services.margin import has_unpriced_holding, margin_unavailable_reason
from backend.app.services.risk_outlook import build_risk_outlook

# An annual volatility whose one-day value is exactly 1%: 0.01 * sqrt(252).
ONE_PERCENT_A_DAY = 0.15874507866387544


def _outlook(**over):
    args = {
        "annual_volatility": ONE_PERCENT_A_DAY,
        "leverage": 1.0,
        "observations": 252,
        "data_supported": True,
        "history_complete": True,
        "securities": 100_000.0,
        "cash": 0.0,
        "margin_loan": 0.0,
        "has_options": False,
        "margin_unavailable": None,
    }
    args.update(over)
    return build_risk_outlook(**args)


def _margin(securities, cash, loan, **over):
    gross, equity = securities + cash, securities + cash - loan
    args = {"leverage": gross / equity if equity > 0 else 10.0, **over}
    return _outlook(securities=securities, cash=cash, margin_loan=loan, **args).margin


def test_swings_for_a_day_a_week_and_a_month():
    out = _outlook()
    day, week, month = out.swings
    assert (day.horizon_days, week.horizon_days, month.horizon_days) == (1, 5, 21)
    # typical: 1% × √1, √5 = 2.236068, √21 = 4.582576; bad: × 1.645
    assert day.typical_pct == pytest.approx(0.01)
    assert day.typical_usd == pytest.approx(1000.00)
    assert day.bad_pct == pytest.approx(0.01645)
    assert day.bad_usd == pytest.approx(1645.00)
    assert week.typical_usd == pytest.approx(2236.07, abs=0.01)
    assert week.bad_usd == pytest.approx(3678.33, abs=0.01)
    assert month.typical_pct == pytest.approx(0.04582576, abs=1e-7)
    assert month.bad_usd == pytest.approx(7538.34, abs=0.01)
    assert out.basis_value == 100_000.0
    assert out.swings_unavailable_reason is None
    assert len(out.notes) == 1 and "fatter tails" in out.notes[0]


def test_dollars_follow_todays_prices_not_the_last_close():
    """At the close: 100k holdings, 65k loan, 3% a day on holdings, so 2.857x
    leverage and 8.571% a day on equity. Holdings then drop to 90k. A typical
    day is 3% of 90k = $2,700, which is 10.8% of the 25k left."""
    day = _outlook(
        annual_volatility=ONE_PERCENT_A_DAY * 3 / 0.35,
        leverage=1 / 0.35,
        securities=90_000.0,
        margin_loan=65_000.0,
    ).swings[0]
    assert day.typical_usd == pytest.approx(2_700.0)
    assert day.typical_pct == pytest.approx(0.108)


def test_cash_is_part_of_the_base():
    # vol is on the whole 150k account (cash included), so 1% a day is $1,500
    out = _outlook(cash=50_000.0)
    assert out.swings[0].typical_usd == pytest.approx(1_500.0)
    assert out.basis_value == 150_000.0


def test_losses_stop_at_everything_held():
    # 30% a day on 200k of holdings: a typical month is 0.30 × 4.582576 = 137%.
    month = _outlook(
        annual_volatility=ONE_PERCENT_A_DAY * 60,
        leverage=2.0,
        securities=200_000.0,
        margin_loan=100_000.0,
    ).swings[-1]
    assert month.typical_usd == month.bad_usd == 200_000.0
    assert month.typical_pct == month.bad_pct == 2.0  # a borrower can owe the rest


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"data_supported": False}, "low_confidence"),
        ({"observations": 59}, "low_confidence"),
        ({"observations": None}, "low_confidence"),
        ({"annual_volatility": None}, "low_confidence"),
        ({"annual_volatility": float("nan")}, "low_confidence"),
        ({"annual_volatility": 0.0}, "low_confidence"),
        ({"leverage": None}, "low_confidence"),
        ({"leverage": 10.0}, "thin_equity"),
        ({"margin_loan": 100_000.0}, "thin_equity"),
        ({"margin_loan": 105_000.0}, "thin_equity"),
        ({"margin_loan": 105_000.0, "has_options": True}, "options"),
        ({"leverage": 10.0, "has_options": True}, "options"),
        ({"history_complete": False}, "missing_history"),
        # Missing prices can fake a wiped-out account: never call that thin.
        ({"history_complete": False, "margin_loan": 105_000.0}, "missing_history"),
    ],
)
def test_swings_are_withheld_with_a_reason(over, reason):
    out = _outlook(**over)
    assert out.swings == []
    assert out.swings_unavailable_reason == reason
    assert out.basis_value is None
    assert out.excludes_options is False
    assert not any("fatter tails" in n for n in out.notes)


def test_just_inside_the_limits_is_still_estimated():
    assert len(_outlook(leverage=9.99).swings) == 3
    assert len(_outlook(observations=60).swings) == 3


def test_options_left_out_of_the_swings_are_flagged():
    assert _outlook(has_options=True).excludes_options is True
    assert _outlook().excludes_options is False


def test_distance_to_a_margin_call_counts_cash_against_the_loan():
    # 150k holdings, 10k cash, 60k loan: 1 - 50/112.5 = 0.555556
    m = _margin(150_000.0, 10_000.0, 60_000.0)
    assert m.status == "comfortable"
    assert m.decline_to_call_pct == pytest.approx(0.555556, abs=1e-6)
    # bad month $7,538.34 on 100k equity = 5.0256% of 150k holdings
    assert m.bad_month_decline_pct == pytest.approx(0.050256, abs=1e-6)
    assert m.bad_month_reaches_line is False


def test_equity_meets_the_requirement_after_that_fall():
    """Independent check: 150k falling 55.5556% leaves 66,666.67 of holdings;
    equity 66,666.67 + 10k - 60k = 16,666.67, which is 25% of 66,666.67."""
    m = _margin(150_000.0, 10_000.0, 60_000.0)
    left = 150_000.0 * (1 - m.decline_to_call_pct)
    assert left == pytest.approx(66_666.67, abs=0.01)
    assert left + 10_000 - 60_000 == pytest.approx(16_666.67, abs=0.01)


def test_bad_month_that_reaches_the_line():
    # 100k holdings, 70k loan: 1 - 70/75 = 6.6667%. Equity 30k at 4% a day:
    # bad month 0.04 × 4.582576 × 1.645 × 30k = $9,046.00 = 9.046% of holdings.
    m = _margin(100_000.0, 0.0, 70_000.0, annual_volatility=ONE_PERCENT_A_DAY * 4)
    assert m.status == "bad_month_reaches"
    assert m.decline_to_call_pct == pytest.approx(0.0666667, abs=1e-6)
    assert m.bad_month_decline_pct == pytest.approx(0.09046, abs=1e-5)
    # 9.0% of holdings is past the line even though the 5k cushion is smaller still
    assert m.bad_month_reaches_line is True


def test_bad_month_compares_holdings_not_equity():
    # 100k holdings, 60k loan: line is 20% away. Equity 40k at 4% a day: the bad
    # month is 30.2% of equity but only 12.1% of holdings, so it falls short.
    m = _margin(100_000.0, 0.0, 60_000.0, annual_volatility=ONE_PERCENT_A_DAY * 4)
    assert m.status == "tight"
    assert m.decline_to_call_pct == pytest.approx(0.2)
    assert m.bad_month_decline_pct == pytest.approx(0.120613, abs=1e-5)
    assert m.bad_month_reaches_line is False


def test_a_large_cushion_inside_a_bad_month_is_not_called_comfortable():
    # 100k holdings, 54k loan: 28% away, a "comfortable" cushion. At 60% a year
    # a bad month is 0.60 × 0.288675 × 1.645 = 28.49% of holdings.
    m = _margin(100_000.0, 0.0, 54_000.0, annual_volatility=0.60 / 0.46)
    assert m.decline_to_call_pct == pytest.approx(0.28)
    assert m.bad_month_decline_pct == pytest.approx(0.28492, abs=1e-4)
    assert m.bad_month_reaches_line is True
    assert m.status == "bad_month_reaches"


@pytest.mark.parametrize("over", [{"data_supported": False}, {"history_complete": False}])
def test_distance_survives_without_the_bad_month_comparison(over):
    m = _margin(100_000.0, 0.0, 60_000.0, **over)
    assert m.status == "tight"
    assert m.decline_to_call_pct == pytest.approx(0.2)
    assert m.bad_month_decline_pct is None
    assert m.bad_month_reaches_line is None


@pytest.mark.parametrize("cash", [50_000.0, 80_000.0])
def test_cash_covering_the_loan(cash):
    m = _margin(100_000.0, cash, 50_000.0)
    assert m.status == "covered_by_cash"
    assert m.decline_to_call_pct is None


@pytest.mark.parametrize("loan", [75_000.0, 76_000.0, 120_000.0])  # 75k is exactly the line
def test_at_or_past_the_line(loan):
    m = _margin(100_000.0, 0.0, loan)
    assert m.status == "below_line"
    assert m.decline_to_call_pct == 0.0
    assert m.bad_month_reaches_line is None


@pytest.mark.parametrize("reason", ["options", "unpriced_holdings", "not_marginable"])
def test_unavailable_margin_gives_its_reason_and_no_figures(reason):
    m = _outlook(margin_loan=50_000.0, margin_unavailable=reason).margin
    assert m.status == "unavailable"
    assert m.unavailable_reason == reason
    assert m.decline_to_call_pct is None


def test_a_loan_against_cash_only_is_unavailable_not_absent():
    assert _outlook(securities=0.0, cash=5_000.0, margin_loan=1.0).margin.status == "unavailable"


_STOCK = {"shares": 5}
_OPTION = {"shares": 1, "asset_type": "option"}
_CRYPTO = {"shares": 1, "asset_type": "crypto", "margin_eligible": False}


@pytest.mark.parametrize(
    ("holdings", "priced", "loan", "reason"),
    [
        ({"SPY": _STOCK}, {"SPY"}, 10.0, None),
        ({"spy": _STOCK}, {"SPY"}, 10.0, None),
        ({"SPY": _STOCK, "OCC": _OPTION}, {"SPY"}, 0.0, "options"),
        ({"SPY": _STOCK, "XYZ": _STOCK}, {"SPY"}, 10.0, "unpriced_holdings"),
        ({"SPY": _STOCK, "XYZ": _STOCK}, {"SPY"}, 0.0, None),
        ({"SPY": _STOCK, "XYZ": {"shares": 0}}, {"SPY"}, 10.0, None),
        ({"SPY": _STOCK, "BTC": _CRYPTO}, {"SPY", "BTC"}, 10.0, "not_marginable"),
        ({"SPY": _STOCK, "BTC": _CRYPTO}, {"SPY", "BTC"}, 0.0, None),
        ({"SPY": _STOCK, "BTC": {**_CRYPTO, "shares": 0}}, {"SPY"}, 10.0, None),
        ({"SPY": {**_STOCK, "margin_eligible": None}}, {"SPY"}, 10.0, None),
    ],
)
def test_when_a_flat_requirement_cannot_describe_the_account(holdings, priced, loan, reason):
    assert margin_unavailable_reason(holdings, priced=priced, margin_loan=loan) == reason


def test_option_rows_do_not_count_as_unpriced():
    assert has_unpriced_holding({"OCC": _OPTION}, set()) is False
    assert has_unpriced_holding({"XYZ": _STOCK}, set()) is True


def test_margin_estimate_says_it_is_generic():
    out = _outlook(margin_loan=60_000.0)
    assert any("generic 25%" in n and "broker" in n for n in out.notes)
    assert not any("generic 25%" in n for n in _outlook().notes)


@pytest.mark.parametrize(
    ("loan", "status"),
    [
        (54_000.0, "comfortable"),  # cushion 21% of holdings
        (55_000.0, "tight"),  # exactly 20%
        (64_000.0, "tight"),  # 11%
        (65_000.0, "call_risk"),  # exactly 10%
    ],
)
def test_bands_match_the_margin_buffer(loan, status):
    from backend.app.schemas.risk import RiskReportOut
    from backend.app.services import risk_dimensions

    buffer = risk_dimensions.build_losses(
        RiskReportOut(),
        var_1d_95=None,
        cvar_1d_95=None,
        current_drawdown=None,
        net_equity=100_000.0 - loan,
        gross_assets=100_000.0,
        margin_loan=loan,
    ).margin_buffer
    assert buffer.status == status
    assert buffer.buffer_pct_of_holdings == pytest.approx((75_000.0 - loan) / 100_000.0)
    assert _margin(100_000.0, 0.0, loan, history_complete=False).status == status
