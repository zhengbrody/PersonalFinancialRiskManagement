"""What the holdings have in common: each figure recomputed here another way."""

from __future__ import annotations

from itertools import combinations

import numpy as np
import pandas as pd
import pytest

from backend.app.services import common_exposure as ce
from libs.mindmarket_core.market_calendar import is_session

WEIGHTS = {"AAA": 0.5, "BBB": 0.3, "CCC": 0.2}


def days(count: int) -> pd.DatetimeIndex:
    span = pd.bdate_range(end="2026-12-08", periods=count + 60)
    return pd.DatetimeIndex([d for d in span if is_session(d.date())][-count:])


def book(count: int = 400, *, betas=(1.2, 0.8, 0.1), late_beta=None, seed: int = 4):
    """Three holdings that follow a made-up market by ``betas``; AAA by ``late_beta``
    over the last 60 days."""
    rng = np.random.default_rng(seed)
    market = pd.Series(rng.normal(0.0004, 0.01, count), index=days(count), name="SPY")
    noise = rng.normal(0, [0.006, 0.008, 0.012], (count, 3))
    frame = pd.DataFrame(np.outer(market, betas) + noise, index=market.index, columns=list(WEIGHTS))
    if late_beta is not None:
        frame.iloc[-60:, 0] = late_beta * market.iloc[-60:] + noise[-60:, 0]
    return frame, market


def measure(frame, market, weights=WEIGHTS, risk=None, **kw):
    return ce.common_exposure(frame, weights, market, risk or {}, benchmark="SPY", **kw)


def test_the_market_link_is_two_separate_regressions():
    frame, market = book(late_beta=2.5)
    got = measure(frame, market).market
    account = frame.to_numpy() @ np.array(list(WEIGHTS.values()))
    now = np.polyfit(market[-60:], account[-60:], 1)[0]
    before = np.polyfit(market[-312:-60], account[-312:-60], 1)[0]
    assert got.beta_now == pytest.approx(now, rel=1e-9)
    assert got.beta_before == pytest.approx(before, rel=1e-9)
    assert (got.days_now, got.days_before, got.change) == (60, 252, "more")
    r = np.corrcoef(market[-312:], account[-312:])[0, 1]
    assert got.explained == pytest.approx(r**2, rel=1e-9)


def test_ordinary_noise_is_not_called_a_change():
    changes = {measure(*book(seed=s)).market.change for s in range(8)}
    assert changes == {"about_the_same"}
    assert measure(*book(late_beta=0.0)).market.change == "less"


def test_the_standard_error_is_the_textbook_one():
    from scipy.stats import linregress

    frame, market = book()
    both = pd.concat([frame["AAA"], market], axis=1)
    slope, error = ce._beta(both)
    fit = linregress(market, frame["AAA"])
    assert (slope, error) == pytest.approx((fit.slope, fit.stderr), rel=1e-9)


def test_pairs_are_ranked_by_correlation_over_the_year_they_share():
    frame, market = book()
    frame.loc[frame.index[-20:-10], "BBB"] = np.nan
    got = measure(frame, market)
    year = frame.iloc[-252:]
    expected = {}
    for a, b in combinations(frame, 2):
        kept = year[[a, b]].dropna()
        expected[a, b] = (np.corrcoef(kept[a], kept[b])[0, 1], len(kept))
    assert [(p.a, p.b) for p in got.pairs] == sorted(expected, key=expected.get, reverse=True)
    for p in got.pairs:
        rho, shared = expected[p.a, p.b]
        assert (p.correlation, p.days) == (pytest.approx(rho, rel=1e-9), shared)
        assert p.share_of_holdings == pytest.approx(WEIGHTS[p.a] + WEIGHTS[p.b])
    assert {p.days for p in got.pairs} == {252, 242}


def test_falling_rising_and_all_days_use_the_same_pairs():
    frame, market = book()
    got = measure(frame, market).correlation
    year, moved = frame.iloc[-252:], market.iloc[-252:]

    def average(rows):
        matrix = np.corrcoef(year[rows].to_numpy().T)
        return matrix[np.triu_indices(3, 1)].mean()

    assert got.all_days == pytest.approx(average(moved == moved), rel=1e-9)
    assert got.down_days == pytest.approx(average(moved < 0), rel=1e-9)
    assert got.up_days == pytest.approx(average(moved > 0), rel=1e-9)
    assert (got.days, got.days_down, got.pairs) == (252, int((moved < 0).sum()), 3)
    # Why falling days are not compared with all days: nothing here changes when the
    # market falls, yet the figure is lower.
    assert got.down_days < got.all_days


def test_contributors_are_those_that_add_risk():
    frame, market = book()
    risk = {"AAA": 0.7, "BBB": 0.35, "CCC": -0.05, "GONE": 0.9}
    got = measure(frame, market, risk=risk).contributors
    assert [(c.ticker, c.share_of_risk, c.share_of_holdings) for c in got] == [
        ("AAA", 0.7, 0.5),
        ("BBB", 0.35, pytest.approx(0.3)),
    ]


def test_what_is_not_measured_is_counted_and_named():
    frame, market = book()
    got = measure(frame, market, {**WEIGHTS, "HALT": 0.25})
    assert (got.holdings, got.measured, got.not_measured) == (4, 3, ["HALT"])
    assert got.measured_share == pytest.approx(1 / 1.25)
    got = measure(frame, market, unvalued=["GONE"])
    assert (got.holdings, got.not_measured, got.measured_share) == (4, ["GONE"], None)


@pytest.mark.parametrize(
    "weights,count,reason",
    [
        ({**WEIGHTS, "HALT": 1.5}, 400, "Less than half"),
        (WEIGHTS, 59, "Only 59 trading days"),
    ],
)
def test_too_little_data_ranks_nothing(weights, count, reason):
    frame, market = book(count)
    got = measure(frame, market, weights, risk={"AAA": 1.0})
    assert got.status == "unavailable" and reason in got.reason
    assert got.market is got.correlation is None and got.pairs == got.contributors == []


def test_each_question_needs_its_own_days():
    frame, market = book(150)  # enough for pairs, too few for two betas
    got = measure(frame, market)
    assert got.status == "measured" and got.market is None and len(got.pairs) == 3
    frame, market = book(70)
    got = measure(frame, market)
    down = int((market < 0).sum())
    assert (got.correlation is None) == (min(down, 70 - down) < 30)
    got = measure(book()[0], None)  # no market prices
    assert got.market is got.correlation is None and len(got.pairs) == 3


def test_a_recent_listing_does_not_shorten_the_others():
    frame, market = book()
    full = measure(frame, market)
    frame.iloc[:-45, 2] = np.nan  # CCC has 45 days
    got = measure(frame, market)
    assert [(p.a, p.b) for p in got.pairs] == [("AAA", "BBB")]
    assert got.pairs[0] == next(p for p in full.pairs if (p.a, p.b) == ("AAA", "BBB"))
    assert got.market.days_before == 252  # the others stand in, as in the report


def test_one_holding_has_a_market_link_and_no_pairs():
    frame, market = book()
    got = measure(frame[["AAA"]], market, {"AAA": 1.0})
    assert got.market and got.pairs == [] and got.correlation is None


def test_pairs_are_looked_for_among_the_largest(monkeypatch):
    monkeypatch.setattr(ce, "LARGEST", 2)
    got = measure(*book())
    assert [(p.a, p.b) for p in got.pairs] == [("AAA", "BBB")] and got.pairs_among == 2


def test_a_price_that_never_moves_is_no_correlation():
    frame, market = book()
    frame["BBB"] = 0.0
    assert [(p.a, p.b) for p in measure(frame, market).pairs] == [("AAA", "CCC")]
