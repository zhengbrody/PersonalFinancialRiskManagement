"""The out-of-sample check, on a path whose breaches can be counted by hand."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from backend.app.risk_validation import one_day_var as check
from libs.mindmarket_core.market_calendar import is_session


def _prices(returns) -> pd.DataFrame:
    days = [d for d in pd.bdate_range("2022-01-03", "2026-12-15") if is_session(d.date())]
    closes = 100 * np.cumprod([1.0, *(1 + np.asarray(returns))])
    return pd.DataFrame({"AAA": closes}, index=pd.DatetimeIndex(days[: len(closes)], name="date"))


def _path(test_days: int = 250) -> np.ndarray:
    """A calm year of +1%/-1%, then +0.5%/-0.5% with a fall every tenth day.
    Each fall is a little smaller than the last: 4.99%, 4.98%, ..."""
    calm = np.tile([0.01, -0.01], 126)
    after = np.tile([0.005, -0.005], test_days // 2)
    falls = np.arange(9, test_days, 10)
    after[falls] = -(0.05 - 0.0001 * np.arange(1, len(falls) + 1))
    return np.concatenate([calm, after])


def test_breaches_are_counted_on_days_the_figure_had_not_seen():
    got = check.check(_prices(_path()), {"AAA": 1.0})
    assert (got["test_days"], got["expected_breaches"]) == (250, 12.5)
    counts = {name: row["breaches"] for name, row in got["figures"].items()}
    # 25 falls. The fixed figure stays at 1% and the bell curve never reaches
    # 4%, so both are passed by all of them. The past quantile sits between the
    # 13th and 14th worst of 252 days: from the 15th fall on it has caught up.
    assert counts == {"historical": 14, "normal": 25, "fixed": 25}
    misses = {name: row["average_miss"] for name, row in got["figures"].items()}
    assert misses["historical"] < misses["fixed"]


def test_a_later_price_changes_no_earlier_figure():
    """The last day's crash is measured, never used."""
    calm = np.tile([0.01, -0.01], 251)
    crash = np.append(calm[:-1], -0.40)
    rows = check.check(_prices(crash), {"AAA": 1.0})["figures"]
    assert {name: row["breaches"] for name, row in rows.items()} == {
        "historical": 1,
        "normal": 1,
        "fixed": 1,
    }


def test_it_refuses_rather_than_conclude_from_too_little():
    with pytest.raises(check.NotEnoughData, match="501 usable daily returns.*502 in all"):
        check.check(_prices(_path()[:-1]), {"AAA": 1.0})


def test_a_gap_is_left_out_and_counted():
    prices = _prices(np.concatenate([_path(), [0.001] * 10]))
    prices.iloc[300] = np.nan
    got = check.check(prices, {"AAA": 1.0})
    assert got["days_left_out_for_missing_prices"] == 2  # the day itself and the next
    assert got["test_days"] == 258


@pytest.mark.parametrize(
    "weights,message", [({"ZZZ": 1.0}, "no price column for ZZZ"), ({"AAA": 0.0}, "above zero")]
)
def test_a_wrong_question_is_refused(weights, message):
    with pytest.raises(ValueError, match=message):
        check.check(_prices(_path()), weights)


def test_the_command_is_repeatable_and_names_its_input(tmp_path, capsys):
    path = tmp_path / "closes.csv"
    _prices(_path()).to_csv(path)
    args = ["--prices", str(path), "--weights", "AAA=1"]
    assert check.main(args) == 0
    first = capsys.readouterr().out
    assert check.main(args) == 0
    assert capsys.readouterr().out == first
    assert json.loads(first)["figures"]["historical"]["breaches"] == 14
    assert len(json.loads(first)["prices_sha256"]) == 64

    _prices(_path()[:100]).to_csv(path)
    assert check.main(args) == 2
    assert "usable daily returns" in capsys.readouterr().err


# -- share counts held constant ------------------------------------------------


def _book(days: int = 620, seed: int = 3) -> pd.DataFrame:
    """Three made-up tickers that drift apart, so the mix changes along the way."""
    rng = np.random.default_rng(seed)
    daily = rng.normal([0.002, 0.0, -0.001], [0.02, 0.01, 0.015], (days, 3))
    index = pd.DatetimeIndex(
        [d for d in pd.bdate_range("2023-01-02", periods=days + 40) if is_session(d.date())][:days]
    )
    return pd.DataFrame(100 * np.cumprod(1 + daily, axis=0), index=index, columns=list("ABC"))


SHARES = {"A": 10.0, "B": 40.0, "C": 25.0}


def test_a_small_case_worked_out_by_hand(monkeypatch):
    monkeypatch.setattr(check, "WINDOW", 2)
    monkeypatch.setattr(check, "MIN_TEST_DAYS", 1)
    prices = pd.DataFrame(
        {"A": [100.0, 110.0, 99.0, 108.9], "B": [50.0, 50.0, 55.0, 44.0]},
        index=pd.DatetimeIndex(["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10"]),
    )
    got = check.replay_shares(prices, {"A": 1, "B": 2})
    # Going into the 10th: A is worth 99 and B 110, so the mix is 99/209 and 110/209.
    # Over the two days before, A moved +10% and -10%, B 0% and +10%.
    a, b = 99 / 209, 110 / 209
    year = sorted([0.10 * a, -0.10 * a + 0.10 * b])
    assert got.days.strftime("%Y-%m-%d").tolist() == ["2026-12-10"]
    assert got.outcome == pytest.approx([0.10 * a - 0.20 * b])
    assert got.stated["historical"] == pytest.approx([year[0] + 0.05 * (year[1] - year[0])])
    assert got.stated["normal"] == pytest.approx([-1.645 * (year[1] - year[0]) / 2**0.5])


def test_it_agrees_with_a_plain_loop_over_the_days():
    """The same figures, written again without the library code."""
    prices = _book()
    got = check.replay_shares(prices, SHARES)
    p, held = prices.to_numpy(), np.array([SHARES[t] for t in prices])
    for k in (0, 1, 100, len(got.days) - 1):
        day = 1 + 252 + k  # the row of prices for this test day
        value = p[day - 1] * held
        mix = value / value.sum()
        year = np.array([(p[d] / p[d - 1] - 1) @ mix for d in range(day - 252, day)])
        ranked = np.sort(year)
        spot = 0.05 * 251
        low = ranked[int(spot)] + (spot % 1) * (ranked[int(spot) + 1] - ranked[int(spot)])
        assert got.days[k] == prices.index[day]
        assert got.stated["historical"][k] == pytest.approx(low, rel=1e-12)
        spread = (((year - year.mean()) ** 2).sum() / 251) ** 0.5
        assert got.stated["normal"][k] == pytest.approx(-1.645 * spread, rel=1e-12)
        # A share account's own move: its value today over its value yesterday.
        assert got.outcome[k] == pytest.approx(p[day] @ held / value.sum() - 1, abs=1e-12)

    row = check.check_shares(prices, SHARES)["figures"]["historical"]
    level = got.stated["historical"]
    passed = got.outcome < level
    loss = [0.95 * (q - r) if r < q else 0.05 * (r - q) for r, q in zip(got.outcome, level)]
    assert row["breaches"] == passed.sum() and passed.sum() > 0
    assert row["average_miss"] == pytest.approx(np.mean(loss), rel=1e-12)


@pytest.mark.parametrize("ticker", ["A", "B", "C"])
@pytest.mark.parametrize("k", [0, 37, 366])
def test_no_figure_up_to_a_day_depends_on_a_price_from_that_day_on(ticker, k):
    prices = _book()
    before = check.replay_shares(prices, SHARES)
    day = before.days[k]
    rng = np.random.default_rng(k)
    changed = prices.copy()
    later = changed.index >= day
    changed.loc[later, ticker] *= rng.uniform(0.3, 3.0, later.sum())

    after = check.replay_shares(changed, SHARES)
    for name, level in before.stated.items():
        assert np.array_equal(level[: k + 1], after.stated[name][: k + 1]), name
    # The change was not a no-op: the day itself was measured differently.
    assert before.outcome[k] != after.outcome[k]
    if k + 1 < len(before.days):
        assert before.stated["normal"][k + 1] != after.stated["normal"][k + 1]


def test_a_split_changes_nothing_once_prices_and_shares_are_on_one_basis():
    """Closes are split-adjusted, so a 4-for-1 split shows as a quarter of the
    price all the way back, against four times the shares held now."""
    prices = _book()
    split = prices.assign(A=prices["A"] / 4)
    got = check.replay_shares(split, {**SHARES, "A": SHARES["A"] * 4})
    for name, level in check.replay_shares(prices, SHARES).stated.items():
        assert got.stated[name] == pytest.approx(level, rel=1e-12)


def test_a_halt_is_left_out_and_never_bridged():
    prices = _book()
    prices.iloc[400:404, 1] = np.nan
    prices.iloc[404:, 1] *= 0.5  # it reopens at half: not one day's loss
    got = check.replay_shares(prices, SHARES)
    assert got.days_left_out == 5  # four days without a price and the reopening
    assert not set(prices.index[400:405]) & set(got.days)
    assert got.outcome.min() > -0.10
