"""NYSE sessions in exchange time, and returns that never span a missed one.

Regular sessions only. An early close is treated like any other, which at worst
waits a few hours before calling that day's close final.
"""

from __future__ import annotations

from datetime import date, datetime, time
from functools import lru_cache
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from pandas.tseries.holiday import (
    AbstractHolidayCalendar,
    GoodFriday,
    Holiday,
    USLaborDay,
    USMartinLutherKingJr,
    USMemorialDay,
    USPresidentsDay,
    USThanksgivingDay,
    nearest_workday,
    sunday_to_monday,
)

from .crypto_assets import trades_every_day

EXCHANGE_TZ = ZoneInfo("America/New_York")
# The 16:00 close, plus the 15 minutes a delayed feed needs to show it.
CLOSE_IS_KNOWN = time(16, 20)

# Full-day closures no rule predicts (mourning days, 9/11, hurricane Sandy).
_UNSCHEDULED = [
    "2001-09-11",
    "2001-09-12",
    "2001-09-13",
    "2001-09-14",
    "2004-06-11",
    "2007-01-02",
    "2012-10-29",
    "2012-10-30",
    "2018-12-05",
    "2025-01-09",
]


class _Nyse(AbstractHolidayCalendar):
    rules = [
        # A Saturday New Year's Day is not observed on the Friday before.
        Holiday("New Year", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr,
        USPresidentsDay,
        GoodFriday,
        USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay,
        USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


@lru_cache(maxsize=1)
def _holidays() -> np.ndarray:
    days = _Nyse().holidays("1998-01-01", "2060-12-31")
    return np.array(sorted({*days, *pd.to_datetime(_UNSCHEDULED)}), dtype="datetime64[D]")


def is_session(day: date) -> bool:
    return bool(np.is_busday(np.datetime64(day, "D"), holidays=_holidays()))


def previous_session(day: date) -> date:
    """The last session strictly before ``day``."""
    return np.busday_offset(
        np.datetime64(day, "D"), -1, roll="forward", holidays=_holidays()
    ).astype(date)


def exchange_time(moment: datetime) -> datetime:
    """``moment`` on the exchange's clock. It must carry a time zone."""
    if moment.tzinfo is None:
        raise ValueError("a time without a zone cannot be placed in a session")
    return moment.astimezone(EXCHANGE_TZ)


def close_is_final(day: date, now: datetime) -> bool:
    """Whether a daily bar dated ``day`` can no longer change."""
    local = exchange_time(now)
    return day < local.date() or (day == local.date() and local.time() >= CLOSE_IS_KNOWN)


def last_completed_session(now: datetime) -> date:
    today = exchange_time(now).date()
    if is_session(today) and close_is_final(today, now):
        return today
    return previous_session(today)


def missed_sessions(days: pd.Index) -> np.ndarray:
    """Sessions strictly between each day and the next one in ``days``."""
    d = pd.DatetimeIndex(days).tz_localize(None).normalize().values.astype("datetime64[D]")
    return np.busday_count(d[:-1] + np.timedelta64(1, "D"), d[1:], holidays=_holidays())


def sessions_after(start: date, day: date) -> int:
    """How many sessions ``day`` comes after ``start``; both are sessions."""
    return int(np.busday_count(start, day, holidays=_holidays()))


def spans(days: pd.Index, start: str, end: str) -> bool:
    """Whether ``days`` has the first and the last session of a period."""
    if len(days) == 0:
        return False
    first = np.busday_offset(start, 0, roll="forward", holidays=_holidays())
    last = np.busday_offset(end, 0, roll="backward", holidays=_holidays())
    return bool(days[0] <= pd.Timestamp(first) and days[-1] >= pd.Timestamp(last))


def _on_session(index: pd.Index) -> np.ndarray:
    days = pd.DatetimeIndex(index).tz_localize(None).normalize().values.astype("datetime64[D]")
    return np.is_busday(days, holidays=_holidays())


def session_rows(prices: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """The rows dated on a session. Something that trades at weekends keeps its
    session closes, so its next return spans the weekend."""
    return prices[_on_session(prices.index)]


def daily_returns(prices: pd.DataFrame | pd.Series) -> pd.DataFrame | pd.Series:
    """Simple one-session returns. Prices are never filled, so the move across
    a halt, a missing day or the time before a listing is unknown, not one
    large (or zero) day.

    A book mixing stocks with something that trades at weekends, and any coin,
    is measured on sessions only: every column covers the same span, and a
    coin's year has as many returns as a stock's."""
    frame = prices[~prices.index.duplicated(keep="last")].sort_index()
    if len(frame) == 0:
        return frame
    on_session = _on_session(frame.index)
    off = frame[~on_session]
    names = frame.columns if isinstance(frame, pd.DataFrame) else [frame.name]
    if len(off) and (bool(np.asarray(off.isna()).any()) or any(map(trades_every_day, names))):
        frame = frame[on_session]
    returns = frame.pct_change(fill_method=None)
    if len(frame) > 1:
        missed = missed_sessions(frame.index)
        returns.iloc[1:] = returns.iloc[1:].where(
            pd.Series(missed <= 0, index=returns.index[1:]), axis=0
        )
    return returns
