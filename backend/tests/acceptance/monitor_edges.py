"""More stand-ins for the outside world, for the monitor tests.

* ``Feed``: the price download, counted, and held, slowed or broken on request;
* ``JobDatabase``: the checks that migrations 0016, 0017 and 0020 make on a
  background run, line by line, by the database's own clock;
* ``serve`` and ``Watch``: a real socket, because an event stream has to be read
  while it is still open.
"""

from __future__ import annotations

import datetime as dt
import http.client
import json
import socket
import threading
import time
from contextlib import contextmanager
from types import SimpleNamespace

from backend.tests.acceptance import edges
from backend.tests.acceptance.edges import Clock, DBError

_ABSENT = object()


class Feed:
    def __init__(self, market) -> None:
        self.market = market
        self.minute: list[list[str]] = []  # tickers of each minute-price download
        self.daily: list[list[str]] = []
        self.before = None  # called with (is_minute, tickers) before each download

    def download(self, tickers, *args, interval="1d", **kw):
        names = tickers.replace(",", " ").split() if isinstance(tickers, str) else list(tickers)
        minute = interval.endswith(("m", "h"))
        (self.minute if minute else self.daily).append(sorted(names))
        if self.before is not None:
            self.before(minute, sorted(names))
        return self.market.download(tickers, *args, interval=interval, **kw)

    def forget(self) -> None:
        self.minute.clear()
        self.daily.clear()


class Gate:
    """Holds whoever passes until it is opened, or for ``longest`` seconds."""

    def __init__(self, longest: float = 20) -> None:
        self.reached, self._open, self.longest = threading.Event(), threading.Event(), longest

    def hold(self, *_):
        self.reached.set()
        if not self._open.wait(self.longest):
            self._open.set()  # one wait is enough, or a slow failure takes minutes

    def open(self) -> None:
        self._open.set()


# ── background runs in the database ────────────────────────────────


def _time(value) -> dt.datetime | None:
    return None if value is None else dt.datetime.fromisoformat(value.replace("Z", "+00:00"))


def _document(row) -> dict:
    try:
        parsed = json.loads(row["record"])
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) and parsed.get("version") == 2 else {}


def _active(row, now) -> bool:
    doc = _document(row)
    if row["state"] not in ("queued", "running") or not doc or _time(doc["expires_at"]) <= now:
        return False
    return row["state"] == "queued" or (_time(doc.get("lease_until")) or now) > now


class JobDatabase(edges.Database):
    def __init__(self) -> None:
        super().__init__()
        self.lock = threading.RLock()

    def client(self, access_token=None):
        return _JobClient(self, access_token)

    def refuse_second_active(self, user: str, run_id: str) -> None:
        now = Clock.now()
        others = [
            r for r in self.table("copilot_runs") if r["user_id"] == user and r["id"] != run_id
        ]
        if any(_active(r, now) for r in others):
            raise DBError("P0001 copilot_job_limit")

    def transition(self, uid: str, p: dict) -> list[dict]:
        """``transition_copilot_job`` as migration 0020 leaves it."""
        row = next(
            (
                r
                for r in self.table("copilot_runs")
                if r["id"] == p["p_id"]
                and r["user_id"] == uid
                and r["signature"] == p["p_old_signature"]
            ),
            None,
        )
        if row is None:
            return []
        old, new = json.loads(row["record"]), json.loads(p["p_record"])
        state, was, now = p["p_state"], row["state"], Clock.now()
        kept = ("task", "snapshot", "portfolio_revision", "expires_at", "task_id", "task_version")
        if (
            old.get("version") != 2
            or new.get("version") != 2
            or (new["id"], new["user_id"], new["portfolio_id"])
            != (row["id"], uid, row["portfolio_id"])
            or new["state"] != state
            or new["revision"] != old["revision"] + 1
            or any(new.get(k, _ABSENT) != old.get(k, _ABSENT) for k in kept)
            or was not in ("queued", "running", "interrupted")
        ):
            return []
        lease, deadline = _time(old.get("lease_until")), _time(old.get("execution_deadline"))
        alive = lease is not None and lease > now
        if was == "running" and state in ("running", "completed", "failed"):
            same_attempt = new.get("execution_deadline") == old.get("execution_deadline") and (
                new["attempts"] == old["attempts"]
            )
            if not alive or not same_attempt or (deadline or lease) <= now:
                return []
        if state in ("queued", "interrupted") and was == "running" and alive:
            return []
        if state == "completed" and was != "running":
            return []
        if state == "running":
            until, ends = _time(new.get("lease_until")), _time(new.get("execution_deadline"))
            if was == "interrupted" or until is None or not now < until <= (ends or lease):
                return []
            if was == "queued" and (
                ends is None
                or ends > now + dt.timedelta(minutes=5)
                or new["attempts"] != old["attempts"] + 1
                or new["attempts"] > 2
            ):
                return []
        if state == "queued" and was != "queued":
            self.refuse_second_active(uid, row["id"])
        row.update(state=state, record=p["p_record"], signature=p["p_signature"])
        return [dict(row)]


class _JobClient(edges._Client):
    # A real client has a connection of its own, which a stream gives back.
    options = SimpleNamespace(httpx_client=SimpleNamespace(close=lambda: None))

    def table(self, name):
        return _JobQuery(self.db, self.uid, name)

    from_ = table

    def _rpc(self, name, params):
        with self.db.lock:
            if name == "transition_copilot_job":
                return SimpleNamespace(data=self.db.transition(self.uid, params))
            if name == "cleanup_copilot_jobs":
                return SimpleNamespace(data=0)
            return super()._rpc(name, params)


class _JobQuery(edges._Query):
    def execute(self):
        with self.db.lock:
            return super().execute()

    def _insert(self, row):
        doc = _document(row) if self.name == "copilot_runs" else {}
        if doc:
            age = Clock.now() - _time(doc["created_at"])
            fresh = dt.timedelta(minutes=-1) <= age <= dt.timedelta(minutes=5)
            if (row["state"], doc["state"], doc["revision"], doc["attempts"]) != (
                "queued",
                "queued",
                0,
                0,
            ) or not fresh:
                raise DBError("P0001 copilot_job_replay")
            self.db.refuse_second_active(self.uid, row["id"])
        return super()._insert(row)


# ── a real socket ──────────────────────────────────────────────────


@contextmanager
def serve(app):
    """``app`` on a free local port. Its lifespan is already running elsewhere."""
    import uvicorn

    listener = socket.create_server(("127.0.0.1", 0))
    server = uvicorn.Server(
        uvicorn.Config(app, lifespan="off", log_level="error", timeout_graceful_shutdown=1)
    )
    thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
    thread.start()
    give_up = time.monotonic() + 10
    while not server.started and time.monotonic() < give_up:
        time.sleep(0.01)
    try:
        yield listener.getsockname()[1]
    finally:
        server.should_exit = True
        thread.join(5)


def _parsed(text):
    try:
        return json.loads(text or "null")
    except ValueError:
        return text


class Watch:
    """One reader of an event stream, on its own connection and thread."""

    def __init__(self, port: int, path: str, headers: dict) -> None:
        self.events: list[dict] = []
        self.raw, self.closed = "", threading.Event()
        self.first_event_after: float | None = None
        self._began = time.monotonic()
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=40)
        connection.request("GET", path, headers=headers)
        self._socket = connection.sock
        self._response = connection.getresponse()
        self.status = self._response.status
        self.headers = {k.lower(): v for k, v in self._response.getheaders()}
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self) -> None:
        event: dict = {}
        try:
            for line in iter(self._response.readline, b""):
                text = line.decode()
                self.raw += text
                field, _, value = text.rstrip("\r\n").partition(":")
                if text.strip():
                    if field:
                        event[field] = value.strip()
                elif "data" in event or "event" in event:
                    if self.first_event_after is None:
                        self.first_event_after = time.monotonic() - self._began
                    self.events.append({**event, "data": _parsed(event.get("data"))})
                    event = {}
        except (OSError, ValueError, http.client.HTTPException):
            pass
        finally:
            self.closed.set()

    def until(self, test, seconds: float = 15) -> bool:
        """Whether ``test(events)`` came true while the stream was read."""
        give_up = time.monotonic() + seconds
        while time.monotonic() < give_up:
            if test(self.events):
                return True
            if self.closed.is_set():
                break
            time.sleep(0.02)
        return bool(test(self.events))

    def finish(self, seconds: float = 20) -> list[dict]:
        """Every event, once the server has closed the stream."""
        assert self.closed.wait(seconds), f"still open after {seconds}s: {self.raw[-400:]}"
        return self.events

    def leave(self) -> None:
        """Hang up, as closing the tab does."""
        try:
            self._socket.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.closed.wait(5)

    @property
    def updates(self) -> list[dict]:
        return [e["data"] for e in self.events if e.get("event") == "status"]
