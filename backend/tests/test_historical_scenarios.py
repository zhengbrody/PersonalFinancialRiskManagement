"""Tests for POST /api/v1/risk/historical_scenarios.

Active holdings + price history are monkeypatched with a synthetic multi-year
frame so the replay math runs offline + deterministically.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest


def _auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


@pytest.fixture
def fake_hist(monkeypatch):
    from backend.app.services import historical_scenarios as hs

    monkeypatch.setattr(
        hs, "_resolve_active_holdings", lambda user: {"AAPL": {"shares": 10}, "SPY": {"shares": 5}}
    )

    # Daily index from 2007 → today so every episode window is covered.
    idx = pd.bdate_range(start="2007-01-01", end=pd.Timestamp.today().normalize())
    n = len(idx)
    base = np.linspace(50, 200, n)
    # A −30% decline ACROSS the COVID window (peak at start → trough at end),
    # recovering to 1.0 afterward — so the replay sees a real in-window drop.
    factor = np.ones(n)
    mask = (idx >= "2020-02-19") & (idx <= "2020-03-23")
    if mask.any():
        factor[mask] = np.linspace(1.0, 0.7, int(mask.sum()))
    frame = pd.DataFrame(
        {"AAPL": base * factor, "SPY": base * 1.5 * factor, "MSFT": base}, index=idx
    )
    from backend.app.services import market_data as md

    monkeypatch.setattr(md, "get_price_history", lambda tickers, *, days=6800, **k: frame)
    return frame


def test_historical_requires_bearer(test_client):
    assert test_client.post("/api/v1/risk/historical_scenarios").status_code == 401


def test_historical_happy(test_client, mint_token, fake_hist):
    resp = test_client.post("/api/v1/risk/historical_scenarios", headers=_auth(mint_token))
    assert resp.status_code == 200, resp.json()
    scenarios = resp.json()["data"]["scenarios"]
    labels = {s["label"] for s in scenarios}
    assert "COVID-19 crash" in labels
    covid = next(s for s in scenarios if s["label"] == "COVID-19 crash")
    # The synthetic 2020 dip → a negative portfolio return that quarter.
    assert covid["portfolio_return"] is not None and covid["portfolio_return"] < 0
    assert covid["market_return"] is not None
    assert (covid["coverage"], covid["missing"]) == (1.0, [])
    assert any("today's weights" in note for note in resp.json()["data"]["notes"])


def test_historical_no_market_data(test_client, mint_token, monkeypatch):
    from backend.app.services import historical_scenarios as hs

    monkeypatch.setattr(hs, "_resolve_active_holdings", lambda user: {"AAPL": {"shares": 1}})
    from backend.app.services import market_data as md

    monkeypatch.setattr(md, "get_price_history", lambda *a, **k: pd.DataFrame())
    resp = test_client.post("/api/v1/risk/historical_scenarios", headers=_auth(mint_token))
    assert resp.status_code == 422


# ── recovery: first return to the start after the low inside the episode ──


def _recover(path, *, holes=()):
    """Replay one holding whose episode is the first three trading days."""
    from backend.app.services import historical_scenarios as hs

    days = pd.bdate_range("2020-03-02", periods=len(path))
    prices = pd.DataFrame({"AAA": [float(v) for v in path]}, index=days)
    prices.iloc[list(holes)] = np.nan
    levels = hs._levels(prices, {"AAA": 1.0})
    return hs._recovery(levels, days[2].strftime("%Y-%m-%d"))


@pytest.mark.parametrize(
    "path",
    [
        [100, 80, 85, 100],
        [100, 80, 85, 100, 70, 75],  # a later fall does not undo it
        [100, 80, 85, 100, 70, 75, 100],
    ],
)
def test_recovery_is_the_first_return_after_the_low_inside_the_episode(path):
    got = _recover(path)
    assert (got["recovery_status"], got["recovery_days"]) == ("recovered", 3)
    assert got["recovery_as_of"] == "2020-03-05"


def test_recovery_edge_cases():
    never_fell = _recover([100, 101, 102, 90, 80])
    assert (never_fell["recovery_status"], never_fell["recovery_days"]) == ("did_not_fall", None)
    inside = _recover([100, 90, 100, 60])
    assert (inside["recovery_status"], inside["recovery_days"]) == ("recovered", 2)
    waiting = _recover([100, 80, 85, 90, 99])
    assert (waiting["recovery_status"], waiting["recovery_as_of"]) == (
        "not_recovered",
        "2020-03-06",
    )
    # Day 3 has no price: the first day known to be back is day 4.
    hole = _recover([100, 80, 85, 100, 100], holes=[3])
    assert (hole["recovery_status"], hole["recovery_days"]) == ("recovered", 4)


@pytest.mark.parametrize("later", [[90], [100]])
def test_a_long_silence_hides_whether_it_recovered(later):
    """Six sessions without a price after the low. One day more or less is fine."""
    silent = _recover([100, 80, 85, *[1] * 6, *later], holes=range(3, 9))
    assert (silent["recovery_status"], silent["recovery_days"]) == ("unknown", None)
    assert "6 trading days after 2020-03-04" in silent["recovery_note"]
    short = _recover([100, 80, 85, *[1] * 5, *later], holes=range(3, 8))
    assert short["recovery_status"] == ("recovered" if later == [100] else "not_recovered")
    assert short["recovery_note"] is None


def test_silence_after_the_recovery_changes_nothing():
    got = _recover([100, 80, 100, *[1] * 8, 90], holes=range(3, 11))
    assert (got["recovery_status"], got["recovery_days"]) == ("recovered", 2)


def _run(monkeypatch, holdings, frame, basis=None):
    from backend.app.services import historical_scenarios as hs
    from backend.app.services import market_data as md

    def history(tickers, *, days, provenance):
        provenance["basis"] = {t: basis or "adjusted_close" for t in tickers}
        return frame[[t for t in tickers if t in frame.columns]]

    monkeypatch.setattr(hs, "_resolve_active_holdings", lambda user: holdings)
    monkeypatch.setattr(md, "get_price_history", history)
    data = hs.run_historical_scenarios(user=None)
    return data, {row["label"]: row for row in data["scenarios"]}


def _frame(**paths):
    days = pd.bdate_range("2018-06-01", "2026-12-15")
    return pd.DataFrame(
        {t: pd.Series(v, index=days) if np.isscalar(v) else v for t, v in paths.items()}
    )


def test_a_holding_without_a_price_is_never_full_coverage(monkeypatch):
    """Two stocks held, one priced: the total is unknown, so is the share."""
    holdings = {"AAA": {"shares": 10}, "ZZZ": {"shares": 10}, "C1": {"asset_type": "option"}}
    data, rows = _run(monkeypatch, holdings, _frame(AAA=100.0, SPY=100.0))
    assert rows["COVID-19 crash"]["coverage"] is None
    assert rows["COVID-19 crash"]["missing"] == ["ZZZ"]
    assert (data["unpriced"], data["options_excluded"]) == (["ZZZ"], ["C1"])
    assert "options" in data["notes"][1]


def test_coverage_is_the_share_that_traded_then(monkeypatch):
    days = pd.bdate_range("2021-01-04", "2026-12-15")
    young = pd.Series(50.0, index=days)
    holdings = {"AAA": {"shares": 30}, "NEW": {"shares": 20}}
    _, rows = _run(monkeypatch, holdings, _frame(AAA=100.0, SPY=100.0, NEW=young))
    covid, bear = rows["COVID-19 crash"], rows["2022 bear market"]
    assert (covid["coverage"], covid["missing"]) == (0.75, ["NEW"])  # 3,000 of 4,000
    assert (bear["coverage"], bear["missing"]) == (1.0, [])


def test_an_episode_before_the_price_history_is_unknown_not_unrecovered(monkeypatch):
    _, rows = _run(monkeypatch, {"AAA": {"shares": 1}}, _frame(AAA=100.0, SPY=100.0))
    crisis = rows["Global Financial Crisis"]
    assert crisis["recovery_status"] == "unknown"
    assert crisis.get("portfolio_return") is None and crisis["missing"] == ["AAA"]


def test_a_gap_is_not_filled_in_and_the_index_uses_the_same_dates():
    """AAA has no price on days 2 and 3, so the pair has no known value then."""
    from backend.app.services import historical_scenarios as hs

    days = pd.bdate_range("2020-03-02", periods=5)
    frame = pd.DataFrame(
        {
            "AAA": [100, np.nan, np.nan, 90, 95.0],
            "BBB": [100, 60, 60, 100, 100.0],
            "SPY": [200, 100, 120, 180, 190.0],
        },
        index=days,
    )
    got = hs._episode(frame, {"AAA": 0.5, "BBB": 0.5}, "2020-03-02", "2020-03-06")
    assert got["max_drawdown"] == pytest.approx(-0.05)
    assert got["portfolio_return"] == pytest.approx(-0.025)
    assert got["market_return"] == pytest.approx(-0.05)


def test_a_holding_paused_for_weeks_is_left_out_and_named():
    from backend.app.services import historical_scenarios as hs

    days = pd.bdate_range("2020-02-19", "2020-03-23")
    frame = pd.DataFrame({"AAA": 100.0, "BBB": 100.0}, index=days)
    frame.iloc[3:15, 1] = np.nan
    got = hs._episode(frame, {"AAA": 0.6, "BBB": 0.4}, "2020-02-19", "2020-03-23")
    assert (got["coverage"], got["missing"]) == (0.6, ["BBB"])


def test_an_episode_the_data_stops_inside_is_unknown():
    from backend.app.services import historical_scenarios as hs

    days = pd.bdate_range("2020-02-19", "2020-03-06")
    frame = pd.DataFrame({"AAA": 100.0}, index=days)
    assert hs._episode(frame, {"AAA": 1.0}, "2020-02-19", "2020-03-23") is None


def test_the_notes_say_whether_dividends_are_in_it(monkeypatch):
    holdings, frame = {"AAA": {"shares": 1}}, _frame(AAA=100.0, SPY=100.0)
    assert any(
        "Dividends are included" in n for n in _run(monkeypatch, holdings, frame)[0]["notes"]
    )
    data, _ = _run(monkeypatch, holdings, frame, basis="split_adjusted_price")
    assert any("dividends are not included" in n for n in data["notes"])


def test_a_coin_before_it_traded_is_not_covered_and_never_zero(monkeypatch):
    """BTC-USD trades every day from 2018-09-24 here: the 2018 Q4 selloff
    starts before that, so it is named missing and the share is below one."""
    days = pd.date_range("2018-09-24", "2026-12-15")
    coin = pd.Series(np.linspace(6000.0, 60000.0, len(days)), index=days)
    asked: list[list[str]] = []

    def history(tickers, **k):
        asked.append(sorted(tickers))
        return _frame(AAA=100.0, SPY=100.0).join(coin.rename("BTC-USD"), how="outer")

    holdings = {
        "AAA": {"shares": 30},
        "BTC-USD": {"shares": 0.05, "asset_type": "crypto"},
        "FOO-USD": {"shares": 9, "asset_type": "crypto"},
    }
    from backend.app.services import historical_scenarios as hs
    from backend.app.services import market_data as md

    monkeypatch.setattr(hs, "_resolve_active_holdings", lambda user: holdings)
    monkeypatch.setattr(md, "get_price_history", history)
    data = hs.run_historical_scenarios(user=None)
    rows = {row["label"]: row for row in data["scenarios"]}
    q4 = rows["2018 Q4 selloff"]
    assert set(q4["missing"]) == {"BTC-USD", "FOO-USD"} and q4["coverage"] is None
    covid = rows["COVID-19 crash"]
    assert covid["missing"] == ["FOO-USD"] and covid["portfolio_return"] is not None
    assert asked == [["AAA", "BTC-USD", "SPY"]]
    assert data["unpriced"] == ["FOO-USD"]
    assert data["notes"][0].startswith("This replays the stocks, funds and coins you hold")
