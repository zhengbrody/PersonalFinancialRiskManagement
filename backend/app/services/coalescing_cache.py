"""A small cache that makes simultaneous requests for the same key share one fetch.

What it promises:

* **Per key.** A request takes what is cached, waits for what somebody is
  already fetching, and fetches the rest in one batch in its own thread. Two
  requests with no key in common never wait for each other.
* **No lock during a fetch.** The lock covers dictionary work only.
* **A wait ends.** After ``wait`` seconds the caller goes on without the value.
  That changes nothing for the fetch or for the others waiting for it. A fetch
  running longer than that is not joined any more: the next request starts its
  own, so one that hangs does not lock a key.
* **A failure is not an answer.** When a fetch raises, or answers for none of
  its keys, everybody waiting goes on without a value and the keys are left
  alone for a few seconds, longer each time it fails again. A key missing from
  an answer that has others is an answer: it is remembered like a value.

``ttl=0`` remembers nothing, failures included: requests share a fetch only
while it runs. That is for sources with a cache of their own.

**Per process.** Two workers would fetch once each. **Bounded:** at most
``max_entries`` keys, the least recently used dropped first; expired ones are
cleared on every store. 2,000 quotes take about 1 MB.

Counters go to ``metrics`` under the cache's name, never with a key in them.
"""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from typing import Callable, Generic, Hashable, Iterable, Mapping, NamedTuple, Optional, TypeVar

from . import metrics

_log = logging.getLogger(__name__)

V = TypeVar("V")

_ABSENT = object()  # the source answered, and has nothing for this key


class _Entry(NamedTuple):
    value: object
    until: float  # served, or left alone after a failure, until then
    failures: int = 0
    forget_at: float = 0.0


class _Flight:
    """One fetch in progress and, once ``done``, what it brought back."""

    def __init__(self, started: float) -> None:
        self.started = started
        self.done = threading.Event()
        self.values: Mapping = {}


class CoalescingCache(Generic[V]):
    def __init__(
        self,
        name: str,
        *,
        ttl: float,
        wait: float,
        max_entries: int = 2000,
        first_backoff: float = 5.0,
        longest_backoff: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._name = name
        self._ttl = ttl
        self._wait = wait
        self._max_entries = max_entries
        self._first_backoff = first_backoff
        self._longest_backoff = longest_backoff
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, _Entry] = OrderedDict()
        self._flights: dict[Hashable, _Flight] = {}

    def get(self, key: Hashable, load: Callable[[], V]) -> Optional[V]:
        """One value, or ``None`` when there is none or it did not come in time."""
        return self.get_many([key], lambda _: {key: load()}).get(key)

    def get_many(
        self, keys: Iterable[Hashable], load: Callable[[list], Mapping[Hashable, V]]
    ) -> dict[Hashable, V]:
        """The values there are. ``load`` is called at most once, with the keys
        nobody has; a key it cannot serve is simply not in the result."""
        deadline = time.monotonic() + self._wait
        found, joined, mine = self._claim(list(dict.fromkeys(keys)))
        if mine:
            found.update(self._fetch(mine, load))
        for key, flight in joined.items():
            if flight.done.wait(max(0.0, deadline - time.monotonic())):
                if key in flight.values:
                    found[key] = flight.values[key]
            else:
                self._count("timeout")
        return found

    def reset(self) -> None:
        """Test hook. A fetch in progress finishes without being remembered."""
        with self._lock:
            self._entries.clear()
            self._flights.clear()

    def _claim(self, keys: list) -> tuple[dict, dict[Hashable, _Flight], dict[Hashable, _Flight]]:
        """Split ``keys`` into cached values, fetches to wait for, and keys that
        are now this caller's to fetch."""
        found: dict = {}
        joined: dict[Hashable, _Flight] = {}
        mine: dict[Hashable, _Flight] = {}
        hits = left_alone = 0
        now = self._clock()
        flight = _Flight(now)
        with self._lock:
            for key in keys:
                entry = self._entries.get(key)
                running = self._flights.get(key)
                if entry is not None and entry.until > now:
                    self._entries.move_to_end(key)
                    hits += not entry.failures
                    left_alone += bool(entry.failures)
                    if entry.value is not _ABSENT:
                        found[key] = entry.value
                elif running is not None and now - running.started < self._wait:
                    joined[key] = running
                else:
                    self._flights[key] = mine[key] = flight
        self._count("hit", hits)
        self._count("backoff", left_alone)
        self._count("coalesced", len(joined))
        self._count("miss", len(mine))
        return found, joined, mine

    def _fetch(self, mine: dict[Hashable, _Flight], load) -> dict:
        keys, flight = list(mine), next(iter(mine.values()))
        values: dict = {}
        try:
            self._count("load")
            answer = load(keys)
            values = {key: answer[key] for key in keys if key in answer}
        except Exception as exc:  # noqa: BLE001 - a failed fetch is a missing value
            _log.warning("cache.load_failed cache=%s err=%s", self._name, type(exc).__name__)
        finally:
            # Also on the way out of an interrupt: nobody may wait for a fetch
            # that is gone.
            if not values:
                self._count("error")
            self._settle(keys, flight, values)
        return values

    def _settle(self, keys: list, flight: _Flight, values: dict) -> None:
        now = self._clock()
        evicted = 0
        with self._lock:
            flight.values = values
            for key in keys:
                if self._flights.get(key) is not flight:
                    continue  # reset, or taken over by a later fetch
                del self._flights[key]
                if self._ttl > 0:
                    self._remember(key, values.get(key, _ABSENT), failed=not values, now=now)
            for key in [k for k, e in self._entries.items() if e.forget_at <= now]:
                del self._entries[key]
            while len(self._entries) > self._max_entries:
                self._entries.popitem(last=False)
                evicted += 1
            size = len(self._entries)
        flight.done.set()
        self._count("evicted", evicted)
        metrics.record_cache_size(self._name, size)

    def _remember(self, key: Hashable, value: object, *, failed: bool, now: float) -> None:
        before = self._entries.pop(key, None)
        if not failed:
            self._entries[key] = _Entry(value, now + self._ttl, forget_at=now + self._ttl)
            return
        failures = (before.failures if before else 0) + 1
        pause = min(self._longest_backoff, self._first_backoff * 2 ** (failures - 1))
        # Remembered past the pause, or the next failure would start over.
        self._entries[key] = _Entry(
            _ABSENT, now + pause, failures, forget_at=now + pause + self._longest_backoff
        )

    def _count(self, event: str, n: int = 1) -> None:
        metrics.record_cache(self._name, event, n)
