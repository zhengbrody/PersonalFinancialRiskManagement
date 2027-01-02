"""The shared-exposure view inside the real report: real engine, made-up prices."""

from __future__ import annotations

import pytest

from backend.tests.acceptance import test_report_listings as listings

market, report = listings.market, listings.report
HOLDINGS = {"AAA": 100, "BBB": 100}


def test_it_reads_only_what_the_report_already_fetched(world, market, monkeypatch):
    from backend.app.api.v1 import risk

    market.downloads = 0
    block = report(world, HOLDINGS)["common_exposure"]
    with_it = market.downloads
    monkeypatch.setattr(risk, "_common_exposure_block", lambda *a: None)
    market.downloads = 0
    assert report(world, HOLDINGS)["common_exposure"] is None
    assert market.downloads == with_it

    assert block["status"] == "measured" and block["benchmark"] == "SPY"
    assert block["as_of"] == listings.LAST_CLOSE
    assert (block["holdings"], block["measured"], block["measured_share"]) == (2, 2, 1.0)
    assert [(p["a"], p["b"]) for p in block["pairs"]] == [("AAA", "BBB")]
    assert block["pairs"][0]["share_of_holdings"] == pytest.approx(1.0)


def test_it_uses_the_reports_own_risk_shares(world, market):
    out = report(world, HOLDINGS, cash=4000, loan=2000)
    shares = {row["ticker"]: row["pct"] for row in out["component_var_pct"]}
    for row in out["common_exposure"]["contributors"]:
        assert row["share_of_risk"] == shares[row["ticker"]]
    # Of the holdings, whatever cash or loan stands next to them.
    (a,) = [r for r in out["common_exposure"]["contributors"] if r["ticker"] == "AAA"]
    assert a["share_of_holdings"] == pytest.approx(10000 / 16000)


def test_a_holding_without_a_price_makes_the_measured_share_unknown(world, market):
    block = report(world, {**HOLDINGS, "GONE": 5})["common_exposure"]
    assert block["not_measured"] == ["GONE"] and block["measured_share"] is None
    assert (block["holdings"], block["measured"]) == (3, 2)


def test_no_market_prices_no_market_figures(world, market):
    del market.daily["SPY"]
    block = report(world, HOLDINGS)["common_exposure"]
    assert block["status"] == "measured"
    assert block["market"] is None and block["correlation"] is None
    assert len(block["pairs"]) == 1
