"""The model check over HTTP: real price layer, made-up prices and accounts."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, data, refused
from libs.mindmarket_core.market_calendar import is_session

DAYS = 800  # sessions: a little more than the check asks for
DRIFT = {"AAA": 0.0015, "BBB": -0.0005, "CCC": 0.0}


def bars(seed: int, drift: float = 0.0, *, count: int = DAYS, every_day: bool = False) -> dict:
    """Random closes that end at the last close. ``every_day``: weekends as well."""
    span = pd.date_range(end=LAST_CLOSE, periods=count if every_day else count * 2)
    days = [d for d in span if every_day or is_session(d.date())][-count:]
    steps = np.random.default_rng(seed).normal(drift, 0.015, len(days))
    return dict(zip([d.strftime("%Y-%m-%d") for d in days], (50 * np.cumprod(1 + steps)).tolist()))


@pytest.fixture
def market(world):
    for seed, (ticker, drift) in enumerate(DRIFT.items(), 1):
        world.market.close(ticker, bars(seed, drift))
    return world.market


STOCKS = {"AAA": {"shares": 20}, "BBB": {"shares": 150}, "CCC": {"shares": 40}}


def check(world, holdings=None, **capital) -> dict:
    world.fresh_market()
    world.db.table("portfolios").clear()
    world.book(holdings or STOCKS, **capital)
    return data(world.call("POST", "/risk/var_backtest"))["out_of_sample"]


def by_method(out: dict) -> dict:
    return {row["method"]: row for row in [out["shown"], *out["compared_with"]]}


def test_it_measures_what_it_says(world, market):
    """Recomputed here in plain loops from the closes the market served."""
    out = check(world)
    p = np.array([market.daily[t][-len(window(market)) :] for t in STOCKS]).T
    held = np.array([h["shares"] for h in STOCKS.values()])
    moves = p[1:] / p[:-1] - 1
    outcome, stated = [], {"historical": [], "normal": [], "fixed": []}
    for day in range(252, len(moves)):
        value = p[day] * held  # the close before this day's move
        year = moves[day - 252 : day] @ (value / value.sum())
        outcome.append(moves[day] @ (value / value.sum()))
        stated["historical"].append(np.percentile(year, 5))
        stated["normal"].append(-1.645 * np.std(year, ddof=1))
        stated["fixed"].append(stated["historical"][0])
    outcome = np.array(outcome)

    assert out["status"] == "checked" and out["reason"] is None
    assert (out["training_days"], out["test_days"]) == (252, len(outcome))
    assert out["test_days"] >= 490  # two years
    assert out["expected_breaches"] == pytest.approx(0.05 * len(outcome))
    assert out["last_test_day"] == LAST_CLOSE
    assert out["shown"]["method"] == "historical"
    rows = by_method(out)
    assert set(rows) == set(stated)
    for method, level in stated.items():
        gap = outcome - np.array(level)
        loss = np.where(gap < 0, -0.95 * gap, 0.05 * gap)
        assert rows[method]["breaches"] == (gap < 0).sum() > 0, method
        assert rows[method]["average_quantile_loss"] == pytest.approx(loss.mean(), rel=1e-9)
    assert "share counts you hold now" in out["notes"][0]


def window(market) -> list:
    """The closes inside the three calendar years the check asks for."""
    first = pd.Timestamp("2026-12-09") - pd.Timedelta(days=3 * 365)
    return [d for d in market.daily["AAA"].index if d >= first]


def test_cash_and_a_loan_change_nothing_and_are_named_as_not_covered(world, market):
    plain = check(world)
    for capital in (dict(cash=5000), dict(loan=3000), dict(cash=100, loan=1_000_000)):
        assert check(world, **capital) == plain
    said = " ".join(plain["notes"])
    assert "Cash, loans and options are not in this check" in said
    assert "not of your own money" in said


def test_what_it_does_not_cover_is_named_with_the_reason(world, market):
    plain = check(world)
    market.close("NEW", bars(9, count=120))
    out = check(
        world,
        {
            **STOCKS,
            "NEW": {"shares": 10},
            "GONE": {"shares": 5},
            "BNB-USD": {"shares": 2, "asset_type": "crypto"},
            "AAA270319P00040000": {
                "asset_type": "option",
                "underlying": "AAA",
                "option_type": "put",
                "option_side": "long",
                "strike": 40.0,
                "expiry": "2027-03-19",
                "contract_multiplier": 100,
                "shares": 1,
            },
        },
    )
    rows = {row["ticker"]: row for row in out["not_covered"]}
    assert {t: r["reason"] for t, r in rows.items()} == {
        "NEW": "short_history",
        "GONE": "no_price",
        "BNB-USD": "unsupported_asset",
        "AAA270319P00040000": "option",
    }
    assert rows["NEW"]["trading_days"] == 119
    assert 0 < rows["NEW"]["share_of_priced"] < 0.5
    assert rows["GONE"]["share_of_priced"] is None  # unknown, not zero
    # The rest is checked as if the others were not there.
    for key in ("shown", "compared_with", "test_days", "first_test_day"):
        assert out[key] == plain[key]


def test_mostly_one_recent_listing_gets_no_verdict(world, market):
    market.close("NEW", bars(9, count=120))
    out = check(world, {**STOCKS, "NEW": {"shares": 100_000}})
    assert out["status"] == "unavailable"
    assert "NEW (119)" in out["reason"] and "502" in out["reason"]
    assert out["shown"] is None and out["compared_with"] == []
    assert out["test_days"] == 0 and out["expected_breaches"] is None


def test_one_day_too_few_gets_no_verdict(world):
    world.market.close("AAA", bars(1, count=502))  # 501 returns
    out = check(world, {"AAA": {"shares": 1}})
    assert out["status"] == "unavailable" and "AAA (501)" in out["reason"]
    world.market.close("AAA", bars(1, count=503))
    out = check(world, {"AAA": {"shares": 1}})
    assert out["status"] == "checked" and out["test_days"] == 250


def test_a_listing_too_new_for_the_sample_does_not_block_the_check(world, market):
    market.close("NEW", bars(9, count=20))
    world.book({**STOCKS, "NEW": {"shares": 1}})
    body = data(world.call("POST", "/risk/var_backtest"))
    assert body["out_of_sample"]["status"] == "checked"
    assert body["n_days"] == 0 and body["var_95"] is None and body["coverage_95"] is None
    world.fresh_market()
    world.db.table("portfolios").clear()
    world.book({"NEW": {"shares": 1}})
    assert "60 days" in refused(world.call("POST", "/risk/var_backtest"))


def test_missing_days_are_left_out_and_counted(world, market):
    plain = check(world)
    gone = list(bars(2))[-10:-7]
    market.daily["BBB"] = market.daily["BBB"].drop(pd.DatetimeIndex(gone))
    out = check(world)
    assert out["days_left_out"] == 4  # three days without a close, and the day after
    assert out["test_days"] == plain["test_days"] - 4


def test_a_zero_price_is_a_missing_price(world, market):
    prices = bars(1, DRIFT["AAA"])
    day = sorted(prices)[-100]
    market.close("AAA", {d: p for d, p in prices.items() if d != day})
    missing = check(world)
    market.close("AAA", {**prices, day: 0.0})
    assert check(world) == missing
    assert missing["status"] == "checked"


@pytest.mark.parametrize(
    "growth, count", [(0.004, "too_many"), (-0.004, "too_few"), (0, "in_line")]
)
def test_it_says_which_way_the_figure_was_wrong(world, market, growth, count):
    """Swings that keep growing beat a figure made of the year before, and the reverse."""
    steady = bars(1)
    closes = np.array([steady[d] for d in sorted(steady)])
    steps = np.diff(np.log(closes)) * np.exp(growth * np.arange(len(closes) - 1)) / 3
    market.close("AAA", dict(zip(sorted(steady), 50 * np.exp(np.r_[0, np.cumsum(steps)]))))
    shown = check(world, {"AAA": {"shares": 20}})["shown"]
    assert shown["count"] == count
    assert (shown["p_count"] < 0.05) == (count != "in_line")


def test_a_coin_next_to_stocks_is_measured_on_market_days(world, market):
    plain = check(world)
    coin = bars(5, count=1200, every_day=True)
    market.close("BTC-USD", coin)
    holdings = {**STOCKS, "BTC-USD": {"shares": 3.5, "asset_type": "crypto"}}
    out = check(world, holdings)
    assert out["status"] == "checked" and out["not_covered"] == []
    for key in ("test_days", "first_test_day", "last_test_day", "days_left_out"):
        assert out[key] == plain[key]
    # A Saturday close is no day of its own, so it changes nothing.
    market.close("BTC-USD", {**coin, "2026-12-05": coin["2026-12-05"] * 0.5})
    assert check(world, holdings) == out


def test_a_dividend_paid_later_changes_no_figure(world, market):
    """Yahoo's adjusted closes before the day are lowered by it: not known then."""
    plain = check(world)
    market.dividend("AAA", "2026-11-30", 8.0)
    assert check(world) == plain
    assert market.adjusted["AAA"] is False


def test_one_fetch_per_holding_and_none_from_massive(world, market, monkeypatch):
    monkeypatch.setenv("MASSIVE_API_KEY", "test-key")
    asked = []
    serve = market.massive_get
    from backend.app.services.providers import massive_provider

    monkeypatch.setattr(
        massive_provider, "_get", lambda path, *a, **k: asked.append(path) or serve(path, *a, **k)
    )
    market.downloads = 0
    assert check(world)["status"] == "checked"
    assert (market.downloads, asked) == (3, [])
    data(world.call("POST", "/risk/var_backtest"))  # again the same day: from the cache
    assert (market.downloads, asked) == (3, [])

    # Only Massive has this one, and it serves two calendar years at most.
    two_years = str(pd.Timestamp("2026-12-09") - pd.Timedelta(days=730))[:10]
    market.massive["ONLY"] = {d: p for d, p in bars(7).items() if d >= two_years}
    out = check(world, {**STOCKS, "ONLY": {"shares": 1}})
    assert len(asked) == 1 and "ONLY" in asked[0]
    (row,) = out["not_covered"]
    assert (row["ticker"], row["reason"]) == ("ONLY", "short_history")
    assert 480 <= row["trading_days"] < 502
    assert out["status"] == "checked"
