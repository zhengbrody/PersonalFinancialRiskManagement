"""Live status of background risk checks for the pages that are watching.

A stream is a coroutine waiting on one event: while nothing happens it holds no
thread and no connection. The worker publishes each committed step; a check that
another instance runs is noticed by a slow re-read, which is also where ownership
is checked again. Only ids, state, step, revision and times are ever sent.
"""

import asyncio
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass
from threading import Lock

from starlette.responses import StreamingResponse

from ..core.responses import APIError

MAX_STREAMS = 60
MAX_STREAMS_PER_USER = 4
LIFETIME_S = 600.0
# One tick: a heartbeat, and the authorised re-read. Well inside the 100 s after
# which Cloudflare drops a silent response.
TICK_S = 12.0
# A database that hangs costs each stream a late tick and the server these few
# threads, never one more per stream and tick.
REREAD_TIMEOUT_S = 5.0
REREAD_THREADS = 2

FINISHED = {"completed", "failed", "cancelled", "interrupted"}
GONE = {403, 404, 409, 410}
OPENED, HEARTBEAT = b": open\n\n", b": still here\n\n"
HEADERS = {
    "Cache-Control": "no-store, no-transform",  # nobody stores or recompresses it
    "X-Accel-Buffering": "no",
}
_log = logging.getLogger(__name__)


@dataclass(frozen=True)
class RunStatus:
    run_id: str
    portfolio_id: str
    revision: int
    state: str
    step: str
    updated_at: str

    @classmethod
    def of(cls, record):
        return cls(
            str(record.id),
            str(record.portfolio_id),
            record.revision,
            record.state,
            record.step,
            record.updated_at.isoformat(),
        )

    def frame(self) -> bytes:
        body = json.dumps({"v": 1, **asdict(self)}, separators=(",", ":"))
        return f"id: {self.revision}\nevent: status\ndata: {body}\n\n".encode()


def end_frame(reason: str) -> bytes:
    return f'event: end\ndata: {{"v":1,"reason":"{reason}"}}\n\n'.encode()


class Watcher:
    """One open stream. It keeps only the newest status, so a reader that falls
    behind skips steps instead of filling memory. Belongs to one event loop."""

    def __init__(self, user_id: str, run_id: str):
        self.user_id, self.run_id = user_id, run_id
        self.status: RunStatus | None = None
        self._loop = asyncio.get_running_loop()
        self._news = asyncio.Event()

    def offer(self, status: RunStatus) -> None:
        if self.status is None or status.revision > self.status.revision:
            self.status = status
            self.wake()

    def wake(self) -> None:
        self._news.set()

    def call(self, method, *args) -> None:
        """Run ``method`` on the stream's own loop, from any thread."""
        try:
            self._loop.call_soon_threadsafe(method, *args)
        except RuntimeError:
            pass  # the loop has stopped, and the stream with it

    async def wait(self, seconds: float) -> None:
        try:
            await asyncio.wait_for(self._news.wait(), seconds)
        except TimeoutError:
            return
        self._news.clear()


class RunWatchers:
    """The open streams of one application instance."""

    def __init__(self):
        self._lock = Lock()
        self._open: set[Watcher] = set()
        self._closing = False
        self._reads = ThreadPoolExecutor(REREAD_THREADS, thread_name_prefix="run-events")

    def __len__(self) -> int:
        return len(self._open)

    def join(self, user_id: str, run_id: str) -> Watcher:
        with self._lock:
            mine = sum(1 for w in self._open if w.user_id == user_id)
            if self._closing or len(self._open) >= MAX_STREAMS or mine >= MAX_STREAMS_PER_USER:
                raise APIError(
                    429, "too_many_streams", "Live updates are busy. Read the check instead."
                )
            watcher = Watcher(user_id, run_id)
            self._open.add(watcher)
            return watcher

    def leave(self, watcher: Watcher) -> None:
        with self._lock:
            self._open.discard(watcher)

    def publish(self, record) -> None:
        """A record was committed. Called from the worker's thread."""
        run_id = str(record.id)
        with self._lock:
            watching = [w for w in self._open if w.run_id == run_id]
        for watcher in watching:
            watcher.call(watcher.offer, RunStatus.of(record))

    def close(self) -> None:
        """End every stream: the server is stopping."""
        with self._lock:
            self._closing = True
            watching = list(self._open)
        for watcher in watching:
            watcher.call(watcher.wake)

    async def events(self, watcher, status: RunStatus, *, seen, expires_at: float, reread):
        """Frames for one reader: what changed since revision ``seen``, a
        heartbeat on every quiet tick, and the reason the stream ends.
        ``reread`` is the owner's own read, run in a thread and given up on
        when slow; ``expires_at`` is when the caller's token does."""
        yield OPENED
        started = time.monotonic()
        token_ends = started + expires_at - time.time()
        ends = min(started + LIFETIME_S, token_ends)
        tick = started + TICK_S
        if seen is not None and seen > status.revision:
            seen = None  # not a revision of this run
        while True:
            if watcher.status and watcher.status.revision > status.revision:
                status = watcher.status
            if seen is None or status.revision > seen:
                seen = status.revision
                yield status.frame()
            if status.state in FINISHED:
                yield end_frame("finished")
                return
            if self._closing:
                yield end_frame("shutdown")
                return
            now = time.monotonic()
            if now >= ends:
                yield end_frame("reauthenticate" if now >= token_ends else "expired")
                return
            if now >= tick:
                tick = now + TICK_S
                yield HEARTBEAT
                try:
                    status = await self._reread(reread) or status
                except APIError as exc:
                    if exc.status in GONE:
                        yield end_frame("gone")
                        return
                continue
            await watcher.wait(min(tick, ends) - now)

    async def _reread(self, reread) -> RunStatus | None:
        loop = asyncio.get_running_loop()
        try:
            return await asyncio.wait_for(
                loop.run_in_executor(self._reads, reread), REREAD_TIMEOUT_S
            )
        except TimeoutError:
            _log.warning("run_events.reread_slow")
            return None


class EventStream(StreamingResponse):
    """Gives the stream's place back however it ends, also when the reader left
    before the first byte and the body was never started."""

    def __init__(self, watchers: RunWatchers, watcher: Watcher, content):
        super().__init__(content, media_type="text/event-stream", headers=HEADERS)
        self._leave = lambda: watchers.leave(watcher)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            self._leave()
