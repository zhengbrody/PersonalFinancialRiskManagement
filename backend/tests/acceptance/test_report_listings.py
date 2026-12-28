"""The risk report of an account with a recently listed holding: real engine, made-up prices."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, data, refused
from backend.tests.acceptance.edges import closes

FALL = 200  # sessions ago: inside the year, before either listing


@pytest.fixture
def market(world):
    """AAA, BBB and SPY fell 20% on one day; AAA moves a little more than SPY."""
    for i, (ticker, price) in enumerate({"AAA": 100.0, "BBB": 60.0, "SPY": 500.0}.items(), 1):
        bars = list(closes(LAST_CLOSE, price, count=480, wave=i).items())
        world.market.close(ticker, [(d, p * 1.25) for d, p in bars[:-FALL]] + bars[-FALL:])
    return world.market


def listed(market, ticker, days, price=50.0):
    market.close(ticker, closes(LAST_CLOSE, price, count=days, wave=7))


def report(world, holdings, **kw):
    world.fresh_market()
    world.db.table("portfolios").clear()
    world.book({t: {"shares": n} for t, n in holdings.items()}, **kw)
    return data(world.call("POST", "/risk/report_from_active", json={}))


def rows(items, key, value):
    return {row[key]: row[value] for row in items}


def test_a_new_listing_does_not_hide_an_earlier_fall(world, market):
    before = report(world, {"AAA": 100, "BBB": 100})
    listed(market, "NEW", 120)
    after = report(world, {"AAA": 100, "BBB": 100, "NEW": 40})

    # Scaled to how the account has moved since, so near the 20% fall, not equal to it.
    assert before["max_drawdown"] < -0.19 and after["max_drawdown"] < -0.15
    assert after["losses"]["current_drawdown"]["pct"] > 0.1
    # What does not involve the new holding is untouched by it.
    for ticker in ("AAA", "BBB"):
        assert after["betas"][ticker] == pytest.approx(before["betas"][ticker], rel=1e-9)
    by_factor = [rows(r["holding_factor_betas"], "ticker", "betas") for r in (before, after)]
    assert by_factor[1]["AAA"] == pytest.approx(by_factor[0]["AAA"], rel=1e-9)
    pair = [r["correlation"]["matrix"][0][1] for r in (before, after)]
    assert before["correlation"]["tickers"] == after["correlation"]["tickers"][:2]
    assert pair[0] == pair[1]
    # The whole chart, not 120 days of it.
    series = [len(r["rolling_volatility"]["series"]) for r in (before, after)]
    assert series[0] == series[1] > 200

    notes = after["data_quality_notes"]
    assert any("Listed recently: NEW (119 trading days)" in n for n in notes)
    assert not any("low-confidence" in n or "market beta" in n for n in notes)


def test_a_holding_too_new_to_count_is_named_and_stood_in_for(world, market):
    listed(market, "NEW", 12)
    before = report(world, {"AAA": 100, "BBB": 100})
    after = report(world, {"AAA": 100, "BBB": 100, "NEW": 40})

    # The others stand in, so the mix and its swings stay; it is not a slice of cash.
    for key in ("annual_volatility", "max_drawdown", "var_95", "cvar_95"):
        assert after[key] == pytest.approx(before[key], rel=1e-9), key
    assert sum(rows(after["component_var_pct"], "ticker", "pct").values()) == pytest.approx(1)
    assert after["correlation"] == before["correlation"]  # the diversification ratio too
    # Without a beta it moves with the market in the stress test, and counts.
    losses = rows(after["stress_asset_losses"], "ticker", "loss_pct")
    assert losses["NEW"] == pytest.approx(-0.10)
    value = {"AAA": 10000, "BBB": 6000, "NEW": 2000}
    expected = sum(value[t] * losses[t] for t in value) / 18000
    assert after["stress_loss"] == pytest.approx(expected)

    notes = " ".join(after["data_quality_notes"])
    assert "NEW: fewer than 30 trading days of prices so far" in notes
    assert "assumed market beta (1.0) for NEW" in notes
    assert "Benchmark data was unavailable" not in notes
    confidence = after["data_confidence"]
    assert [m["missing_reason"] for m in confidence["missing"]] == ["insufficient_history"]
    assert not any(r["code"] == "missing_benchmark_beta" for r in confidence["reason_codes"])


def test_an_account_of_only_new_holdings_is_refused_in_words(world, market):
    listed(market, "NEW", 12)
    world.book({"NEW": {"shares": 40}})
    for path in ("report_from_active", "scenarios", "efficient_frontier"):
        said = refused(world.call("POST", f"/risk/{path}", json={}), "unprocessable")
        assert "None of your holdings has 30 trading days" in said


@pytest.mark.parametrize("holdings", [{"NEW": 40}, {"NEW": 1000, "AAA": 100}])
def test_a_mostly_young_account_has_a_short_history_and_says_so(world, market, holdings):
    # AAA has two years of prices, but is too small a part to stand in for NEW.
    listed(market, "NEW", 45)
    out = report(world, holdings)
    assert any("Only 44 trading days" in n for n in out["data_quality_notes"])
    assert any(r["code"] == "short_history" for r in out["data_confidence"]["reason_codes"])
    # The market is known: only the days are few.
    assert not any("Benchmark" in n for n in out["data_quality_notes"])


def test_the_market_sweep_agrees_with_the_report(world, market):
    listed(market, "NEW", 12)
    listed(market, "YOUNG", 120)
    holdings = {"AAA": 100, "BBB": 100, "NEW": 40, "YOUNG": 40}
    out = report(world, holdings, cash=2000)
    sweep = data(world.call("POST", "/risk/scenarios", json={}))
    fall = next(p for p in sweep["scenarios"] if p["shock_pct"] == -0.10)
    assert fall["pnl_pct"] == pytest.approx(out["stress_loss"])
    assert {row["ticker"] for row in fall["asset_losses"]} == set(holdings)
    assert sweep["observations"] == 479
