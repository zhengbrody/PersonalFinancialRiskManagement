"""A price that is missing stays missing: no return is measured across it."""

from __future__ import annotations

import ast
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from backend.app.api.v1 import risk
from backend.app.services import market_data, var_backtest
from libs.mindmarket_core.market_calendar import is_session

ROOT = Path(__file__).resolve().parents[2]


def test_every_return_calculation_states_its_fill_rule():
    """Pandas 2 fills gaps unless told not to, and pandas 3 does the opposite."""
    files = [
        *ROOT.glob("*.py"),
        *(ROOT / "libs").rglob("*.py"),
        *(ROOT / "engine").rglob("*.py"),
        *(ROOT / "backend/app").rglob("*.py"),
        *(ROOT / "backend/mcp_server").rglob("*.py"),
    ]
    silent = [
        f"{path.relative_to(ROOT)}:{node.lineno}"
        for path in files
        for node in ast.walk(ast.parse(path.read_text()))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "pct_change"
        and "fill_method" not in {k.arg for k in node.keywords}
    ]
    assert silent == []


@pytest.fixture
def halted():
    """120 sessions near 100. HALT has no price for four of them and reopens at
    half; CRASH really falls 20% in one session."""
    days = [d for d in pd.bdate_range("2026-03-02", periods=130) if is_session(d.date())][:120]
    wobble = 100 * (1 + 0.001 * (np.arange(120) % 2))
    frame = pd.DataFrame({"HALT": wobble, "CRASH": wobble}, index=pd.DatetimeIndex(days))
    frame.iloc[60:64, 0] = np.nan
    frame.iloc[64:, 0] *= 0.5
    frame.iloc[90:, 1] *= 0.8
    return frame


def test_a_reopening_is_not_a_one_day_loss_but_a_crash_is(halted, monkeypatch):
    monkeypatch.setattr(market_data, "get_price_history", lambda tickers, **kw: halted[tickers])

    def worst(ticker):
        monkeypatch.setattr(
            var_backtest, "_resolve_active_holdings", lambda user: {ticker: {"shares": 1}}
        )
        out = var_backtest.run_var_backtest(user=None)
        return out["n_days"], out["worst_day"]

    # 119 moves less the four halted sessions and the reopening one.
    days, loss = worst("HALT")
    assert days == 114 and loss < 0.002
    days, loss = worst("CRASH")
    assert days == 119 and loss == pytest.approx(0.2, abs=0.002)


def test_the_current_drawdown_does_not_count_the_gap(halted):
    _, _, drawdown = risk._one_day_downside(halted, {"HALT": 1.0}, risk_scale=1.0)
    assert drawdown < 0.01
    _, _, drawdown = risk._one_day_downside(halted, {"CRASH": 1.0}, risk_scale=1.0)
    assert drawdown == pytest.approx(0.2, abs=0.002)


def test_a_day_the_whole_frame_lacks_is_not_bridged():
    days = pd.DatetimeIndex(["2026-12-14", "2026-12-15", "2026-12-17"])  # no Wednesday
    frame = pd.DataFrame({"AAA": [100.0, 101.0, 50.0]}, index=days)
    (row,) = risk._component_return_rows(frame, {"AAA": 1.0})
    assert row.contribution == pytest.approx(0.01 * 252)


def test_the_var_check_names_the_holdings_it_does_not_cover(halted, monkeypatch):
    holdings = {"CRASH": {"shares": 1}, "GONE": {"shares": 5}, "C1": {"asset_type": "option"}}
    monkeypatch.setattr(var_backtest, "_resolve_active_holdings", lambda user: holdings)
    monkeypatch.setattr(market_data, "get_price_history", lambda tickers, **kw: halted[["CRASH"]])
    assert var_backtest.run_var_backtest(user=None)["left_out"] == ["C1", "GONE"]
