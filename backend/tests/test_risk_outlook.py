"""Risk outlook: expected values are worked out by hand, in the comments."""

from __future__ import annotations

import pytest

from backend.app.services.risk_outlook import build_risk_outlook

# An annual volatility whose one-day value is exactly 1%: 0.01 * sqrt(252).
ONE_PERCENT_A_DAY = 0.15874507866387544


def _outlook(**over):
    args = {
        "annual_volatility": ONE_PERCENT_A_DAY,
        "leverage": 1.0,
        "data_supported": True,
        "securities": 100_000.0,
        "equity_ex_options": 100_000.0,
        "margin_loan": 0.0,
        "has_options": False,
        "has_unpriced": False,
    }
    args.update(over)
    return build_risk_outlook(**args)


def _margin(securities, cash, loan, **over):
    return _outlook(
        securities=securities,
        equity_ex_options=securities + cash - loan,
        margin_loan=loan,
        **over,
    ).margin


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


def test_only_a_borrower_can_lose_more_than_everything():
    # 20% a day: a bad month is 0.20 × 4.582576 × 1.645 = 150.8%
    wild = ONE_PERCENT_A_DAY * 20
    unlevered = _outlook(annual_volatility=wild).swings[-1]
    assert unlevered.bad_pct == 1.0
    assert unlevered.bad_usd == 100_000.0
    levered = _outlook(
        annual_volatility=wild, securities=200_000.0, margin_loan=100_000.0, leverage=2.0
    ).swings[-1]
    assert levered.bad_pct == pytest.approx(1.50767, abs=1e-4)


@pytest.mark.parametrize(
    ("over", "reason"),
    [
        ({"data_supported": False}, "low_confidence"),
        ({"annual_volatility": None}, "low_confidence"),
        ({"annual_volatility": float("nan")}, "low_confidence"),
        ({"leverage": 10.0}, "thin_equity"),
        ({"equity_ex_options": 0.0}, "thin_equity"),
        ({"equity_ex_options": -5_000.0, "margin_loan": 105_000.0}, "thin_equity"),
        ({"has_unpriced": True, "margin_loan": 1.0}, "unpriced_holdings"),
        # Missing prices can fake a wiped-out account: never call that thin.
        (
            {"has_unpriced": True, "margin_loan": 105_000.0, "equity_ex_options": -5_000.0},
            "unpriced_holdings",
        ),
    ],
)
def test_swings_are_withheld_with_a_reason(over, reason):
    out = _outlook(**over)
    assert out.swings == []
    assert out.swings_unavailable_reason == reason
    assert out.basis_value is None
    assert not any("fatter tails" in n for n in out.notes)


def test_leverage_just_under_the_cap_is_still_estimated():
    assert len(_outlook(leverage=9.99).swings) == 3


def test_unpriced_holdings_without_a_loan_are_disclosed():
    out = _outlook(has_unpriced=True)
    assert len(out.swings) == 3
    assert any("left out" in n for n in out.notes)
    assert out.margin.status == "none"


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
    assert m.status == "call_risk"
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


def test_no_bad_month_comparison_without_swings():
    m = _margin(100_000.0, 0.0, 60_000.0, data_supported=False)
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


@pytest.mark.parametrize("loan", [0.0, 20_000.0])
def test_options_make_the_margin_estimate_unavailable(loan):
    out = _outlook(has_options=True, margin_loan=loan)
    assert out.margin.status == "unavailable"
    assert out.margin.unavailable_reason == "options"
    assert any("Option contracts are not included" in n for n in out.notes)


@pytest.mark.parametrize("over", [{"has_unpriced": True}, {"securities": 0.0}])
def test_holdings_without_prices_make_it_unavailable(over):
    out = _outlook(margin_loan=10_000.0, **over)
    assert out.margin.status == "unavailable"
    assert out.margin.unavailable_reason == "unpriced_holdings"


def test_margin_estimate_says_it_is_generic():
    out = _outlook(securities=100_000.0, equity_ex_options=40_000.0, margin_loan=60_000.0)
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
    assert _margin(100_000.0, 0.0, loan).status == status
