"""The day-by-day check of the "bad day" figure: nothing later may leak in.

Written from ``docs/risk-monitor-2027-01.md``, which names ``out_of_sample`` and
not its fields. ASSUMED: a count of days worse than stated has "breach" in its
name, a list with one entry per day has a date in each, and when there is not
enough history the part is still there, with a reason and no counts.
"""

from __future__ import annotations

import re

import numpy as np
import pytest

from backend.tests.acceptance.conftest import LAST_CLOSE, data
from backend.tests.acceptance.edges import sessions

CHANGED = 30  # sessions at the end that differ between the histories
QUIET = [0.001] * CHANGED


def history(seed: int, count: int, end: list[float] | None, volatility: float) -> dict[str, float]:
    """Random daily moves from $100, the last ones replaced by ``end``."""
    moves = np.random.default_rng(seed).normal(0.0, volatility, count)
    if end:
        moves[-len(end) :] = end
    return dict(zip(sessions(LAST_CLOSE, count), (100 * np.cumprod(1 + moves)).tolist()))


def check(world, *, aaa=None, bbb=None, count=760, listed=None) -> dict:
    """The answer for 100 AAA and 100 BBB. ``listed``: how many days BBB has."""
    world.market.close("AAA", history(1, count, aaa, 0.010))
    world.market.close("BBB", history(2, listed or count, bbb, 0.011))
    world.market.close("SPY", history(3, count, None, 0.010))
    world.fresh_market()
    return data(world.call("POST", "/risk/var_backtest"))


@pytest.fixture
def pair(world):
    world.book({"AAA": {"shares": 100}, "BBB": {"shares": 100}}, cash=5000)
    return world


def outside(answer) -> dict:
    assert answer.get("out_of_sample"), "the day-by-day check is not in the answer"
    return answer["out_of_sample"]


def leaves(part, path=""):
    if isinstance(part, dict):
        for key, value in part.items():
            yield from leaves(value, f"{path}.{key}")
    elif isinstance(part, list):
        for i, value in enumerate(part):
            yield from leaves(value, f"{path}[{i}]")
    else:
        yield path, part


def breaches(part) -> dict[str, int]:
    return {
        path: value
        for path, value in leaves(part)
        if "breach" in path and "expect" not in path and "rate" not in path
        if isinstance(value, int) and not isinstance(value, bool)
    }


def by_day(part) -> dict[str, dict]:
    """Every entry that carries a date, if the days are listed at all."""
    found = {}
    lists = [part] if isinstance(part, list) else []
    lists += [v for v in (part.values() if isinstance(part, dict) else []) if v]
    for group in lists:
        if isinstance(group, dict):
            found.update(by_day(group))
        for row in group if isinstance(group, list) else []:
            day = next(
                (
                    v
                    for v in (row.values() if isinstance(row, dict) else [])
                    if isinstance(v, str) and re.fullmatch(r"\d{4}-\d\d-\d\d", v[:10])
                ),
                None,
            )
            if day:
                found[day[:10]] = row
    return found


def same_before_the_change(one: dict, other: dict) -> bool:
    """True as well when the days are not listed: then the counts must do."""
    first = sessions(LAST_CLOSE, CHANGED)[0]
    early = [{d: r for d, r in by_day(part).items() if d < first} for part in (one, other)]
    return early[0] == early[1]


def test_later_prices_do_not_reach_back_through_the_weights(pair):
    """AAA rises every day for the last thirty: by 0.1%, or by 5% so that it ends
    worth four times as much. No day in that month is a loss, so every day worse
    than stated lies before it, where nothing differs but today's weights."""
    slow = check(pair, aaa=QUIET, bbb=QUIET)
    fast = check(pair, aaa=[0.05] * CHANGED, bbb=QUIET)
    # The figures over the whole sample do move. That is what makes this a test.
    assert abs(slow["var_95"] - fast["var_95"]) > 0.001
    before, after = breaches(outside(slow)), breaches(outside(fast))
    assert before and max(before.values()) > 0, outside(slow)
    assert after == before and same_before_the_change(outside(slow), outside(fast))


def test_a_later_crash_does_not_reach_back_through_the_level(pair):
    """Ten of the last thirty days fall, by 5%, 6%, and so on to 14%. Each is
    worse than anything before it, so each counts, whatever the method. The days
    before them stay as they were: exactly ten more."""
    crash = [m for fall in range(5, 15) for m in (-fall / 100, 0.001, 0.001)]
    calm = check(pair, aaa=QUIET, bbb=QUIET)
    fallen = check(pair, aaa=crash, bbb=crash)
    assert abs(calm["var_95"] - fallen["var_95"]) > 0.001
    before, after = breaches(outside(calm)), breaches(outside(fallen))
    assert before and max(before.values()) > 0, outside(calm)
    assert after == {name: count + 10 for name, count in before.items()}
    assert same_before_the_change(outside(calm), outside(fallen))


def test_what_describes_its_own_sample_is_called_that(pair):
    answer = check(pair)
    answer.pop("out_of_sample", None)
    text = str(answer).lower().replace("-", "_").replace(" ", "_")
    assert "in_sample" in text or "same_sample" in text


def test_too_little_history_gives_a_reason_and_no_result(pair):
    """400 days: a year to start from leaves too few days to judge anything."""
    found = outside(check(pair, count=400))
    assert breaches(found) == {}, found
    assert any(isinstance(v, str) and len(v) > 3 for _, v in leaves(found)), "no reason given"


def test_a_recent_listing_is_named_when_the_check_leaves_it_out(pair):
    """BBB has a hundred days. Either nothing is concluded, or it says that the
    conclusion is about the account without BBB."""
    found = outside(check(pair, listed=100))
    if breaches(found):
        assert "BBB" in str(found)
