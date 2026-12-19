"""Recovery after an episode, counted in trading days from its first close."""

from __future__ import annotations

import pandas as pd
import pytest

from backend.tests.acceptance.conftest import data
from backend.tests.acceptance.edges import Clock

# No New York holiday from 2 March to 9 April 2020.
EPISODE = [("Fixed", "2020-03-02", "2020-03-04")]
DAYS = pd.bdate_range("2020-03-02", "2020-04-09").strftime("%Y-%m-%d").tolist()


@pytest.fixture
def replay(world, monkeypatch):
    """One three-day episode. The list of episodes is the app's own table."""
    from backend.app.services import historical_scenarios

    monkeypatch.setattr(historical_scenarios, "_EPISODES", EPISODE)
    Clock.set("2020-04-10T13:00:00Z")
    world.market.close("SPY", dict.fromkeys(DAYS, 300.0))
    world.book({"AAA": {"shares": 10}})

    def run(path, days=DAYS, **holdings):
        bars = {d: p for d, p in zip(days, path) if p is not None}
        world.market.close("AAA", bars)
        world.fresh_market()
        out = data(world.call("POST", "/risk/historical_scenarios"))
        rows = [s for s in out["scenarios"] if s["label"] == "Fixed"]
        return (rows[0] if rows else None), out

    run.world = world
    return run


def flat(path, value):
    return path + [value] * (len(DAYS) - len(path))


def recovery(row):
    """Everything the answer says about recovery, however it is named."""
    words = ("recover", "status", "reason", "note")
    return {k: v for k, v in row.items() if any(w in k for w in words)}


@pytest.mark.parametrize(
    "path",
    [
        flat([100, 80, 85, 100], 100),
        flat([100, 80, 85, 100, 70], 75),
        flat([100, 80, 85, 100, 70, 75], 100),
    ],
    ids=["recovers", "falls-again", "falls-and-recovers-again"],
)
def test_the_first_recovery_counts(replay, path):
    # Back at 100 three sessions after the first close; later falls are later.
    row, _ = replay(path)
    assert row["recovery_days"] == 3
    assert row["max_drawdown"] == pytest.approx(-0.20)
    assert row["portfolio_return"] == pytest.approx(-0.15)


def test_recovering_inside_the_episode(replay):
    row, _ = replay(flat([100, 80, 105], 105))
    assert row["recovery_days"] == 2


def test_never_fell_not_recovered_and_unknown_are_three_answers(replay):
    never, _ = replay(flat([100, 101, 102], 103))
    not_yet, _ = replay(flat([100, 80, 85], 90))
    assert never["recovery_days"] in (0, None)
    assert not_yet["recovery_days"] is None
    assert recovery(never) != recovery(not_yet)
    # Prices stop after the episode and start again today, below the first one:
    # nobody knows whether it came back in between.
    gap, _ = replay([100, 80, 85, *[None] * (len(DAYS) - 5), 90, 90])
    if gap is not None:
        assert gap["recovery_days"] is None
        assert recovery(gap) != recovery(not_yet)


def test_missing_day_does_not_shorten_the_recovery(replay):
    # No price three sessions after the first close; seen at 100 one later.
    row, _ = replay(flat([100, 80, 85, None, 100], 100))
    assert row["recovery_days"] in (4, None)


def test_episode_that_ends_after_the_data_is_not_replayed_as_complete(replay):
    Clock.set("2020-03-04T13:00:00Z")  # before the last day of the episode
    row, _ = replay([100, 80], days=DAYS[:2])
    assert row is None or row["portfolio_return"] is None


def test_coverage_counts_the_holding_without_a_price(replay):
    replay.world.db.edit(replay.world.pid, holdings={"AAA": {"shares": 10}, "ZZZ": {"shares": 10}})
    row, out = replay(flat([100, 80, 85], 100))
    # ZZZ has no price, so its share of the account is unknown, not nothing.
    assert row["coverage"] is None or row["coverage"] < 1
    assert "ZZZ" in str(out), "the missing holding is not named"


def test_coverage_of_a_holding_listed_later(replay):
    # Both worth $1,000 today; LATE has no price during the episode.
    replay.world.market.close("LATE", dict.fromkeys(DAYS[-10:], 100.0))
    replay.world.db.edit(replay.world.pid, holdings={"AAA": {"shares": 10}, "LATE": {"shares": 10}})
    row, _ = replay(flat([100, 80, 85], 100))
    assert row["coverage"] == pytest.approx(0.5)


@pytest.mark.parametrize("later", [[], [70, 75], [70, 75, 100]])
def test_shipped_episode_ignores_later_falls(world, later):
    """The same rule on a built-in episode, 19 February to 23 March 2020."""
    Clock.set("2020-06-01T13:00:00Z")
    days = pd.bdate_range("2020-02-03", "2020-05-29").strftime("%Y-%m-%d").tolist()
    start, end = days.index("2020-02-19"), days.index("2020-03-23")
    path = [100.0] * len(days)
    for i in range(start + 1, end + 1):
        path[i] = 85.0
    path[start + 5] = 80.0
    for i, price in enumerate(later, end + 2):
        path[i] = price
    if later and later[-1] != 100:
        path[end + 2 + len(later) :] = [75.0] * (len(days) - end - 2 - len(later))
    world.market.close("AAA", dict(zip(days, path)))
    world.market.close("SPY", dict.fromkeys(days, 300.0))
    world.book({"AAA": {"shares": 10}})
    out = data(world.call("POST", "/risk/historical_scenarios"))
    row = next(s for s in out["scenarios"] if s["start"] == "2020-02-19")
    # First back at 100 on 24 March, the session after the episode ends.
    assert row["recovery_days"] == end + 1 - start == 24
