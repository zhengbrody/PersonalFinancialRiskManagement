"""Contract tests for ``POST /api/v1/quant/attribution``.

The active-holdings resolver and market data are monkeypatched so the route
runs offline; the wire-shape tests also fake the summary.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from libs.mindmarket_core.market_calendar import is_session


def _sessions(n: int) -> pd.DatetimeIndex:
    days = [d for d in pd.bdate_range("2024-01-02", periods=n + 20) if is_session(d.date())]
    return pd.DatetimeIndex(days[:n])


def _auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


@pytest.fixture
def fake_attr(monkeypatch):
    from backend.app.services import quant_attribution as qa

    monkeypatch.setattr(
        qa, "_resolve_active_holdings", lambda user: {"AAPL": {"shares": 10}, "MSFT": {"shares": 5}}
    )

    from backend.app.services import market_data as md

    # weights are now derived from this frame's latest row (single fetch).
    frame = pd.DataFrame({"AAPL": 1.2, "MSFT": 2.2, "SPY": 3.2}, index=_sessions(100))
    monkeypatch.setattr(md, "get_price_history", lambda tickers, *, days=730, **k: frame)

    import performance_attribution as pa

    monkeypatch.setattr(
        pa,
        "get_attribution_summary",
        lambda w, prices, benchmark_ticker="SPY": {
            "tracking_error": 0.04,
            "information_ratio": 0.6,
            "hit_ratio": 0.55,
            "active_return_annual": 0.03,
            "benchmark_return": 0.10,
            "holdings": [
                {"ticker": "AAPL", "weight": 0.6, "period_return": 0.2, "ahead": 0.06},
                {"ticker": "MSFT", "weight": 0.4, "period_return": None, "ahead": None},
            ],
            "factor": {
                "alpha": 0.02,
                "r_squared": 0.88,
                "residual_return": 0.005,
                "factor_betas": {"SPY": 1.05, "QQQ": 0.3},
                "factor_contributions": {"SPY": 0.04, "QQQ": 0.01},
            },
        },
    )
    return qa


def test_attribution_requires_bearer(test_client):
    assert test_client.post("/api/v1/quant/attribution").status_code == 401


def test_attribution_happy(test_client, mint_token, fake_attr):
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    data = resp.json()["data"]
    assert data["information_ratio"] == 0.6
    assert data["benchmark_return"] == 0.10
    assert data["holdings"][0] == {
        "ticker": "AAPL",
        "weight": 0.6,
        "period_return": 0.2,
        "ahead": 0.06,
    }
    assert data["holdings"][1]["ahead"] is None
    assert data["factor"]["factor_betas"]["SPY"] == 1.05


def test_attribution_needs_two_holdings(test_client, mint_token, monkeypatch):
    from backend.app.services import quant_attribution as qa

    monkeypatch.setattr(qa, "_resolve_active_holdings", lambda user: {"AAPL": {"shares": 10}})
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 422


# ── days on which a holding has no price ─────────────────────────────


@pytest.fixture
def late_and_gappy(monkeypatch):
    """100 sessions. BBB's prices begin on the 11th and one is missing near the
    end. AAA and SPY both double before BBB exists."""
    from backend.app.services import market_data as md
    from backend.app.services import quant_attribution as qa

    frame = pd.DataFrame({"AAA": 100.0, "BBB": 50.0, "SPY": 400.0}, index=_sessions(100))
    frame.iloc[:5, 0] = 50.0
    frame.iloc[96:, 0] = [110.0, 121.0, 121.0, 121.0]
    frame.iloc[:11, 1] = [np.nan] * 10 + [40.0]
    frame.iloc[97:, 1] = [np.nan, 60.0, 54.0]
    frame.iloc[:10, 2] = 200.0
    frame.iloc[97:, 2] = [420.0, 440.0, 440.0]
    asked: list[str] = []

    def history(tickers, *, days=730, **k):
        asked.extend(tickers)
        return frame

    monkeypatch.setattr(md, "get_price_history", history)
    # 54 AAA at 121 and 121 BBB at 54: half the value in each.
    holdings = {"AAA": {"shares": 54}, "BBB": {"shares": 121}}
    monkeypatch.setattr(qa, "_resolve_active_holdings", lambda user: holdings)
    return frame, holdings, asked


def test_the_benchmark_covers_the_same_days_as_the_portfolio(
    test_client, mint_token, late_and_gappy
):
    frame, _, _ = late_and_gappy
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    data = resp.json()["data"]

    # From BBB's first price: AAA 100 to 121, BBB 40 to 54, SPY 400 to 440.
    assert data["benchmark_return"] == pytest.approx(0.10)
    ahead = {row["ticker"]: row["ahead"] for row in data["holdings"]}
    assert ahead == pytest.approx({"AAA": 0.5 * (0.21 - 0.10), "BBB": 0.5 * (0.35 - 0.10)})
    # One-day active returns: +12.5% on the 12th, +5% on the 97th, -5% on the
    # last, 84 flat days. None across the missing day.
    one_day = [0.5 * 0.25, *[0.0] * 84, 0.5 * 0.10, 0.5 * -0.10]
    assert data["active_return_annual"] == pytest.approx(np.mean(one_day) * 252)
    assert data["tracking_error"] == pytest.approx(np.std(one_day, ddof=1) * np.sqrt(252))
    assert data["observations"] == 87
    assert data["start_date"] == f"{frame.index[10]:%Y-%m-%d}"
    assert data["start_limited_by"] == ["BBB"]
    assert data["notes"] == [
        "Starts on Jan 17, 2024, when BBB's prices begin.",
        "1 trading day is skipped because a price was missing. The total includes the change "
        "across it; figures built from daily moves, such as volatility, do not.",
    ]


def test_attribution_over_too_few_shared_days_is_a_422_with_the_reason(
    test_client, mint_token, late_and_gappy
):
    frame, _, _ = late_and_gappy
    frame.iloc[:60, 1] = np.nan
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 422
    error = resp.json()["error"]
    assert error["code"] == "unprocessable"  # the panel shows this message as is
    assert error["message"].startswith("BBB's prices begin on ")
    assert "That leaves 37 trading days to measure" in error["message"]


def test_attribution_leaves_options_and_unpriced_holdings_out_and_says_so(
    test_client, mint_token, late_and_gappy
):
    _, holdings, asked = late_and_gappy
    holdings["AAA270115C00150000"] = {"shares": 1, "asset_type": "option"}
    holdings["NOPE"] = {"shares": 3}
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    assert "AAA270115C00150000" not in asked
    assert resp.json()["data"]["notes"][-2:] == [
        "NOPE is left out because it has no usable prices here. The other holdings fill its "
        "place.",
        "Your options are left out.",
    ]


def test_attribution_without_benchmark_prices_is_refused(test_client, mint_token, late_and_gappy):
    """The portfolio's own return is not a return above the benchmark."""
    frame, _, _ = late_and_gappy
    del frame["SPY"]
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 422
    assert resp.json()["error"]["code"] == "no_market_data"


def test_an_unsupported_coin_is_named_and_not_fetched(
    test_client, mint_token, late_and_gappy, monkeypatch
):
    from backend.app.services import quant_attribution as qa

    _, holdings, asked = late_and_gappy
    book = {**holdings, "BNB-USD": {"shares": 2, "asset_type": "crypto"}}
    monkeypatch.setattr(qa, "_resolve_active_holdings", lambda user: book)
    resp = test_client.post("/api/v1/quant/attribution", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    assert "BNB-USD" not in asked
    assert "BNB-USD is left out: this coin is not supported yet." in resp.json()["data"]["notes"]
