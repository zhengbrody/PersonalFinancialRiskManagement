"""A risk check that goes on without the page, and the stream that reports it.

Written from ``docs/risk-monitor-2027-01.md``. The app runs behind a real
socket, the worker is the app's own, and the only thing held back is the price
download: while it is held, a check is really at work and really not finished.
"""

from __future__ import annotations

import datetime as dt
import logging
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.tests.acceptance import edges
from backend.tests.acceptance.conftest import STOCKS, data
from backend.tests.acceptance.edges import Clock
from backend.tests.acceptance.monitor_edges import Feed, Gate, JobDatabase, Watch, serve

RUNS = "/copilot/runs"
SHOWN = {"v", "run_id", "portfolio_id", "revision", "state", "step", "updated_at"}
STEPS = ["queued", "capturing", "evaluating", "done"]
FINAL = {"completed", "failed", "cancelled", "interrupted"}


@pytest.fixture
def switches(monkeypatch):
    monkeypatch.setattr(edges, "Database", JobDatabase)
    for flag in ("COPILOT_RUNS", "ASYNC_ANALYSIS"):
        monkeypatch.setenv(f"MINDMARKET_{flag}_ENABLED", "true")


class Desk:
    """Starts, reads and watches checks of one $25,000 account."""

    def __init__(self, world, mint, gate, port) -> None:
        self.world, self.mint, self.gate, self.port = world, mint, gate, port
        self.pid, self.user = world.pid, world.user

    def start(self, run_id=None, background=True, pid=None):
        body = {"id": run_id or str(uuid.uuid4()), "expected_portfolio_id": pid or self.pid}
        if background:  # left out otherwise, as a page from before it sends nothing
            body["background"] = True
        return self.world.call("POST", RUNS, json=body)

    def begin(self) -> str:
        """A check that has been accepted and is at work on the held download."""
        answer = self.start()
        assert answer.status_code == 202, f"{answer.status_code}: {answer.text[:300]}"
        assert self.gate.reached.wait(10), "nothing picked the check up"
        return answer.json()["data"]["id"]

    def read(self, run_id, user=None):
        return self.world.call("GET", f"{RUNS}/{run_id}", user=user)

    def state(self, run_id) -> str:
        return data(self.read(run_id))["state"]

    def cancel(self, run_id, user=None):
        return self.world.call("POST", f"{RUNS}/{run_id}/cancel", user=user)

    def settle(self, run_id, seconds=20) -> dict:
        """The check once it is over."""
        give_up = time.monotonic() + seconds
        while time.monotonic() < give_up:
            run = data(self.read(run_id))
            if run["state"] in FINAL:
                return run
            time.sleep(0.05)
        raise AssertionError(f"still {run['state']} after {seconds}s")

    def token(self, user=None, **claims) -> str:
        return self.mint(sub=user or self.user, **claims)

    def watch(self, run_id, token=None, pid=None, after=None, query="") -> Watch:
        headers = {} if token == "" else {"Authorization": f"Bearer {token or self.token()}"}
        if after is not None:
            headers["Last-Event-ID"] = str(after)
        path = f"/api/v1{RUNS}/{run_id}/events?expected_portfolio_id={pid or self.pid}{query}"
        return Watch(self.port, path, headers)


@pytest.fixture
def desk(switches, book1, mint_token, monkeypatch):
    import yfinance

    feed, gate = Feed(book1.market), Gate()
    feed.before = lambda minute, _: None if minute else gate.hold()
    monkeypatch.setattr(yfinance, "download", feed.download)
    with serve(book1.http.app) as port:
        yield Desk(book1, mint_token, gate, port)
        gate.open()


def reason(event) -> str:
    assert event["event"] == "end", event
    return event["data"] if isinstance(event["data"], str) else event["data"]["reason"]


def opened(stream: Watch) -> Watch:
    assert stream.status == 200, f"{stream.status}: {stream.raw[:300]}"
    assert stream.headers["content-type"].startswith("text/event-stream")
    return stream


# ── starting ───────────────────────────────────────────────────────


def test_start_is_accepted_before_the_work_is_done(desk):
    with ThreadPoolExecutor(1) as pool:
        answer = pool.submit(desk.start).result(5)  # the download is still held
    assert answer.status_code == 202, answer.text[:300]
    run = answer.json()["data"]
    assert (run["state"], run["step"], run["result"]) == ("queued", "queued", None)
    assert run["portfolio_id"] == desk.pid and isinstance(run["revision"], int)
    assert desk.gate.reached.wait(10)
    at_work = data(desk.read(run["id"]))
    assert (at_work["state"], at_work["result"]) == ("running", None)
    desk.gate.open()
    done = desk.settle(run["id"])
    assert (done["state"], done["step"]) == ("completed", "done")
    assert done["result"]["portfolio_id"] == desk.pid and done["result"]["metrics"]


def test_start_without_background_answers_with_the_result_as_before(desk):
    desk.gate.open()
    answer = desk.start(background=False)
    assert answer.status_code == 200
    run = data(answer)
    assert run["state"] == "completed" and run["result"]["portfolio_id"] == desk.pid


def test_start_twice_with_one_id_is_one_check(desk):
    run_id = str(uuid.uuid4())
    with ThreadPoolExecutor(2) as pool:
        answers = list(pool.map(lambda _: desk.start(run_id), range(2)))
    assert [a.status_code for a in answers] == [202, 202] or sorted(
        a.status_code for a in answers
    ) == [200, 202], [a.text[:200] for a in answers]
    desk.gate.open()
    first = desk.settle(run_id)
    # Asking again after it is done gives the same result, not a second one.
    again = desk.start(run_id).json()["data"]
    assert again["state"] == "completed" and again["revision"] == first["revision"]
    assert again["result"]["result_id"] == first["result"]["result_id"]
    assert len(desk.world.db.table("copilot_runs")) == 1


def test_start_a_second_check_while_one_is_active_is_refused_and_not_kept(desk):
    first = desk.begin()
    second = desk.start()
    assert second.status_code == 429, second.text[:300]
    assert [r["id"] for r in desk.world.db.table("copilot_runs")] == [first]


def test_start_for_a_portfolio_that_is_not_selected_is_refused(desk):
    other = desk.world.db.portfolio(desk.user, holdings={"AAA": {"shares": 1}}, is_default=False)
    answer = desk.start(pid=other)
    assert answer.status_code == 409 and desk.world.db.table("copilot_runs") == []


def test_start_in_the_background_needs_both_switches(desk, monkeypatch):
    from backend.app.core.config import reset_settings_cache

    monkeypatch.setenv("MINDMARKET_ASYNC_ANALYSIS_ENABLED", "false")
    reset_settings_cache()
    desk.gate.open()
    assert desk.start().status_code != 202
    # What already worked without the switch still does.
    assert data(desk.start(background=False))["state"] == "completed"


# ── the stream ─────────────────────────────────────────────────────


def test_stream_reports_the_states_in_the_order_they_happen(desk):
    run_id = desk.begin()
    stream = opened(desk.watch(run_id))
    assert stream.until(lambda e: bool(e), 5), "no first status while the check was at work"
    assert stream.first_event_after < 3
    assert stream.updates[-1]["step"] == "capturing" and stream.updates[-1]["state"] == "running"
    time.sleep(1.5)
    # Nothing moves on by itself while the download is held.
    assert {u["step"] for u in stream.updates} <= {"queued", "capturing"}
    desk.gate.open()
    events = stream.finish()
    steps = [STEPS.index(u["step"]) for u in stream.updates]
    assert steps == sorted(steps)
    assert (stream.updates[-1]["state"], stream.updates[-1]["step"]) == ("completed", "done")
    assert reason(events[-1]) == "finished"
    assert data(desk.read(run_id))["result"]["metrics"]


def test_stream_ids_are_revisions_and_only_go_up(desk):
    run_id = desk.begin()
    stream = opened(desk.watch(run_id))
    desk.gate.open()
    stream.finish()
    ids = [int(e["id"]) for e in stream.events if e["event"] == "status"]
    assert ids == [u["revision"] for u in stream.updates]
    assert ids == sorted(set(ids))
    assert ids[-1] == data(desk.read(run_id))["revision"]


def test_stream_carries_only_the_agreed_fields(desk):
    run_id = desk.begin()
    token = desk.token()
    stream = opened(desk.watch(run_id, token=token))
    desk.gate.open()
    stream.finish()
    assert stream.updates
    for update in stream.updates:
        assert set(update) == SHOWN
        assert (update["run_id"], update["portfolio_id"]) == (run_id, desk.pid)
    for private in (token, desk.user, *STOCKS, "25000", "5000", "metrics", "usd", "signature"):
        assert private not in stream.raw, private


def test_stream_resumes_after_the_last_event_seen(desk):
    run_id = desk.begin()
    first = opened(desk.watch(run_id))
    assert first.until(bool, 5)
    seen = int(first.events[-1]["id"])
    first.leave()
    desk.gate.open()
    desk.settle(run_id)
    rest = opened(desk.watch(run_id, after=seen))
    events = rest.finish(10)
    assert rest.updates, "the end was missed while nobody watched and never told"
    assert all(u["revision"] > seen for u in rest.updates)
    assert rest.updates[-1]["state"] == "completed" and reason(events[-1]) == "finished"


def test_stream_with_nothing_left_to_say_just_ends(desk):
    run_id = desk.begin()
    desk.gate.open()
    last = desk.settle(run_id)["revision"]
    stream = opened(desk.watch(run_id, after=last))
    events = stream.finish(10)
    assert stream.updates == [] and reason(events[-1]) == "finished"


def test_stream_opened_after_the_end_gives_the_final_state_once(desk):
    run_id = desk.begin()
    desk.gate.open()
    desk.settle(run_id)
    stream = opened(desk.watch(run_id))
    events = stream.finish(10)
    assert [u["state"] for u in stream.updates] == ["completed"]
    assert reason(events[-1]) == "finished"


def test_stream_reconnecting_never_starts_the_work_again(desk):
    run_id = desk.begin()
    for _ in range(3):
        stream = opened(desk.watch(run_id))
        assert stream.until(bool, 5)
        stream.leave()
    desk.gate.open()
    first = desk.settle(run_id)["result"]["result_id"]
    opened(desk.watch(run_id)).finish(10)
    assert data(desk.read(run_id))["result"]["result_id"] == first
    assert len(desk.world.db.table("copilot_runs")) == 1


def test_stream_is_not_to_be_stored_or_compressed_on_the_way(desk):
    run_id = desk.begin()
    desk.gate.open()
    stream = opened(desk.watch(run_id))
    cache = stream.headers.get("cache-control", "")
    assert "no-store" in cache or "no-cache" in cache
    assert "content-encoding" not in stream.headers


# ── leaving and cancelling ─────────────────────────────────────────


def test_closing_the_page_does_not_cancel(desk):
    run_id = desk.begin()
    stream = opened(desk.watch(run_id))
    assert stream.until(bool, 5)
    stream.leave()
    time.sleep(0.5)
    assert desk.state(run_id) == "running"
    desk.gate.open()
    done = desk.settle(run_id)
    assert done["state"] == "completed" and done["result"]["metrics"]


def test_cancelling_stops_the_check_and_the_stream_says_so(desk):
    run_id = desk.begin()
    stream = opened(desk.watch(run_id))
    assert stream.until(bool, 5)
    assert data(desk.cancel(run_id))["state"] == "cancelled"
    events = stream.finish(10)
    assert stream.updates[-1]["state"] == "cancelled" and reason(events[-1]) == "finished"
    # The download comes back after the cancel: nothing is published from it.
    desk.gate.open()
    time.sleep(1.5)
    late = data(desk.read(run_id))
    assert (late["state"], late["result"]) == ("cancelled", None)


def test_a_worker_that_dies_leaves_an_interrupted_check_not_a_running_one(desk):
    """Its lease runs out while the download is still held, as after a restart."""
    run_id = desk.begin()
    stream = opened(desk.watch(run_id))
    assert stream.until(bool, 5)
    Clock.advance(minutes=6)
    gone = data(desk.read(run_id))
    assert (gone["state"], gone["result"]) == ("interrupted", None)
    stream.finish(10)
    assert stream.updates[-1]["state"] == "interrupted"
    assert len(desk.world.db.table("copilot_runs")) == 1


# ── who may look ───────────────────────────────────────────────────


@pytest.fixture
def stranger(desk):
    """Another account, with a portfolio of its own."""
    user = str(uuid.uuid4())
    return user, desk.world.db.portfolio(user, holdings={"AAA": {"shares": 1}})


def refused_stream(stream: Watch, *codes) -> None:
    assert stream.status in codes, f"{stream.status}: {stream.raw[:300]}"
    assert "text/event-stream" not in stream.headers.get("content-type", "")
    assert not stream.updates


def test_access_another_account_finds_nothing(desk, stranger):
    user, pid = stranger
    run_id = desk.begin()
    for response in (desk.read(run_id, user=user), desk.cancel(run_id, user=user)):
        assert response.status_code == 404 and desk.pid not in response.text
    for claimed in (pid, desk.pid):
        refused_stream(desk.watch(run_id, token=desk.token(user), pid=claimed), 403, 404, 409)
    assert desk.state(run_id) == "running"


def test_access_a_stream_belongs_to_one_portfolio(desk):
    run_id = desk.begin()
    other = desk.world.db.portfolio(desk.user, holdings={"AAA": {"shares": 1}}, is_default=False)
    refused_stream(desk.watch(run_id, pid=other), 404, 409)


def test_access_needs_the_header_and_never_a_token_in_the_address(desk):
    run_id = desk.begin()
    refused_stream(desk.watch(run_id, token=""), 401)
    good = desk.token()
    for name in ("access_token", "token"):
        refused_stream(desk.watch(run_id, token="", query=f"&{name}={good}"), 401, 422)
    refused_stream(desk.watch(run_id, token=desk.token(exp=int(time.time()) - 60)), 401)


def test_access_ends_with_the_token_and_asks_to_sign_in_again(desk):
    # Tokens run on real time, so the held clock is put there for this one.
    real = dt.datetime.fromtimestamp(time.time(), dt.timezone.utc)
    Clock.set(real.strftime("%Y-%m-%dT%H:%M:%SZ"))
    run_id = desk.begin()
    stream = opened(desk.watch(run_id, token=desk.token(exp=int(time.time()) + 3)))
    assert stream.until(bool, 3)
    Clock.advance(seconds=4)
    assert reason(stream.finish(25)[-1]) == "reauthenticate"
    assert desk.state(run_id) == "running", "the check must outlive the token"
    # A fresh token picks the same check up where it was.
    again = opened(desk.watch(run_id, after=stream.events[0]["id"]))
    desk.gate.open()
    assert reason(again.finish()[-1]) == "finished"


def test_access_to_a_check_that_does_not_exist(desk):
    opened(desk.watch(desk.begin()))  # the route itself is there
    refused_stream(desk.watch(str(uuid.uuid4())), 404)


def test_watching_takes_nothing_from_the_rest_of_the_app(desk, caplog):
    caplog.set_level(logging.DEBUG)
    run_id = desk.begin()
    token = desk.token()
    streams = [desk.watch(run_id, token=token) for _ in range(6)]
    assert opened(streams[0]).until(bool, 5)
    with ThreadPoolExecutor(1) as pool:
        assert pool.submit(desk.state, run_id).result(5) == "running"
    desk.gate.open()
    for stream in streams:
        if stream.status == 200:  # a limit on streams per person is allowed
            stream.finish()
    assert token not in caplog.text


def test_the_other_kind_of_background_run_is_not_confused_by_it(desk):
    """Both kinds live in one table. The list of candidate runs must not call a
    risk check an unreadable record."""
    run_id = desk.begin()
    desk.gate.open()
    desk.settle(run_id)
    path = f"/copilot/decision-runs?expected_portfolio_id={desk.pid}"
    listed = data(desk.world.call("GET", path))
    assert listed["runs"] == [] and listed["untrusted_records"] == 0
