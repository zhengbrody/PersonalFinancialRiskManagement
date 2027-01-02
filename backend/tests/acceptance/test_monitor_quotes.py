"""How often the price source is asked, when many people look at once.

The requests go through the account overview over HTTP; only the download is
replaced. Closes are already on disk, so what is counted is the minute prices.
"""

from __future__ import annotations

import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.tests.acceptance.conftest import data
from backend.tests.acceptance.edges import Clock, closes
from backend.tests.acceptance.monitor_edges import Feed, Gate

CLOSE, NOW = "2026-12-08", "2026-12-09T17:00:00Z"
LAST = {"AAA": 100.0, "BBB": 60.0, "CCC": 40.0}
LIVE = {"AAA": 103.0, "BBB": 61.0, "CCC": 39.0}


@pytest.fixture
def feed(world, monkeypatch):
    """Closes from Tuesday, one trade each from a minute ago, nothing cached but
    the closes."""
    import yfinance

    from backend.app.services import market_data

    Clock.set(NOW)
    for i, (ticker, price) in enumerate(LAST.items(), 1):
        world.market.close(ticker, closes(CLOSE, price, wave=i))
        world.market.quote(ticker, "2026-12-09T16:59:00Z", LIVE[ticker])
    stand_in = Feed(world.market)
    monkeypatch.setattr(yfinance, "download", stand_in.download)
    stand_in.cold = lambda: (market_data.reset_quote_cache(), stand_in.forget())
    return stand_in


class Person:
    def __init__(self, world, shares: dict[str, float]) -> None:
        self.world, self.user = world, str(uuid.uuid4())
        self.pid = world.book({t: {"shares": n} for t, n in shares.items()}, user=self.user)

    def look(self):
        return data(self.world.overview(user=self.user, pid=self.pid))

    def value(self) -> float:
        return self.look()["valuation"]["net_equity"]


def at_once(*people, look=Person.value):
    """Everybody asks at the same moment."""
    line = threading.Barrier(len(people))

    def go(person):
        line.wait(10)
        return look(person)

    with ThreadPoolExecutor(len(people)) as pool:
        return list(pool.map(go, people))


def warm(feed, *people):
    """Put the closes on disk, then forget the minute prices."""
    for person in people:
        person.look()
    feed.cold()


def slowly(seconds):
    return lambda minute, _: time.sleep(seconds) if minute else None


def test_six_identical_cold_requests_make_one_download(world, feed):
    someone = Person(world, {"AAA": 10, "BBB": 10})
    warm(feed, someone)
    feed.before = slowly(0.4)
    answers = at_once(*[someone] * 6, look=Person.look)
    assert feed.minute == [["AAA", "BBB"]]
    # 10 x 103 + 10 x 61, six times the same.
    assert [a["valuation"]["net_equity"] for a in answers] == [1640] * 6
    assert all(a["valuation"]["price_basis"] == "intraday" for a in answers)
    someone.look()
    assert len(feed.minute) == 1, "a request just after it asked again"


def test_six_people_with_the_same_stocks_share_prices_not_accounts(world, feed):
    people = [Person(world, {"AAA": n, "BBB": 1}) for n in range(1, 7)]
    warm(feed, *people)
    feed.before = slowly(0.4)
    answers = at_once(*people, look=Person.look)
    assert feed.minute == [["AAA", "BBB"]]
    for n, (person, answer) in enumerate(zip(people, answers), 1):
        assert answer["portfolio_id"] == person.pid
        assert answer["valuation"]["net_equity"] == pytest.approx(103 * n + 61)


def test_the_order_of_the_holdings_makes_no_difference(world, feed):
    one = Person(world, {"AAA": 10, "BBB": 10})
    other = Person(world, {"BBB": 10, "AAA": 10})
    warm(feed, one, other)
    feed.before = slowly(0.4)
    assert at_once(one, other) == [1640, 1640]
    assert len(feed.minute) == 1


def test_overlapping_sets_each_get_their_own_prices(world, feed):
    people = [
        Person(world, {"AAA": 10, "BBB": 10}),
        Person(world, {"BBB": 10, "CCC": 10}),
        Person(world, {"AAA": 10, "CCC": 10}),
    ]
    warm(feed, *people)
    feed.before = slowly(0.3)
    # 1,030 + 610, 610 + 390 and 1,030 + 390
    assert at_once(*people, *people) == [1640, 1000, 1420] * 2
    assert len(feed.minute) <= 3, "the same set was asked for twice"


def test_a_slow_answer_for_one_stock_holds_up_nobody_else(world, feed):
    slow, quick = Person(world, {"AAA": 10}), Person(world, {"CCC": 10})
    warm(feed, slow, quick)
    gate = Gate()
    feed.before = lambda minute, names: gate.hold() if minute and names == ["AAA"] else None
    with ThreadPoolExecutor(2) as pool:
        waiting = pool.submit(slow.value)
        try:
            assert gate.reached.wait(10)
            assert pool.submit(quick.value).result(10) == 390
            assert not waiting.done()
        finally:
            gate.open()
        assert waiting.result(10) == 1030


def test_a_failed_download_is_shared_and_the_closes_are_shown(world, feed):
    someone = Person(world, {"AAA": 10, "BBB": 10})
    warm(feed, someone)

    def broken(minute, _):
        if minute:
            time.sleep(0.4)
            raise ConnectionError("no route to host")

    feed.before = broken
    answers = at_once(*[someone] * 6, look=Person.look)
    # 10 x 100 + 10 x 60: Tuesday's closes, and the answer says so.
    assert [a["valuation"]["net_equity"] for a in answers] == [1600] * 6
    assert all(a["valuation"]["price_basis"] == "close" for a in answers)
    assert all(a["valuation"]["as_of"] == CLOSE for a in answers)
    assert len(feed.minute) == 1


def test_a_failure_is_not_kept(world, feed, monkeypatch):
    """Two minutes later (past the life of any cached answer) it is asked again."""
    someone = Person(world, {"AAA": 10})
    warm(feed, someone)

    def broken(minute, _):
        if minute:
            raise ConnectionError("no route to host")

    feed.before = broken
    assert someone.value() == 1000
    feed.before = None
    real = time.monotonic
    monkeypatch.setattr(time, "monotonic", lambda: real() + 120)
    assert someone.value() == 1030
    assert len(feed.minute) == 2


def test_a_download_that_never_ends_does_not_hold_everyone(world, feed):
    """Whoever started it may be stuck with it. The five who only wait for the
    same prices are answered with the closes. Assumed bound: half a minute."""
    someone = Person(world, {"AAA": 10})
    warm(feed, someone)
    gate = Gate(longest=60)
    feed.before = lambda minute, _: gate.hold() if minute else None
    with ThreadPoolExecutor(6) as pool:
        requests = [pool.submit(someone.value) for _ in range(6)]
        try:
            give_up = time.monotonic() + 30
            while sum(r.done() for r in requests) < 5 and time.monotonic() < give_up:
                time.sleep(0.05)
            done = [r.result() for r in requests if r.done()]
        finally:
            gate.open()
    assert len(done) >= 5 and set(done) == {1000}
    assert len(feed.minute) == 1


def test_the_closing_view_asks_for_no_minute_prices(world, feed):
    someone = Person(world, {"AAA": 10})
    warm(feed, someone)
    close = data(world.overview(user=someone.user, pid=someone.pid, prices="close"))
    assert close["valuation"]["net_equity"] == 1000
    assert feed.minute == []
