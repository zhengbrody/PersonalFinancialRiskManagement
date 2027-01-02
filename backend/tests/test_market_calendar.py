"""NYSE sessions, exchange time, and returns that never span a missed session."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from libs.mindmarket_core import market_calendar
from libs.mindmarket_core.market_calendar import (
    close_is_final,
    daily_returns,
    is_session,
    last_completed_session,
    previous_session,
    spans,
)


@pytest.mark.parametrize(
    "day,open_",
    [
        (date(2026, 7, 3), False),  # the 4th is a Saturday, observed on Friday
        (date(2026, 11, 26), False),  # Thanksgiving
        (date(2026, 4, 3), False),  # Good Friday
        (date(2026, 10, 12), True),  # Columbus Day: the exchange trades
        (date(2021, 12, 31), True),  # 1 Jan 2022 was a Saturday, not observed
        (date(2021, 6, 18), True),  # before Juneteenth was a market holiday
        (date(2012, 10, 29), False),  # hurricane Sandy
        (date(2026, 12, 19), False),  # Saturday
    ],
)
def test_sessions(day, open_):
    assert is_session(day) is open_


def test_the_session_before_a_long_weekend():
    # Monday 7 Sep 2026 is Labor Day, so Tuesday follows Friday.
    assert previous_session(date(2026, 9, 8)) == date(2026, 9, 4)
    assert previous_session(date(2026, 9, 6)) == date(2026, 9, 4)


@pytest.mark.parametrize(
    "utc,expected",
    [
        # A delayed feed has the 16:00 close by 16:20 in New York: 21:20 UTC in
        # winter, 20:20 UTC in summer.
        ((2026, 1, 14, 21, 19), date(2026, 1, 13)),
        ((2026, 1, 14, 21, 20), date(2026, 1, 14)),
        ((2026, 7, 15, 20, 19), date(2026, 7, 14)),
        ((2026, 7, 15, 20, 20), date(2026, 7, 15)),
        ((2026, 12, 20, 12, 0), date(2026, 12, 18)),  # Sunday
    ],
)
def test_last_completed_session_follows_daylight_saving(utc, expected):
    assert last_completed_session(datetime(*utc, tzinfo=timezone.utc)) == expected


def test_a_period_is_spanned_only_with_its_first_and_last_session():
    """Friday 10 to Wednesday 15 April 2020, when the 10th was Good Friday."""
    days = pd.DatetimeIndex(["2020-04-13", "2020-04-14", "2020-04-15"])
    assert spans(days, "2020-04-10", "2020-04-15")
    assert not spans(days[:-1], "2020-04-10", "2020-04-15")
    assert not spans(days[1:], "2020-04-10", "2020-04-15")


def test_a_time_without_a_zone_is_refused():
    with pytest.raises(ValueError):
        close_is_final(date(2026, 1, 14), datetime(2026, 1, 14, 23, 0))


def _prices(rows):
    return pd.DataFrame(list(rows.values()), index=pd.to_datetime(list(rows)), columns=["A", "B"])


def test_a_halt_is_not_one_large_day():
    nan = np.nan
    returns = daily_returns(
        _prices(
            {
                "2026-12-14": [100.0, 10.0],
                "2026-12-15": [101.0, nan],
                "2026-12-16": [102.01, nan],
                "2026-12-17": [102.01, 5.0],
                "2026-12-18": [102.01, 5.5],
            }
        )
    )
    assert returns["A"].iloc[1] == pytest.approx(0.01)
    assert returns["B"].iloc[1:4].isna().all()  # not -50% on the day it resumed
    assert returns["B"].iloc[4] == pytest.approx(0.10)


def test_a_missing_day_for_every_holding_is_unknown_but_a_weekend_is_not():
    returns = daily_returns(
        _prices(
            {
                "2026-12-11": [100.0, 10.0],  # Friday
                "2026-12-14": [110.0, 11.0],  # Monday: consecutive sessions
                "2026-12-16": [120.0, 12.0],  # Tuesday is missing
            }
        )
    )
    assert returns["A"].iloc[1] == pytest.approx(0.10)
    assert returns.iloc[2].isna().all()


def test_a_real_crash_is_kept():
    returns = daily_returns(_prices({"2026-12-17": [100.0, 10.0], "2026-12-18": [40.0, 10.0]}))
    assert returns["A"].iloc[1] == pytest.approx(-0.60)


def test_a_pair_that_trades_at_weekends_is_measured_on_sessions():
    returns = daily_returns(
        _prices(
            {
                "2026-12-11": [100.0, 10.0],
                "2026-12-12": [np.nan, 11.0],
                "2026-12-13": [np.nan, 12.0],
                "2026-12-14": [101.0, 13.0],
            }
        )
    )
    assert list(returns.index) == list(pd.to_datetime(["2026-12-11", "2026-12-14"]))
    assert returns["B"].iloc[1] == pytest.approx(0.30)


def test_the_page_has_the_same_holidays():
    """The page decides "US market open" with this list. It ends with 2035."""
    page = Path(__file__).parents[2] / "frontend/src/lib/nyse-holidays.json"
    ours = [str(d) for d in market_calendar._holidays() if "2026" <= str(d)[:4] <= "2035"]
    assert json.loads(page.read_text()) == ours
