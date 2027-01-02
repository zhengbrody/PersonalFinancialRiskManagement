"""Simultaneous requests for a key share one fetch. Real threads; the clock that
decides what is out of date is moved by hand."""

from __future__ import annotations

import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.app.services import metrics
from backend.app.services.coalescing_cache import CoalescingCache

WAIT = 10  # seconds before a test gives up on a thread


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Source:
    """What is fetched: ``{key: key.lower()}`` unless told otherwise. Each fetch
    waits for ``go``."""

    def __init__(self):
        self.calls: list[list[str]] = []
        self.started = threading.Semaphore(0)
        self.go = threading.Event()
        self.go.set()
        self.answer = lambda keys: {k: k.lower() for k in keys}

    def hold(self):
        self.go.clear()

    def __call__(self, keys):
        self.calls.append(list(keys))
        self.started.release()
        assert self.go.wait(WAIT)
        return self.answer(keys)

    def wait_until_started(self):
        assert self.started.acquire(timeout=WAIT)


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def source():
    return Source()


@pytest.fixture
def pool(source):
    with ThreadPoolExecutor(max_workers=8) as threads:
        yield threads
        source.go.set()  # or a failed test would wait for its own threads


@pytest.fixture(autouse=True)
def _fresh_counters():
    metrics.reset()


def make(clock, **kw):
    return CoalescingCache("test", clock=clock, **{"ttl": 90, "wait": WAIT, **kw})


def counted():
    (row,) = metrics.snapshot()["caches"]
    return {k: v for k, v in row.items() if v and k != "name"}


def waiting(n):
    """Until ``n`` keys are being waited for by others."""
    end = time.monotonic() + WAIT
    while counted().get("coalesced", 0) < n:
        assert time.monotonic() < end
        time.sleep(0.005)


def test_a_value_is_kept_until_it_is_out_of_date(clock, source):
    cache = make(clock)
    assert cache.get_many(["A", "B", "A"], source) == {"A": "a", "B": "b"}
    clock.now += 89
    assert cache.get_many(["B"], source) == {"B": "b"}
    clock.now += 1
    assert cache.get_many(["B"], source) == {"B": "b"}
    assert source.calls == [["A", "B"], ["B"]]
    assert counted() == {"hit": 1, "miss": 3, "load": 2, "size": 1}


def test_six_at_once_are_one_fetch_and_five_who_wait(clock, source, pool):
    cache = make(clock)
    source.hold()
    asked = [pool.submit(cache.get_many, ["A"], source) for _ in range(6)]
    waiting(5)
    source.go.set()
    assert [f.result(WAIT) for f in asked] == [{"A": "a"}] * 6
    assert source.calls == [["A"]]
    assert counted() == {"coalesced": 5, "miss": 1, "load": 1, "size": 1}


def test_an_overlap_is_waited_for_and_only_the_rest_is_fetched(clock, source, pool):
    cache = make(clock)
    source.hold()
    first = pool.submit(cache.get_many, ["A", "B"], source)
    source.wait_until_started()
    second = pool.submit(cache.get_many, ["B", "C", "D"], source)
    source.wait_until_started()
    source.go.set()
    assert first.result(WAIT) == {"A": "a", "B": "b"}
    assert second.result(WAIT) == {"B": "b", "C": "c", "D": "d"}
    assert source.calls == [["A", "B"], ["C", "D"]]


def test_two_that_need_something_of_each_other_both_finish(clock, source, pool):
    """Each fetches its own part before it waits, so neither waits for ever."""
    cache = make(clock)
    source.hold()
    first = pool.submit(cache.get_many, ["A"], source)
    source.wait_until_started()
    second = pool.submit(cache.get_many, ["A", "B"], source)
    source.wait_until_started()
    third = pool.submit(cache.get_many, ["B", "C"], source)
    source.wait_until_started()
    source.go.set()
    assert [f.result(WAIT) for f in (first, second, third)] == [
        {"A": "a"},
        {"A": "a", "B": "b"},
        {"B": "b", "C": "c"},
    ]


def test_another_key_does_not_wait_for_a_slow_one(clock, source, pool):
    cache = make(clock)
    source.hold()
    slow = pool.submit(cache.get_many, ["A"], source)
    source.wait_until_started()
    assert pool.submit(cache.get_many, ["B"], lambda keys: {"B": "b"}).result(2) == {"B": "b"}
    assert not slow.done()


@pytest.mark.parametrize("answer", [lambda keys: 1 / 0, lambda keys: {}])
def test_a_failure_releases_everyone_and_is_not_remembered_as_an_answer(
    clock, source, pool, answer
):
    cache = make(clock)
    source.hold()
    source.answer = answer
    asked = [pool.submit(cache.get_many, ["A"], source) for _ in range(4)]
    waiting(3)
    source.go.set()
    assert [f.result(WAIT) for f in asked] == [{}] * 4
    assert counted()["error"] == 1

    # Left alone for five seconds, then asked for again.
    source.answer = lambda keys: {"A": "back"}
    assert cache.get_many(["A"], source) == {}
    clock.now += 5
    assert cache.get_many(["A"], source) == {"A": "back"}
    assert len(source.calls) == 2


def test_each_failure_in_a_row_is_left_alone_longer_up_to_a_limit(clock, source):
    cache = make(clock, first_backoff=5, longest_backoff=40)
    source.answer = lambda keys: {}
    pauses = []
    for _ in range(6):
        before, calls = clock.now, len(source.calls)
        while len(source.calls) == calls:
            cache.get_many(["A"], source)
            clock.now += 1
        pauses.append(clock.now - 1 - before)
    # From one failure to the next: 5, 10, 20, then never more than 40.
    assert pauses == [0, 4, 9, 19, 39, 39]

    clock.now += 40
    source.answer = lambda keys: {"A": "a"}
    assert cache.get_many(["A"], source) == {"A": "a"}
    clock.now += 90
    source.answer = lambda keys: {}
    cache.get_many(["A"], source)
    clock.now += 5
    calls = len(source.calls)
    cache.get_many(["A"], source)
    assert len(source.calls) == calls + 1, "a success must start the count again"


def test_other_traffic_does_not_make_a_failing_key_look_new(clock, source):
    cache = make(clock, first_backoff=5)
    fail, work = (lambda keys: {}), (lambda keys: {k: 1 for k in keys})
    cache.get_many(["BAD"], fail)
    clock.now += 6
    cache.get_many(["GOOD"], work)  # a store clears what is out of date
    cache.get_many(["BAD"], fail)
    clock.now += 6  # past the first pause, within the second
    assert cache.get_many(["BAD"], work) == {}


def test_one_failing_key_does_not_hold_back_another(clock, source):
    cache = make(clock)
    source.answer = lambda keys: {}
    cache.get_many(["BAD"], source)
    source.answer = lambda keys: {k: 1 for k in keys}
    assert cache.get_many(["BAD", "GOOD"], source) == {"GOOD": 1}


def test_a_key_the_source_does_not_know_is_remembered_as_that(clock, source):
    cache = make(clock)
    source.answer = lambda keys: {"A": "a"}
    assert cache.get_many(["A", "GONE"], source) == {"A": "a"}
    assert cache.get_many(["A", "GONE"], source) == {"A": "a"}
    assert source.calls == [["A", "GONE"]]
    assert counted()["hit"] == 2


def test_a_wait_that_runs_out_leaves_the_fetch_and_the_others_alone(clock, source, pool):
    cache = make(clock, wait=0.05)
    patient = make(clock)
    patient._entries, patient._flights, patient._lock = cache._entries, cache._flights, cache._lock
    source.hold()
    owner = pool.submit(cache.get_many, ["A"], source)
    source.wait_until_started()
    stays = pool.submit(patient.get_many, ["A"], source)
    waiting(1)
    assert cache.get_many(["A"], source) == {}
    assert counted()["timeout"] == 1
    source.go.set()
    assert owner.result(WAIT) == stays.result(WAIT) == {"A": "a"}
    assert cache.get_many(["A"], source) == {"A": "a"}
    assert source.calls == [["A"]]


def test_a_fetch_that_hangs_does_not_lock_its_key(clock, source, pool):
    """Its late answer goes to whoever asked for it, and does not replace the
    newer one."""
    cache = make(clock)
    source.hold()
    source.answer = lambda keys: {"A": "late"}
    hung = pool.submit(cache.get_many, ["A"], source)
    source.wait_until_started()
    clock.now += WAIT
    assert cache.get_many(["A"], lambda keys: {"A": "new"}) == {"A": "new"}
    source.go.set()
    assert hung.result(WAIT) == {"A": "late"}
    assert cache.get_many(["A"], source) == {"A": "new"}


def test_an_interrupted_fetch_releases_those_who_wait(clock, source, pool):
    cache = make(clock)
    source.hold()

    def interrupted(keys):
        raise KeyboardInterrupt

    source.answer = interrupted
    owner = pool.submit(cache.get_many, ["A"], source)
    source.wait_until_started()
    other = pool.submit(cache.get_many, ["A"], source)
    waiting(1)
    source.go.set()
    assert other.result(2) == {}
    with pytest.raises(KeyboardInterrupt):
        owner.result(WAIT)


def test_it_never_holds_more_than_it_may_and_drops_the_least_used(clock, source):
    cache = make(clock, max_entries=3)
    cache.get_many(["A", "B", "C"], source)
    cache.get_many(["A"], source)
    cache.get_many(["D"], source)
    assert counted()["evicted"] == 1 and counted()["size"] == 3
    cache.get_many(["A", "C", "D"], source)
    assert source.calls == [["A", "B", "C"], ["D"]]
    cache.get_many(["B"], source)
    assert source.calls[-1] == ["B"]


def test_what_is_out_of_date_is_cleared_by_the_next_store(clock, source):
    cache = make(clock)
    cache.get_many([f"K{i}" for i in range(50)], source)
    clock.now += 90
    cache.get_many(["A"], source)
    assert counted()["size"] == 1


def test_without_a_lifetime_requests_share_only_while_the_fetch_runs(clock, source, pool):
    cache = make(clock, ttl=0)
    source.hold()
    asked = [pool.submit(cache.get, "A", lambda: source(["A"])["A"]) for _ in range(3)]
    waiting(2)
    source.go.set()
    assert [f.result(WAIT) for f in asked] == ["a"] * 3
    assert cache.get("A", lambda: "again") == "again"
    # Nor is a failure: the source behind it has its own rules for that.
    assert cache.get("A", lambda: 1 / 0) is None
    assert cache.get("A", lambda: "again") == "again"
    assert counted().get("backoff") is None


def test_the_counters_name_the_cache_and_no_key(clock, source):
    make(clock).get_many(["SECRET", "OTHER"], source)
    shown = json.dumps(metrics.snapshot())
    assert '"test"' in shown
    assert "SECRET" not in shown and "OTHER" not in shown
