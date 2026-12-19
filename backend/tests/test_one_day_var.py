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
