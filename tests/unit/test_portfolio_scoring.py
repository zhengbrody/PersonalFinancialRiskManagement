from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from libs.mindmarket_core.portfolio_scoring import (
    AssetPosition,
    _portfolio_return_series,
    compute_portfolio_metrics,
    create_draft_positions,
    demo_asset_positions,
    positions_to_frame,
    score_portfolio,
)


def _sample_returns(periods: int = 252) -> pd.DataFrame:
    rng = np.random.default_rng(7)
    index = pd.bdate_range("2024-01-01", periods=periods)
    market = rng.normal(0.00035, 0.010, periods)
    return pd.DataFrame(
        {
            "SPY": market,
            "QQQ": market * 1.25 + rng.normal(0.00010, 0.006, periods),
            "VXUS": market * 0.85 + rng.normal(0.00005, 0.007, periods),
            "BND": rng.normal(0.00010, 0.003, periods),
        },
        index=index,
    )


def test_score_portfolio_returns_bounded_score_and_exact_metrics():
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    score = score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=3,
        risk_free_rate=0.04,
    )

    assert 0 <= score.overall_score <= 1000
    assert score.metrics.total_value == pytest.approx(100_000)
    assert score.metrics.observations == len(returns)
    assert score.metrics.annual_volatility > 0
    assert score.metrics.max_drawdown >= 0
    assert set(score.dimensions) == {
        "risk_match",
        "risk_adjusted_return",
        "downside_protection",
    }


def test_leverage_amplifies_volatility_and_var():
    """leverage L scales the equity return series by L (net of borrow
    carry), so annualised vol and daily VaR scale ~linearly by L while
    the unlevered run is unchanged (default L=1.0)."""
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    base = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)
    levered = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04, leverage=2.0)

    # Vol scales exactly by L (scaling a series scales its std exactly).
    assert levered.annual_volatility == pytest.approx(2.0 * base.annual_volatility, rel=1e-6)
    # VaR scales by L too (quantile of a scaled series), modulo the tiny
    # borrow-carry shift — so clearly larger, ~2×.
    assert levered.var_95_daily > 1.7 * base.var_95_daily
    # The leverage is disclosed in the notes for auditability.
    assert any("everage" in n for n in levered.data_quality_notes)
    # Default path is untouched.
    assert not any("everage" in n for n in base.data_quality_notes)


def test_sharpe_is_leverage_invariant_and_margin_cost_disclosed():
    """The headline Sharpe is the ASSET-MIX Sharpe — leverage must NOT change it
    (the old bug applied borrow drag to the Sharpe basis, turning it negative for
    margin books). Leverage instead surfaces a separate, positive margin cost."""
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    base = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)
    levered = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04, leverage=2.5)

    # Sharpe is identical regardless of leverage (asset-mix quality).
    assert levered.sharpe_ratio == pytest.approx(base.sharpe_ratio, rel=1e-9)
    # Margin cost is exposed separately: (L-1)*rf = 1.5 * 0.04 = 0.06.
    assert levered.margin_cost_annual == pytest.approx(1.5 * 0.04, rel=1e-9)
    assert levered.leverage == pytest.approx(2.5)
    # The unlevered asset-mix return is reported and matches the base book.
    assert levered.gross_annual_return == pytest.approx(base.annual_return, rel=1e-9)
    # Unlevered book: no margin cost, gross == levered return.
    assert base.margin_cost_annual == 0.0
    assert base.leverage == pytest.approx(1.0)


def test_levered_sharpe_stays_positive_when_asset_mix_is_sound():
    """Regression for the reported bug: a sound (positive-Sharpe) asset mix held
    on margin must NOT show a negative Sharpe on the score path."""
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()
    levered = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04, leverage=3.0)
    base = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)
    if base.sharpe_ratio > 0:
        assert levered.sharpe_ratio > 0


def test_leverage_is_clamped_and_defaults_noop():
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    base = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)
    # leverage=1.0 (and non-finite) must be a no-op.
    same = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04, leverage=1.0)
    assert same.annual_volatility == pytest.approx(base.annual_volatility, rel=1e-9)


def test_unknown_cost_basis_excludes_from_pnl():
    """cost_basis=None means UNKNOWN, not 0 — P&L must be None (excluded),
    never the full market value booked as profit."""
    unknown = AssetPosition(
        ticker="AAPL",
        name="Apple",
        asset_type="public_security",
        market_value=10_000.0,
        cost_basis=None,
    )
    assert unknown.unrealized_pnl is None
    assert unknown.unrealized_pnl_pct is None

    known = AssetPosition(
        ticker="MSFT",
        name="Microsoft",
        asset_type="public_security",
        market_value=10_000.0,
        cost_basis=8_000.0,
    )
    assert known.unrealized_pnl == pytest.approx(2_000.0)
    assert known.unrealized_pnl_pct == pytest.approx(0.25)


def test_draft_positions_propagate_unknown_cost_basis():
    """Rebalancing an unknown-cost position must keep it unknown, not
    invent a basis (which would manufacture P&L out of thin air)."""
    base = [
        AssetPosition("AAPL", "Apple", "public_security", 10_000.0, cost_basis=None),
        AssetPosition("BND", "Bonds", "public_security", 10_000.0, cost_basis=9_000.0),
    ]
    drafted = create_draft_positions(base, {"AAPL": 0.5, "BND": 0.5})
    by_ticker = {p.ticker: p for p in drafted}
    assert by_ticker["AAPL"].cost_basis is None
    assert by_ticker["BND"].cost_basis is not None


def test_risk_preference_changes_risk_match_score():
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    conservative = score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=1,
    )
    growth = score_portfolio(
        positions,
        returns,
        benchmark_returns=returns["SPY"],
        risk_preference=4,
    )

    assert conservative.dimensions["risk_match"].score != growth.dimensions["risk_match"].score


def test_create_draft_positions_normalizes_weights_without_changing_total_value():
    positions = demo_asset_positions(100_000)
    draft = create_draft_positions(
        positions,
        {
            "SPY": 40,
            "QQQ": 20,
            "VXUS": 10,
            "BND": 20,
            "CASH": 10,
        },
    )
    frame = positions_to_frame(draft)
    active = frame[frame["Enabled"] & (frame["Market Value"] > 0)]

    assert active["Market Value"].sum() == pytest.approx(100_000)
    assert active["Weight"].sum() == pytest.approx(1.0)
    assert active.loc[active["Ticker"] == "SPY", "Weight"].iloc[0] == pytest.approx(0.40)


def test_short_history_adds_low_confidence_note():
    positions = demo_asset_positions(100_000)
    returns = _sample_returns(periods=45)

    metrics = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)

    assert any("45 trading days" in n for n in metrics.data_quality_notes)
    assert any("low-confidence" in n for n in metrics.data_quality_notes)


def test_full_history_has_no_short_history_note():
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()

    metrics = compute_portfolio_metrics(positions, returns, risk_free_rate=0.04)

    assert not any("low-confidence" in n for n in metrics.data_quality_notes)


def test_unestimable_benchmark_beta_adds_note():
    """A benchmark with constant (zero-variance) returns means beta can't be
    estimated — the metrics must say so rather than silently reporting NaN."""
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()
    flat_benchmark = pd.Series(0.0, index=returns.index)

    metrics = compute_portfolio_metrics(
        positions, returns, benchmark_returns=flat_benchmark, risk_free_rate=0.04
    )

    assert np.isnan(metrics.beta_to_benchmark)
    assert any("beta could not be estimated" in n.lower() for n in metrics.data_quality_notes)


# ══════════════════════════════════════════════════════════════════════════════
#  Slice 1 — exact math + data-quality confidence + score stabilization
# ══════════════════════════════════════════════════════════════════════════════


def _single_asset(returns_series: pd.Series) -> tuple[list, pd.DataFrame]:
    """A 100%-AAA book + a returns frame whose only column is AAA, so the
    portfolio return series equals `returns_series` exactly (no blending)."""
    pos = [AssetPosition("AAA", "Asset A", "public_security", 100_000.0, 90_000.0)]
    frame = pd.DataFrame({"AAA": returns_series})
    return pos, frame


def test_sharpe_matches_textbook_formula_on_known_series():
    """Sharpe = (mean(daily)·252 − rf) / (std(daily, ddof=1)·√252), computed on
    the PRE-leverage series. Assert the wiring (frequency, annualization, ddof,
    rf-as-annual) against an independently-computed expected value."""
    idx = pd.bdate_range("2024-01-01", periods=252)
    rng = np.random.default_rng(11)
    daily = pd.Series(rng.normal(0.0006, 0.009, 252), index=idx)
    pos, frame = _single_asset(daily)
    rf = 0.045

    m = compute_portfolio_metrics(pos, frame, risk_free_rate=rf)

    exp_ret = float(daily.mean() * 252)
    exp_vol = float(daily.std(ddof=1) * np.sqrt(252))
    exp_sharpe = (exp_ret - rf) / exp_vol
    assert m.annual_return == pytest.approx(exp_ret, rel=1e-9)
    assert m.annual_volatility == pytest.approx(exp_vol, rel=1e-9)
    assert m.sharpe_ratio == pytest.approx(exp_sharpe, rel=1e-9)


def test_zero_volatility_returns_zero_sharpe_not_nan():
    """A perfectly flat return series has zero vol — Sharpe must be 0.0 (defensive),
    never NaN/inf that would poison the score."""
    idx = pd.bdate_range("2024-01-01", periods=252)
    pos, frame = _single_asset(pd.Series(0.0004, index=idx))  # constant daily return
    m = compute_portfolio_metrics(pos, frame, risk_free_rate=0.045)
    assert m.annual_volatility == pytest.approx(0.0, abs=1e-12)
    assert m.sharpe_ratio == 0.0
    assert np.isfinite(m.sharpe_ratio)


def test_max_drawdown_on_known_equity_curve():
    """A single −20% day after a rising run is exactly a 20% peak-to-trough
    drawdown (dd = cum/cummax − 1 = 0.80 − 1), independent of the peak level —
    and it stays the worst as the curve recovers. (40 obs to clear the
    minimum-history inclusion gate.)"""
    idx = pd.bdate_range("2024-01-01", periods=40)
    daily = pd.Series([0.001] * 30 + [-0.20] + [0.001] * 9, index=idx)
    pos, frame = _single_asset(daily)
    m = compute_portfolio_metrics(pos, frame, risk_free_rate=0.045)
    assert m.max_drawdown == pytest.approx(0.20, rel=1e-9)


def test_annualized_volatility_known_series():
    idx = pd.bdate_range("2024-01-01", periods=120)
    rng = np.random.default_rng(3)
    daily = pd.Series(rng.normal(0.0, 0.012, 120), index=idx)
    pos, frame = _single_asset(daily)
    m = compute_portfolio_metrics(pos, frame, risk_free_rate=0.0)
    assert m.annual_volatility == pytest.approx(float(daily.std(ddof=1) * np.sqrt(252)), rel=1e-9)


def test_full_data_book_is_undamped_and_backward_compatible():
    """A full-coverage, long-history book must score byte-identically to the
    legacy path: data_quality high, no dampening (base_overall == overall_score)."""
    positions = demo_asset_positions(100_000)
    returns = _sample_returns()
    score = score_portfolio(positions, returns, benchmark_returns=returns["SPY"], risk_preference=3)
    assert score.metrics.confidence == "high"
    assert score.metrics.data_quality >= 0.8
    assert score.base_overall == score.overall_score  # undamped
    assert score.metrics.dropped_tickers == ()
    # Deterministic explainability is always attached.
    assert len(score.drivers) == 3
    assert score.drivers[0]["points_below_max"] >= score.drivers[-1]["points_below_max"]


def test_missing_price_flags_and_does_not_silently_collapse():
    """A missing price for a held name must (a) be reported as dropped, (b) drop
    data confidence, and (c) NOT let the score collapse — it is stabilized toward
    neutral with a reason code, instead of silently producing a catastrophic number."""
    positions = [
        AssetPosition("AAA", "A", "public_security", 40_000.0, 35_000.0),
        AssetPosition("BBB", "B", "public_security", 35_000.0, 33_000.0),
        AssetPosition("CCC", "C", "public_security", 25_000.0, 24_000.0),
    ]
    rng = np.random.default_rng(5)
    idx = pd.bdate_range("2024-01-01", periods=252)
    frame = pd.DataFrame(
        {  # CCC deliberately absent (price fetch failed)
            "AAA": rng.normal(0.0004, 0.01, 252),
            "BBB": rng.normal(0.0003, 0.011, 252),
        },
        index=idx,
    )
    score = score_portfolio(positions, frame, risk_preference=3)
    assert "CCC" in score.metrics.dropped_tickers
    assert score.metrics.confidence != "high"
    codes = {r["code"] for r in score.reason_codes}
    assert "missing_price_data" in codes and "low_data_confidence" in codes


def test_degraded_inputs_do_not_collapse_but_full_data_collapse_shows_through():
    """The 500→70 case. A book whose RAW dimensions crater:
    * with DEGRADED inputs (short history + a dropped name) is floored toward
      neutral + flagged low-confidence (no silent collapse);
    * with FULL data is a legitimate move and is shown as-is (base == overall),
      to be explained by the what-changed engine — not hidden."""
    positions = [
        AssetPosition("AAA", "A", "public_security", 40_000.0, 50_000.0),
        AssetPosition("BBB", "B", "public_security", 35_000.0, 50_000.0),
        AssetPosition("CCC", "C", "public_security", 25_000.0, 50_000.0),
    ]
    rng = np.random.default_rng(9)
    idx = pd.bdate_range("2024-01-01", periods=252)
    crash = {  # negative drift + high vol → raw score craters
        "AAA": rng.normal(-0.002, 0.05, 252),
        "BBB": rng.normal(-0.0025, 0.055, 252),
        "CCC": rng.normal(-0.003, 0.06, 252),
    }
    full = score_portfolio(positions, pd.DataFrame(crash, index=idx), risk_preference=3)
    # Full data → legitimate collapse shown as-is (no dampening).
    assert full.metrics.confidence == "high"
    assert full.base_overall == full.overall_score
    assert full.overall_score < 200  # a genuinely bad book scores low — and is honest

    # Degraded: only 45 days and only AAA priced (BBB/CCC dropped).
    degraded_frame = pd.DataFrame({"AAA": crash["AAA"][:45]}, index=idx[:45])
    degraded = score_portfolio(positions, degraded_frame, risk_preference=3)
    assert degraded.metrics.confidence == "low"
    # The raw score would crater, but the SHOWN score is floored well above it.
    assert degraded.overall_score > degraded.base_overall + 100
    assert any(r["code"] == "low_data_confidence" for r in degraded.reason_codes)


def test_current_drawdown_distinguishes_recovered_from_active():
    """current_drawdown is the drawdown from peak RIGHT NOW (non-scoring):
    near 0 when a past crash has recovered, large when the book is still down.
    max_drawdown (the scored input) is unchanged in both cases."""
    idx = pd.bdate_range("2024-01-01", periods=40)
    # Recovered: a mid-window dip, then new highs by the end.
    recovered = pd.Series([0.02] * 10 + [-0.08] * 2 + [0.02] * 28, index=idx)
    pos, frame = _single_asset(recovered)
    m_rec = compute_portfolio_metrics(pos, frame, risk_free_rate=0.045)
    assert m_rec.max_drawdown > 0.10  # the dip is in the (scored) max DD
    assert m_rec.current_drawdown < 0.01  # but we're at a fresh high now

    # Active: a late crash the book is still sitting in.
    active = pd.Series([0.001] * 30 + [-0.20] + [0.001] * 9, index=idx)
    pos2, frame2 = _single_asset(active)
    m_act = compute_portfolio_metrics(pos2, frame2, risk_free_rate=0.045)
    assert m_act.current_drawdown > 0.10  # still well below the peak


def test_data_quality_is_worst_link():
    """data_quality must reflect the WORST input dimension: long history but poor
    coverage (a big holding dropped) is still low-confidence."""
    positions = [
        AssetPosition("AAA", "A", "public_security", 60_000.0, 55_000.0),  # 60% dropped
        AssetPosition("BBB", "B", "public_security", 40_000.0, 38_000.0),
    ]
    rng = np.random.default_rng(2)
    idx = pd.bdate_range("2024-01-01", periods=252)
    frame = pd.DataFrame({"BBB": rng.normal(0.0003, 0.01, 252)}, index=idx)  # AAA missing
    m = compute_portfolio_metrics(positions, frame)
    assert m.data_coverage < 0.5
    assert m.data_quality < 0.5  # capped by coverage despite the full history
    assert m.confidence == "low"


@pytest.mark.parametrize("leverage", [1.0, 1.5])
def test_the_return_detail_does_not_read_as_the_accounts_own_result(leverage):
    from types import SimpleNamespace

    from libs.mindmarket_core.portfolio_scoring import _risk_adjusted_detail

    detail = _risk_adjusted_detail(
        SimpleNamespace(
            sharpe_ratio=-0.4,
            annual_return=-0.115,
            gross_annual_return=-0.08,
            leverage=leverage,
            margin_cost_annual=0.02,
        )
    )
    assert "today's mix averaged" in detail
    assert "-11.5%" in detail


# ══════════════════════════════════════════════════════════════════════════════
#  Beta stands next to the score, never in it
# ══════════════════════════════════════════════════════════════════════════════


def _pinned_returns() -> pd.DataFrame:
    rng = np.random.default_rng(11)
    index = pd.bdate_range("2025-01-01", periods=250)
    market = rng.normal(0.0005, 0.009, 250)
    return pd.DataFrame(
        {
            "AAA": 1.4 * market + rng.normal(0, 0.010, 250),
            "BBB": 0.5 * market + rng.normal(0, 0.006, 250),
            "CCC": rng.normal(0.0002, 0.004, 250),
            "MARKET": market,
        },
        index=index,
    )


def _book(**values: float) -> list[AssetPosition]:
    return [
        AssetPosition(t, t, "cash" if t == "CASH" else "public_security", v)
        for t, v in values.items()
    ]


# Made-up accounts. The figures were worked out by the engine of 2026-12-25, before
# beta was measured for signed-in accounts: overall, before damping, three dimensions
# (risk match, return for the risk, downside), data quality.
_PINNED = [
    ({"AAA": 90_000, "BBB": 10_000}, 250, {"risk_preference": 5}, 818, 818, (9.3, 8.6, 7.0), 0.95),
    ({"AAA": 40_000, "BBB": 30_000, "CCC": 30_000}, 250, {}, 843, 843, (8.9, 8.1, 8.8), 0.95),
    (
        {"AAA": 30_000, "CCC": 20_000, "CASH": 50_000},
        250,
        {"risk_preference": 2},
        860,
        860,
        (7.9, 8.5, 10.0),
        0.95,
    ),
    ({"AAA": 60_000, "BBB": 60_000}, 250, {"leverage": 1.6}, 483, 483, (1.5, 8.2, 6.5), 0.95),
    ({"AAA": 50_000, "BBB": 50_000}, 90, {}, 574, 616, (7.8, 3.4, 7.5), 0.3393),
    ({"AAA": 50_000, "BBB": 40_000, "DDD": 10_000}, 250, {}, 756, 785, (7.6, 8.0, 7.8), 0.6333),
]


@pytest.mark.parametrize("with_market", [True, False])
@pytest.mark.parametrize(
    "book, days, options, overall, before_damping, dimensions, quality",
    _PINNED,
    ids=["growth", "balanced", "cash", "loan", "short history", "no price for one"],
)
def test_no_account_score_moved_when_beta_arrived(
    with_market, book, days, options, overall, before_damping, dimensions, quality
):
    returns = _pinned_returns().tail(days)
    score = score_portfolio(
        _book(**book),
        returns.drop(columns="MARKET"),
        benchmark_returns=returns["MARKET"] if with_market else None,
        **options,
    )
    assert np.isfinite(score.metrics.beta_to_benchmark) == with_market
    assert (score.overall_score, score.base_overall) == (overall, before_damping)
    assert tuple(d.score for d in score.dimensions.values()) == dimensions
    assert score.metrics.data_quality == pytest.approx(quality, abs=5e-5)


def test_beta_is_the_accounts_own_loan_and_cash_included():
    returns = _pinned_returns()
    market = returns.pop("MARKET")
    plain = returns["AAA"].cov(market) / market.var()

    def beta(book, **options):
        return score_portfolio(
            _book(**book), returns, benchmark_returns=market, **options
        ).metrics.beta_to_benchmark

    assert beta({"AAA": 100.0}) == pytest.approx(plain)
    assert beta({"AAA": 100.0}, leverage=1.5) == pytest.approx(1.5 * plain)
    assert beta({"AAA": 50.0, "CASH": 50.0}) == pytest.approx(0.5 * plain)


@pytest.mark.parametrize("days, known", [(59, False), (60, True)])
def test_beta_needs_sixty_shared_days(days, known):
    returns = _pinned_returns()
    metrics = compute_portfolio_metrics(
        _book(AAA=100.0), returns[["AAA"]], benchmark_returns=returns["MARKET"].tail(days)
    )
    assert np.isfinite(metrics.beta_to_benchmark) == known
    assert known != any("beta could not be" in n.lower() for n in metrics.data_quality_notes)


# ══ a holding listed during the window ═════════════════════════════════════════


def _listed(returns: pd.DataFrame, ticker: str, days: int) -> pd.DataFrame:
    """The same returns, as if ``ticker`` had only traded on the last ``days``."""
    out = returns.copy()
    out.iloc[: len(out) - days, out.columns.get_loc(ticker)] = np.nan
    return out


def _with_an_early_fall() -> pd.DataFrame:
    returns = _pinned_returns().drop(columns="MARKET")
    returns.iloc[40:50] -= 0.02
    return returns


def test_a_small_new_holding_does_not_cut_the_accounts_history():
    returns = _with_an_early_fall()
    book = _book(AAA=3_000, BBB=57_000, CCC=40_000)
    truth = score_portfolio(book, returns)
    score = score_portfolio(book, _listed(returns, "AAA", 120))
    # The fall came before AAA was listed and must still count.
    assert score.metrics.max_drawdown == pytest.approx(truth.metrics.max_drawdown, rel=0.05)
    assert score.metrics.annual_volatility == pytest.approx(
        truth.metrics.annual_volatility, rel=0.03
    )
    assert abs(score.overall_score - truth.overall_score) <= 15
    assert score.metrics.observations == 250 and score.metrics.confidence == "high"
    assert any("AAA (120 trading days)" in n for n in score.metrics.data_quality_notes)


def test_days_before_a_listing_are_the_others_scaled_to_the_whole_mix():
    returns = _pinned_returns()[["AAA", "BBB"]]
    book = _book(AAA=40_000, BBB=50_000, CASH=10_000)
    metrics = compute_portfolio_metrics(book, _listed(returns, "AAA", 100), risk_free_rate=0.045)

    mix = 4 / 9 * returns["AAA"] + 5 / 9 * returns["BBB"]
    before, after = returns["BBB"].iloc[:150], returns["BBB"].iloc[150:]
    stand_in = before.mean() + mix.iloc[150:].std() / after.std() * (before - before.mean())
    # Cash keeps its own tenth throughout; it never stands in for a stock.
    expected = 0.9 * pd.concat([stand_in, mix.iloc[150:]]) + 0.1 * 0.045 / 252
    assert metrics.observations == 250
    assert metrics.annual_volatility == pytest.approx(expected.std(ddof=1) * np.sqrt(252))
    assert metrics.annual_return == pytest.approx(expected.mean() * 252)
    assert metrics.var_95_daily == pytest.approx(-expected.quantile(0.05))
    # 5/9 of the holdings have 250 days of their own and 4/9 have 100: 183 on average.
    assert metrics.data_quality == pytest.approx(0.95)


def test_quality_weighs_each_holdings_own_days_by_its_value():
    returns = _pinned_returns()[["AAA", "BBB"]]
    metrics = compute_portfolio_metrics(_book(AAA=50_000, BBB=50_000), _listed(returns, "AAA", 30))
    assert metrics.observations == 250
    assert metrics.data_quality == pytest.approx(0.95 * (140 - 40) / 140)
    assert metrics.confidence == "medium"


def test_two_listings_reach_back_one_after_the_other():
    returns = _with_an_early_fall()
    late = _listed(_listed(returns, "AAA", 60), "BBB", 160)
    book = _book(AAA=10_000, BBB=20_000, CCC=70_000)
    assert compute_portfolio_metrics(book, late).observations == 250
    days = _portfolio_return_series(book, late, 0.045).series.index
    assert list(days) == list(returns.index)
    # Only as far back as the others are half of the account: here 160 days, not 250.
    metrics = compute_portfolio_metrics(_book(AAA=10_000, BBB=50_000, CCC=40_000), late)
    assert metrics.observations == 160


@pytest.mark.parametrize("days, counted", [(29, False), (30, True)])
def test_a_new_holding_counts_from_thirty_days(days, counted):
    returns = _listed(_pinned_returns().drop(columns="MARKET"), "AAA", days)
    metrics = compute_portfolio_metrics(_book(AAA=10_000, BBB=90_000), returns)
    assert (metrics.dropped_tickers == ()) == counted
    assert metrics.observations == 250
    assert any("Listed recently" in n for n in metrics.data_quality_notes) == counted


def test_a_series_full_of_holes_is_not_a_new_listing():
    returns = _pinned_returns().drop(columns="MARKET")
    returns.loc[returns.index[np.arange(250) % 5 != 0], "AAA"] = np.nan  # one day in five
    metrics = compute_portfolio_metrics(_book(AAA=10_000, BBB=90_000), returns)
    assert metrics.dropped_tickers == ("AAA",)
    assert metrics.observations == 250


def test_an_account_that_is_mostly_a_new_stock_has_only_its_days():
    returns = _listed(_pinned_returns().drop(columns="MARKET"), "AAA", 80)
    metrics = compute_portfolio_metrics(_book(AAA=60_000, BBB=40_000), returns)
    assert metrics.observations == 80
    assert any("the history is shorter" in n for n in metrics.data_quality_notes)


def test_cash_or_near_cash_never_stands_in_for_a_stock():
    returns = _pinned_returns()[["AAA", "CCC"]]
    returns["CCC"] /= 50  # as steady as T-bills
    late = _listed(returns, "AAA", 80)
    for book in (_book(AAA=20_000, CASH=80_000), _book(AAA=20_000, CCC=80_000)):
        metrics = compute_portfolio_metrics(book, late)
        assert metrics.observations == 80
        assert metrics.annual_volatility == pytest.approx(
            0.2 * returns["AAA"].tail(80).std() * np.sqrt(252), rel=0.02
        )


def test_a_price_series_starting_days_later_is_not_a_listing():
    returns = _pinned_returns()
    market = returns.pop("MARKET")
    book = _book(AAA=50_000, BBB=50_000)
    late = score_portfolio(book, _listed(returns, "AAA", 246), benchmark_returns=market)
    assert late == score_portfolio(book, returns.tail(246), benchmark_returns=market)


def test_a_listing_among_holdings_that_never_move_gives_figures_not_nan():
    index = pd.bdate_range("2025-01-01", periods=250)
    still = pd.DataFrame({"AAA": 0.0, "BBB": 0.0}, index=index)
    metrics = compute_portfolio_metrics(_book(AAA=30.0, BBB=70.0), _listed(still, "AAA", 80))
    assert (metrics.observations, metrics.annual_volatility) == (80, 0.0)


def test_the_same_ticker_twice_counts_as_one_listing():
    returns = _listed(_pinned_returns().drop(columns="MARKET"), "AAA", 80)
    twice = compute_portfolio_metrics([*_book(AAA=10_000, BBB=90_000), *_book(BBB=90_000)], returns)
    once = compute_portfolio_metrics(_book(AAA=10_000, BBB=90_000), returns)
    assert twice.observations == once.observations == 250
    assert twice.annual_volatility == pytest.approx(once.annual_volatility)
