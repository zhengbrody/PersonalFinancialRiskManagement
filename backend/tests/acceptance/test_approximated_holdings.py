"""A holding the report can only approximate is named, and never reads as low risk."""

from __future__ import annotations

import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, data
from backend.tests.acceptance.edges import closes, sessions
from backend.tests.acceptance.test_report_listings import listed, market, report  # noqa: F401

CALM = {"AAA": 100, "BBB": 100}


def halted(market, ticker, price=50.0):
    """Priced every day, but it has not traded for a month: the engine refuses it."""
    bars = list(closes(LAST_CLOSE, price, count=480, wave=5).items())
    market.close(ticker, bars[:-22] + [(day, price) for day, _ in bars[-22:]])


def one(out, ticker):
    (row,) = [h for h in out["approximations"]["holdings"] if h["ticker"] == ticker]
    return row


def statuses(out):
    return {d["key"]: d["status"] for d in out["dimensions"]}


def diagnosis(world, out, score=800):
    payload = {
        "source": "risk",
        "overall_score": score,
        "metrics": {k: out[k] for k in ("annual_volatility", "max_drawdown")},
        "data_confidence": out["data_confidence"],
        "low_readings_withheld": bool((out["approximations"] or {}).get("low_readings_withheld")),
    }
    return data(world.call("POST", "/risk/explain", json=payload))


def test_an_account_with_full_histories_has_nothing_to_list(world, market):  # noqa: F811
    out = report(world, CALM)
    assert out["approximations"] is None
    assert diagnosis(world, out)["severity"] == "low"


def test_a_holding_counted_as_cash_is_not_evidence_of_low_risk(world, market):  # noqa: F811
    before = report(world, CALM)
    halted(market, "HALT")
    out = report(world, {**CALM, "HALT": 300})

    # The report's own figures are unchanged by this: half the account is "cash".
    assert out["annual_volatility"] < 0.6 * before["annual_volatility"]
    row = one(out, "HALT")
    assert (row["reason"], row["treatment"]) == ("no_price", "counted_as_cash")
    assert row["market_value"] == pytest.approx(15000)
    assert row["share_of_assets"] == pytest.approx(15000 / 31000)
    assert "counted as cash" in row["explanation"]
    assert out["approximations"]["low_readings_withheld"] is True

    assert out["rolling_volatility"]["state"] != "calm"
    for key in ("volatility", "beta", "drawdown", "liquidity"):
        assert statuses(out)[key] == "n/a", key
    (vol,) = [d for d in out["dimensions"] if d["key"] == "volatility"]
    assert vol["display"] and "HALT is only approximated" in vol["explanation"]
    assert vol["contribution"] is None and vol["percentile"] is None

    confidence = out["data_confidence"]
    assert [m["field"] for m in confidence["missing"]] == ["price (HALT)"]
    assert confidence["critical_coverage"] == pytest.approx(16 / 31, abs=1e-3)
    assert confidence["label"] != "high"

    said = diagnosis(world, out)
    assert said["severity"] != "low" and "Low risk" not in said["headline"]
    assert "only approximated" in said["summary_bullets"][0]
    assert not any("Below our warning levels" in b for b in said["summary_bullets"])


def test_a_holding_stood_in_for_is_not_evidence_of_low_risk(world, market):  # noqa: F811
    listed(market, "NEW", 12)
    out = report(world, {**CALM, "NEW": 100})
    row = one(out, "NEW")
    assert (row["reason"], row["treatment"]) == ("short_history", "others_stand_in")
    assert row["trading_days"] == 11 and "11 trading days" in row["explanation"]
    assert row["market_value"] == pytest.approx(5000)
    assert row["share_of_assets"] == pytest.approx(5 / 21)
    assert not {"calm", "normal"} & {statuses(out)[k] for k in ("volatility", "beta")}
    assert diagnosis(world, out)["severity"] != "low"


@pytest.mark.parametrize(
    "shares,treatment,words",
    [
        (100, "others_stand_in_before_listing", "the rest of the account stands in"),
        (1000, "history_starts_at_listing", "starts at its listing"),
    ],
)
def test_the_time_before_a_listing_is_named(world, market, shares, treatment, words):  # noqa: F811
    listed(market, "NEW", 120)
    out = report(world, {**CALM, "NEW": shares})
    row = one(out, "NEW")
    assert (row["reason"], row["treatment"]) == ("before_listing", treatment)
    assert row["trading_days"] == 119 and words in row["explanation"]
    assert "calm" not in {statuses(out)[k] for k in ("volatility", "drawdown", "beta")}
    assert diagnosis(world, out)["severity"] != "low"


def test_a_holding_without_any_price_has_no_value_and_no_share(world, market):  # noqa: F811
    out = report(world, {**CALM, "GONE": 5})
    row = one(out, "GONE")
    assert (row["reason"], row["treatment"]) == ("no_price", "left_out")
    assert row["market_value"] is None and row["share_of_assets"] is None
    assert out["approximations"]["share_of_assets"] is None
    assert out["approximations"]["low_readings_withheld"] is True
    assert statuses(out)["volatility"] == "n/a"


def test_an_old_price_is_named_without_a_value(world, market):  # noqa: F811
    bars = closes(LAST_CLOSE, 50.0, count=480, wave=5)
    last = sessions(LAST_CLOSE, 15)[0]
    market.close("OLD", {d: p for d, p in bars.items() if d <= last})
    row = one(report(world, {**CALM, "OLD": 10}), "OLD")
    assert (row["reason"], row["treatment"]) == ("no_price", "last_close_used")
    assert last in row["explanation"] and row["market_value"] is None


def test_an_option_without_a_price_is_named(world, market):  # noqa: F811
    world.fresh_market()
    world.book(
        {
            "AAA": {"shares": 100},
            "AAA270319P00090000": {
                "asset_type": "option",
                "underlying": "AAA",
                "option_type": "put",
                "option_side": "long",
                "strike": 90.0,
                "expiry": "2027-03-19",
                "contract_multiplier": 100,
                "shares": 1,
            },
        }
    )
    out = data(world.call("POST", "/risk/report_from_active", json={}))
    row = one(out, "AAA270319P00090000")
    assert (row["reason"], row["treatment"]) == ("no_price", "option_unpriced")
    assert row["market_value"] is None


def test_a_part_too_small_to_matter_is_named_but_hides_nothing(world, market):  # noqa: F811
    halted(market, "HALT")
    before, out = report(world, CALM), report(world, {**CALM, "HALT": 10})
    assert one(out, "HALT")["share_of_assets"] < 0.05
    assert out["approximations"]["low_readings_withheld"] is False
    assert statuses(out) == statuses(before)


def test_largest_first_and_unknown_before_all(world, market):  # noqa: F811
    halted(market, "HALT")
    listed(market, "NEW", 12)
    out = report(world, {**CALM, "HALT": 20, "NEW": 100, "GONE": 1})
    assert [h["ticker"] for h in out["approximations"]["holdings"]] == ["GONE", "NEW", "HALT"]
    assert out["approximations"]["share_of_assets"] is None
    out = report(world, {**CALM, "HALT": 20, "NEW": 100})
    assert [h["ticker"] for h in out["approximations"]["holdings"]] == ["NEW", "HALT"]
    assert out["approximations"]["share_of_assets"] == pytest.approx(6 / 22)


def test_the_export_lists_them_before_any_figure(world, market):  # noqa: F811
    halted(market, "HALT")
    out = report(world, {**CALM, "HALT": 300})
    page = world.call("POST", "/reports/portfolio/html", json={"report": out}).text
    at = page.index("Holdings this report only approximates")
    assert at < page.index("Key metrics") and "counted as cash" in page[at:]
    plain = world.call("POST", "/reports/portfolio/html", json={"report": report(world, CALM)}).text
    assert "only approximates" not in plain
