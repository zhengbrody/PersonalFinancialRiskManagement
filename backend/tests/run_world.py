"""Two users, their portfolios and one shared run table, for the tests that
need whole servers. Nothing here reaches a database, a price or a model.

``World`` replaces only the storage seams and the calculation, which a test
steps through by hand; routing, signing, the journal, the worker and the streams
are the real ones. ``Server`` runs an app on a real socket, because TestClient
hands over a streamed body only once it is complete.
"""

from __future__ import annotations

import copy
import json
import socket
import threading
import time
from types import SimpleNamespace
from uuid import uuid4

import httpx
import jwt
import uvicorn

from backend.app.schemas.risk_check import RiskCheck

ANA = "11111111-1111-4111-8111-111111111111"
BEN = "22222222-2222-4222-8222-222222222222"
MAIN = "33333333-3333-4333-8333-333333333333"
SECOND = "44444444-4444-4444-8444-444444444444"
BENS = "55555555-5555-4555-8555-555555555555"
JWT_SECRET = "test-only-jwt-secret-0000000000000000"
ENV = {
    "MINDMARKET_ENV": "dev",
    "MINDMARKET_COPILOT_RUNS_ENABLED": "true",
    "MINDMARKET_ASYNC_ANALYSIS_ENABLED": "true",
    "MINDMARKET_DECISION_SUPPORT_ENABLED": "false",
    "MINDMARKET_RISK_RUN_SIGNING_SECRET": "test-only-signing-root-00000000000000",
    "SUPABASE_JWT_SECRET": JWT_SECRET,
}
RUNS = "/api/v1/copilot/runs"


def token(user=ANA, seconds=600):
    now = time.time()
    claims = {"sub": user, "aud": "authenticated", "iat": int(now), "exp": now + seconds}
    return jwt.encode(claims, JWT_SECRET, algorithm="HS256")


def headers(user=ANA, seconds=600, **more):
    return {"Authorization": f"Bearer {token(user, seconds)}", **more}


def subject(access_token):
    return jwt.decode(access_token, options={"verify_signature": False})["sub"]


def finished_check(portfolio_id):
    return RiskCheck(
        portfolio_id=portfolio_id,
        result_id=str(uuid4()),
        computed_at="2026-12-16T17:00:00+00:00",
        status="limited",
        summary="Coverage first.",
    )


class Table:
    """The run table as every server sees it: owner scope and compare-and-swap."""

    def __init__(self):
        self.rows, self.lock, self.reads = {}, threading.Lock(), 0
        self.fail = None  # raised by every read while set

    def view(self, access_token, user_id):
        return View(self, user_id)


class View:
    def __init__(self, table, user_id):
        self.table, self.user_id = table, user_id

    def _mine(self):
        self.table.reads += 1
        if self.table.fail:
            raise self.table.fail
        return [copy.deepcopy(r) for r in self.table.rows.values() if r["user_id"] == self.user_id]

    def get(self, run_id):
        with self.table.lock:
            return next((r for r in self._mine() if r["id"] == run_id), None)

    def reserve(self, row):
        with self.table.lock:
            if row["id"] in self.table.rows:
                return False
            self.table.rows[row["id"]] = copy.deepcopy(row)
            return True

    def transition(self, old, new):
        with self.table.lock:
            if self.table.rows[old["id"]]["signature"] != old["signature"]:
                return False
            self.table.rows[old["id"]] = copy.deepcopy(new)
            return True

    replace = transition

    def active(self):
        with self.table.lock:
            return [r for r in self._mine() if r["state"] in ("queued", "running")]

    def recent(self, portfolio_id):
        with self.table.lock:
            return [r for r in reversed(self._mine()) if r["portfolio_id"] == portfolio_id][:40]

    def cleanup(self, portfolio_id):
        return 0

    def close(self):
        pass


class Calculation:
    """The report, held at each step until the test lets it go on."""

    def __init__(self):
        self.reached = {"capturing": threading.Event(), "evaluating": threading.Event()}
        self.go = {"capturing": threading.Event(), "evaluating": threading.Event()}
        self.calls = []
        self.error = None

    def hold(self):
        for event in (*self.reached.values(), *self.go.values()):
            event.clear()

    def release(self, *steps):
        for step in steps or self.go:
            self.go[step].set()

    def __call__(self, body, user, *, active_context, resolved_profile, progress=None):
        self.calls.append(active_context)
        for step in ("capturing", "evaluating"):
            if progress:
                progress(step)
            self.reached[step].set()
            assert self.go[step].wait(20), f"the test never released {step}"
        if self.error:
            raise self.error
        return SimpleNamespace(copilot_check=finished_check(body.expected_portfolio_id))


class World:
    def __init__(self, patch, table=None):
        """``patch(target, name, value)``: monkeypatch.setattr, or setattr in a
        process of its own."""
        from backend.app.api.v1 import risk
        from backend.app.services import copilot_jobs, copilot_preferences, copilot_runs
        from libs.auth import portfolios

        self.table, self.calculation = table or Table(), Calculation()
        self.books = {
            user: [self._book(id, user, n) for n, id in enumerate(ids)]
            for user, ids in {ANA: [MAIN, SECOND], BEN: [BENS]}.items()
        }
        patch(copilot_jobs, "JobStore", self.table.view)
        patch(copilot_runs, "RunStore", self.table.view)
        patch(copilot_preferences, "get_confirmed_strict", lambda *a: None)
        patch(portfolios, "list_portfolios", lambda access_token: self._books(access_token))
        patch(portfolios, "get_portfolio", self._get)
        patch(risk, "compute_active_report", self.calculation)

    @staticmethod
    def _book(id, user, n):
        holdings = {"AAA": {"shares": 100 + n, "avg_cost": 80.0}, "BBB": {"shares": 50}}
        money = {"cash_balance": 5000, "margin_loan": 0, "contributed_capital": 20000}
        return {"id": id, "user_id": user, "name": id[:4], "holdings": holdings, **money}

    def _books(self, access_token):
        return copy.deepcopy(self.books[subject(access_token)])

    def _get(self, portfolio_id, access_token):
        return next((b for b in self._books(access_token) if b["id"] == portfolio_id), None)

    def choose(self, portfolio_id, user=ANA):
        """Make another portfolio the active one: the list puts it first."""
        self.books[user].sort(key=lambda b: b["id"] != portfolio_id)

    def stored(self, run_id):
        return json.loads(self.table.rows[run_id]["record"])


class Server:
    """One application instance on its own port and thread."""

    def __init__(self, app):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error")
        self.app, self.url = app, f"http://127.0.0.1:{port}"
        self._server = uvicorn.Server(config)
        self._thread = threading.Thread(target=self._server.run, daemon=True)

    def __enter__(self):
        self._thread.start()
        wait_until(lambda: self._server.started)
        self.http = httpx.Client(base_url=self.url, timeout=10)
        return self

    def __exit__(self, *_):
        self.http.close()
        self.stop()

    def stop(self):
        self._server.should_exit = True
        self._thread.join(timeout=10)
        assert not self._thread.is_alive(), "the server did not stop"

    @property
    def streams(self):
        return len(self.app.state.run_watchers)

    def start(self, run_id, portfolio_id=MAIN, user=ANA, **body):
        body = {"id": run_id, "expected_portfolio_id": portfolio_id, "background": True, **body}
        return self.http.post(RUNS, json=body, headers=headers(user))

    def watch(self, run_id, portfolio_id=MAIN, user=ANA, **options):
        return Reader(self.url, run_id, portfolio_id, user, **options)


class Reader(threading.Thread):
    """A page that is watching: (seconds since it opened, event, id, data)."""

    def __init__(self, url, run_id, portfolio_id, user, last=None, seconds=600):
        super().__init__(daemon=True)
        more = {} if last is None else {"Last-Event-ID": str(last)}
        self._request = (
            f"{url}{RUNS}/{run_id}/events?expected_portfolio_id={portfolio_id}",
            headers(user, seconds, **more),
        )
        self.frames, self.raw, self.status, self.headers = [], b"", None, None
        self._client = httpx.Client(timeout=30)
        self._opened_at = time.monotonic()
        self._left = False
        self.start()

    def run(self):
        url, sent = self._request
        try:
            with self._client.stream("GET", url, headers=sent) as response:
                self.status, self.headers = response.status_code, response.headers
                for chunk in response.iter_raw():
                    self.raw += chunk
                    while b"\n\n" in self.raw:
                        frame, self.raw = self.raw.split(b"\n\n", 1)
                        self.frames.append((time.monotonic() - self._opened_at, *parse(frame)))
                    if self._left:
                        return
        except (httpx.HTTPError, httpx.StreamError, RuntimeError):
            pass

    def leave(self):
        """Close the connection the way a closed tab does."""
        self._left = True
        for connection in self._client._transport._pool.connections:
            stream = connection._connection._network_stream
            stream.get_extra_info("socket").shutdown(socket.SHUT_RDWR)

    def of(self, event):
        return [data for _, name, _, data in list(self.frames) if name == event]

    def steps(self):
        return [(s["state"], s["step"]) for s in self.of("status")]

    def reason(self, timeout=10):
        wait_until(lambda: self.of("end"), timeout)
        return self.of("end")[0]["reason"]


def parse(frame: bytes):
    fields = dict(
        line.split(": ", 1) for line in frame.decode().split("\n") if not line.startswith(":")
    )
    return fields.get("event", "comment"), fields.get("id"), json.loads(fields.get("data", "null"))


def wait_until(ready, timeout=10):
    limit = time.monotonic() + timeout
    while not ready():
        assert time.monotonic() < limit, "timed out"
        time.sleep(0.005)
