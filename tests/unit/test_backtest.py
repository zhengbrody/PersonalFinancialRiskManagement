"""
tests/unit/test_backtest.py
Unit tests for backtest_engine.py
Covers: BacktestResult, _sharpe_ratio, _sortino_ratio, _calmar_ratio,
        _max_drawdown, _alpha_beta, the three strategies (mocked yfinance)
"""

from unittest.mock import patch

import numpy as np
import pandas as pd
import pytest

import backtest_engine
from backtest_engine import (
    BacktestResult,
    NotEnoughHistory,
    _alpha_beta,
    _calmar_ratio,
    _max_drawdown,
    _sharpe_ratio,
    _sortino_ratio,
    _win_rate,
    run_backtest,
    run_equal_weight_backtest,
    run_momentum_backtest,
)
from libs.mindmarket_core.market_calendar import is_session

# ══════════════════════════════════════════════════════════════
#  Fixtures
# ══════════════════════════════════════════════════════════════


@pytest.fixture
def flat_returns():
    """252 days of zero returns."""
    return pd.Series(np.zeros(252), index=pd.date_range("2023-01-03", periods=252, freq="B"))


@pytest.fixture
def positive_returns():
    """252 days of constant +0.1% daily return."""
    return pd.Series(
        np.full(252, 0.001),
        index=pd.date_range("2023-01-03", periods=252, freq="B"),
    )


@pytest.fixture
def mixed_returns():
    """Alternating +1% / -1% returns with a slight positive bias."""
    np.random.seed(42)
    ret = np.random.randn(252) * 0.01
    return pd.Series(ret, index=pd.date_range("2023-01-03", periods=252, freq="B"))


@pytest.fixture
def simple_equity():
    """Equity curve that rises from 100 to 80 (drawdown) then to 120."""
    values = np.concatenate(
        [
            np.linspace(100, 80, 50),  # drawdown
            np.linspace(80, 120, 50),  # recovery
        ]
    )
    dates = pd.date_range("2023-01-03", periods=100, freq="B")
    return pd.Series(values, index=dates)


# ══════════════════════════════════════════════════════════════
#  BacktestResult dataclass
# ══════════════════════════════════════════════════════════════


class TestBacktestResult:
    """BacktestResult construction and defaults."""

    def test_default_values(self):
        """All scalar defaults should be zero or None."""
        r = BacktestResult()
        assert r.total_return == 0.0
        assert r.annual_return == 0.0
        assert r.sharpe_ratio == 0.0
        assert r.max_drawdown == 0.0
        assert r.equity_curve is None
        assert r.strategy_name == ""
        assert r.weights is None
        assert r.benchmark_total_return is None

    def test_custom_values(self):
        """Custom values are stored correctly."""
        r = BacktestResult(
            total_return=0.15,
            sharpe_ratio=1.5,
            strategy_name="test_strategy",
        )
        assert r.total_return == 0.15
        assert r.sharpe_ratio == 1.5
        assert r.strategy_name == "test_strategy"


# ══════════════════════════════════════════════════════════════
#  Performance metric helpers
# ══════════════════════════════════════════════════════════════


class TestSharpeRatio:
    """_sharpe_ratio tests."""

    def test_zero_returns_zero_sharpe(self, flat_returns):
        """Zero returns -> zero Sharpe (zero std)."""
        assert _sharpe_ratio(flat_returns) == 0.0

    def test_positive_returns_positive_sharpe(self):
        """Varied positive-biased returns yield positive Sharpe."""
        np.random.seed(99)
        returns = pd.Series(np.random.normal(0.001, 0.01, 252))
        sharpe = _sharpe_ratio(returns, rf=0.0)
        assert sharpe > 0.0

    def test_known_sharpe(self):
        """Verify Sharpe with known numbers."""
        # 252 days of returns with mean 0.001, std 0.01
        np.random.seed(123)
        returns = pd.Series(np.random.normal(0.001, 0.01, 252))
        sharpe = _sharpe_ratio(returns, rf=0.0)
        # Annualized sharpe ~ sqrt(252) * mean / std
        expected = np.sqrt(252) * returns.mean() / returns.std()
        assert sharpe == pytest.approx(expected, rel=0.01)

    def test_short_series(self):
        """Series with < 2 values returns 0."""
        assert _sharpe_ratio(pd.Series([0.01])) == 0.0


class TestSortinoRatio:
    """_sortino_ratio tests."""

    def test_all_positive_returns(self):
        """All positive returns -> no downside -> sortino = inf (all upside)."""
        ret = pd.Series(np.full(100, 0.01))
        # rf = 0, excess = 0.01, no negative excess -> sortino = inf
        assert _sortino_ratio(ret, rf=0.0) == float("inf")

    def test_mixed_returns_nonzero(self, mixed_returns):
        """Mixed returns should yield a non-zero Sortino ratio."""
        sortino = _sortino_ratio(mixed_returns, rf=0.0)
        assert isinstance(sortino, float)
        # Not zero because there are negative returns
        assert sortino != 0.0


class TestCalmarRatio:
    """_calmar_ratio tests."""

    def test_known_calmar(self):
        """annual_return=0.10 and max_drawdown=-0.20 -> calmar=0.5."""
        assert _calmar_ratio(0.10, -0.20) == pytest.approx(0.5)

    def test_zero_drawdown(self):
        """Zero drawdown -> calmar = 0 (guard clause)."""
        assert _calmar_ratio(0.10, 0.0) == 0.0


class TestMaxDrawdown:
    """_max_drawdown tests."""

    def test_known_drawdown(self, simple_equity):
        """Equity curve drops from 100 to 80 -> -20% drawdown."""
        mdd = _max_drawdown(simple_equity)
        assert mdd == pytest.approx(-0.20, abs=0.01)

    def test_monotonic_increase(self):
        """Monotonically increasing equity has zero drawdown."""
        eq = pd.Series(np.linspace(100, 200, 100))
        assert _max_drawdown(eq) == 0.0

    def test_short_series(self):
        """Single-element equity returns 0."""
        assert _max_drawdown(pd.Series([100.0])) == 0.0


class TestAlphaBeta:
    """_alpha_beta regression test."""

    def test_perfect_tracking(self):
        """Portfolio = benchmark -> alpha ~ 0, beta ~ 1."""
        np.random.seed(0)
        bench = pd.Series(
            np.random.randn(252) * 0.01,
            index=pd.date_range("2023-01-03", periods=252, freq="B"),
        )
        alpha, beta = _alpha_beta(bench, bench)
        assert alpha == pytest.approx(0.0, abs=0.01)
        assert beta == pytest.approx(1.0, abs=0.01)

    def test_double_beta(self):
        """Portfolio = 2x benchmark -> beta ~ 2."""
        np.random.seed(0)
        bench = pd.Series(
            np.random.randn(252) * 0.01,
            index=pd.date_range("2023-01-03", periods=252, freq="B"),
        )
        port = bench * 2.0
        alpha, beta = _alpha_beta(port, bench)
        assert beta == pytest.approx(2.0, abs=0.05)

    def test_insufficient_data(self):
        """Fewer than 10 aligned points returns (0, 0)."""
        short = pd.Series([0.01] * 5, index=pd.date_range("2023-01-03", periods=5, freq="B"))
        alpha, beta = _alpha_beta(short, short)
        assert alpha == 0.0
        assert beta == 0.0


class TestWinRate:
    """_win_rate tests."""

    def test_all_positive(self):
        """All positive returns -> 100% win rate."""
        ret = pd.Series([0.01, 0.02, 0.005])
        assert _win_rate(ret) == pytest.approx(1.0)

    def test_empty(self):
        """Empty series -> 0."""
        assert _win_rate(pd.Series(dtype=float)) == 0.0


# ══════════════════════════════════════════════════════════════
#  run_backtest with mocked yfinance
# ══════════════════════════════════════════════════════════════


class TestRunBacktest:
    """End-to-end backtest with mocked data download."""

    @patch("backtest_engine._download_prices")
    def test_run_backtest_basic(self, mock_download):
        """run_backtest produces a valid BacktestResult with synthetic data."""
        np.random.seed(42)
        dates = pd.date_range("2023-01-03", periods=252, freq="B")
        # Build synthetic price data (geometric random walk)
        aapl = 100.0 * np.cumprod(1 + np.random.randn(252) * 0.015)
        msft = 200.0 * np.cumprod(1 + np.random.randn(252) * 0.012)
        spy = 400.0 * np.cumprod(1 + np.random.randn(252) * 0.010)

        mock_download.return_value = pd.DataFrame(
            {"AAPL": aapl, "MSFT": msft, "SPY": spy},
            index=dates,
        )

        result = run_backtest(
            weights={"AAPL": 0.6, "MSFT": 0.4},
            start_date="2023-01-03",
            end_date="2024-01-03",
            rebalance_freq="M",
            benchmark="SPY",
        )

        assert isinstance(result, BacktestResult)
        assert result.equity_curve is not None
        assert len(result.equity_curve) == 252
        assert result.start_date is not None
        assert result.end_date is not None
        assert result.strategy_name == "static_weight"
        # Sharpe and drawdown are computed
        assert isinstance(result.sharpe_ratio, float)
        assert result.max_drawdown <= 0.0
        # Benchmark comparison is present
        assert result.benchmark_total_return is not None

    @patch("backtest_engine._download_prices")
    def test_run_backtest_no_valid_tickers_raises(self, mock_download):
        """run_backtest raises when no portfolio tickers are in downloaded data."""
        dates = pd.date_range("2023-01-03", periods=50, freq="B")
        mock_download.return_value = pd.DataFrame(
            {"SPY": np.linspace(400, 420, 50)},
            index=dates,
        )

        with pytest.raises(ValueError, match="None of the portfolio tickers"):
            run_backtest(
                weights={"AAPL": 0.5, "MSFT": 0.5},
                start_date="2023-01-03",
                end_date="2023-03-15",
                benchmark="SPY",
            )


# ══════════════════════════════════════════════════════════════
#  Days on which a holding has no price
# ══════════════════════════════════════════════════════════════


def _sessions(n):
    days = [d for d in pd.bdate_range("2024-01-02", periods=n + 20) if is_session(d.date())]
    return pd.DatetimeIndex(days[:n])


S = _sessions(100)


@pytest.fixture
def late_and_gappy(monkeypatch):
    """100 sessions. BBB's prices begin on the 11th (S[10]) and one is missing
    near the end (S[97]). AAA and SPY both double before BBB exists.

              S0  S5  S10  S11 .. S95  S96  S97  S98  S99
        AAA   50  100 100  100    100  110  121  121  121
        BBB   -   -   40   50     50   50   -    60   54
        SPY   200 200 400  400    400  400  420  440  440
    """
    frame = pd.DataFrame({"AAA": 100.0, "BBB": 50.0, "SPY": 400.0}, index=S)
    frame.iloc[:5, 0] = 50.0
    frame.iloc[96:, 0] = [110.0, 121.0, 121.0, 121.0]
    frame.iloc[:11, 1] = [np.nan] * 10 + [40.0]
    frame.iloc[97:, 1] = [np.nan, 60.0, 54.0]
    frame.iloc[:10, 2] = 200.0
    frame.iloc[97:, 2] = [420.0, 440.0, 440.0]
    monkeypatch.setattr(backtest_engine, "_download_prices", lambda tickers, *a, **k: frame)
    return frame


def _window_args():
    return {"start_date": f"{S[0]:%Y-%m-%d}", "end_date": f"{S[-1]:%Y-%m-%d}"}


# $100,000 on S[10], half in each: 500 AAA at 100 and 1,250 BBB at 40, then held.
HELD_BY_HAND = {
    S[10]: 500 * 100 + 1250 * 40,  # 100,000
    S[11]: 500 * 100 + 1250 * 50,  # 112,500
    S[95]: 500 * 100 + 1250 * 50,  # 112,500
    S[96]: 500 * 110 + 1250 * 50,  # 117,500
    S[98]: 500 * 121 + 1250 * 60,  # 135,500
    S[99]: 500 * 121 + 1250 * 54,  # 128,000
}


@pytest.mark.parametrize(
    "run",
    [
        lambda: run_backtest({"AAA": 0.5, "BBB": 0.5}, rebalance_freq="N", **_window_args()),
        lambda: run_equal_weight_backtest(["AAA", "BBB"], rebalance_freq="N", **_window_args()),
    ],
    ids=["static", "equal_weight"],
)
def test_a_late_listing_and_a_gap_match_the_curve_worked_out_by_hand(late_and_gappy, run):
    result = run()

    curve = result.equity_curve
    assert {d: curve[d] for d in HELD_BY_HAND} == pytest.approx(HELD_BY_HAND)
    # The first day both have a price, and no value is made up for the missing day.
    assert result.start_date == f"{S[10]:%Y-%m-%d}"
    assert S[97] not in curve.index
    assert len(curve) == 89
    assert result.total_return == pytest.approx(0.28)
    # SPY over the same days: 400 to 440. Its doubling before S[10] is not in it.
    assert result.benchmark_total_return == pytest.approx(0.10)
    # S[96] to S[98] is two sessions, so it is not a one-day return.
    one_day = [0.125, *[0.0] * 84, 117_500 / 112_500 - 1, 128_000 / 135_500 - 1]
    assert result.annual_volatility == pytest.approx(np.std(one_day, ddof=1) * np.sqrt(252))
    assert result.win_rate == pytest.approx(2 / 87)
    # 89 sessions passed between S[10] and S[99], priced or not.
    assert result.annual_return == pytest.approx(1.28 ** (252 / 89) - 1)

    assert result.window.start_limited_by == ["BBB"]
    assert result.window.days_left_out == 1


def test_momentum_waits_until_every_holding_can_be_ranked(late_and_gappy):
    result = run_momentum_backtest(
        ["AAA", "BBB"],
        start_date=f"{S[25]:%Y-%m-%d}",
        end_date=f"{S[-1]:%Y-%m-%d}",
        lookback=20,
        top_n=1,
        rebalance_freq="N",
    )

    # BBB can first be ranked 20 sessions after its prices begin: 50/40 beats
    # 100/100, so $100,000 buys 2,000 BBB at 50.
    by_hand = {S[30]: 100_000, S[96]: 100_000, S[98]: 2000 * 60, S[99]: 2000 * 54}
    curve = result.equity_curve
    assert {d: curve[d] for d in by_hand} == pytest.approx(by_hand)
    assert curve.index[0] == S[30]
    assert S[97] not in curve.index
    assert result.benchmark_total_return == pytest.approx(0.10)
    assert result.window.start_limited_by == ["BBB"]
    assert result.window.prices_begin == S[10]
    assert result.window.ranking_days == 20


def test_nothing_is_blamed_when_every_price_is_there(late_and_gappy):
    late_and_gappy["BBB"] = 50.0
    result = run_backtest({"AAA": 0.5, "BBB": 0.5}, rebalance_freq="N", **_window_args())
    # 1,000 AAA from 50 to 121 and 1,000 BBB at 50, over the 99 sessions after the first.
    assert result.total_return == pytest.approx(0.71)
    assert result.annual_return == pytest.approx(1.71 ** (252 / 99) - 1)

    window = result.window
    assert (window.start, window.end) == (S[0], S[-1])
    assert window.start_limited_by == window.end_limited_by == []
    assert window.days_left_out == 0


def test_a_holding_that_stopped_trading_ends_the_window(late_and_gappy):
    late_and_gappy["BBB"] = 50.0
    late_and_gappy.loc[S[81] :, "BBB"] = np.nan
    result = run_equal_weight_backtest(["AAA", "BBB"], **_window_args())
    assert result.end_date == f"{S[80]:%Y-%m-%d}"
    assert result.window.end_limited_by == ["BBB"]
    assert result.benchmark_total_return == pytest.approx(1.0)  # 200 to 400


@pytest.mark.parametrize(
    "run",
    [
        lambda: run_backtest({"AAA": 0.5, "BBB": 0.5}, **_window_args()),
        lambda: run_equal_weight_backtest(["AAA", "BBB"], **_window_args()),
        lambda: run_momentum_backtest(["AAA", "BBB"], lookback=20, top_n=1, **_window_args()),
    ],
    ids=["static", "equal_weight", "momentum"],
)
def test_too_few_shared_days_is_refused_with_the_reason(late_and_gappy, run):
    late_and_gappy.loc[: S[49], "BBB"] = np.nan  # 49 one-day returns, or 29 after ranking
    with pytest.raises(NotEnoughHistory) as refused:
        run()
    window = refused.value.window
    assert window.start_limited_by == ["BBB"]
    assert window.prices_begin == S[50]
    assert window.returns < backtest_engine.MIN_RETURNS


def test_downloaded_prices_are_not_filled(monkeypatch, tmp_path):
    raw = pd.DataFrame(
        {
            ("Close", "AAA"): [1.0, 2.0, 3.0, 4.0],
            ("Close", "BBB"): [np.nan, 5.0, np.nan, 6.0],
        },
        index=S[:4],
    )
    monkeypatch.setattr(backtest_engine, "_CACHE_DIR", str(tmp_path))
    monkeypatch.setattr(backtest_engine, "_PRICE_CACHE", {})
    monkeypatch.setattr(backtest_engine.yf, "download", lambda *a, **k: raw)

    prices = backtest_engine._download_prices(["AAA", "BBB"], "2024-01-02", "2024-01-08")
    assert prices["BBB"].isna().tolist() == [True, False, True, False]


def test_momentum_does_not_earn_the_move_that_made_it_buy(monkeypatch):
    """AAA jumps 50% on February's first session (S[21]), a rebalance day. It can
    only be bought at that day's close, so nobody earns the jump."""
    frame = pd.DataFrame({"AAA": 100.0, "BBB": 110.0, "SPY": 400.0}, index=S)
    frame.iloc[:5, 1] = 100.0  # BBB leads until the jump
    frame.iloc[21:, 0] = 150.0
    monkeypatch.setattr(backtest_engine, "_download_prices", lambda tickers, *a, **k: frame)

    result = run_momentum_backtest(
        ["AAA", "BBB"],
        start_date=f"{S[20]:%Y-%m-%d}",
        end_date=f"{S[-1]:%Y-%m-%d}",
        lookback=20,
        top_n=1,
    )
    assert result.equity_curve.tolist() == pytest.approx([100_000] * 80)


def test_a_rebalance_happens_at_that_days_close(monkeypatch):
    frame = pd.DataFrame({"AAA": 100.0, "BBB": 100.0}, index=S)
    frame.iloc[10:, 0] = 200.0
    frame.iloc[21:, 0] = 220.0  # February's first session
    frame.iloc[30:, 0] = 242.0
    monkeypatch.setattr(backtest_engine, "_download_prices", lambda tickers, *a, **k: frame)

    curve = run_backtest(
        {"AAA": 0.5, "BBB": 0.5}, rebalance_freq="M", benchmark="", **_window_args()
    ).equity_curve
    # 500 of each. The 10th is worth 100,000 + 50,000; the 21st 110,000 + 50,000,
    # which is then split 80,000 / 80,000. AAA's last 10% adds 8,000.
    assert curve[[S[10], S[21], S[30]]].tolist() == pytest.approx([150_000, 160_000, 168_000])
