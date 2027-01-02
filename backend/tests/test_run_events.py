"""Live status of background checks, over real sockets and real servers."""

import os
import signal
import subprocess
import sys
import threading
import time
from uuid import uuid4

import pytest

from backend.app.core.config import reset_settings_cache
from backend.app.core.responses import APIError
from backend.app.services import metrics, run_events
from backend.tests.run_world import (
    ANA,
    BEN,
    BENS,
    ENV,
    MAIN,
    RUNS,
    SECOND,
    Reader,
    Server,
    World,
    headers,
    token,
    wait_until,
)


@pytest.fixture
def world(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    return World(monkeypatch.setattr)


@pytest.fixture
def server(world):
    from backend.app.main import create_app

    with Server(create_app()) as running:
        yield running
        world.calculation.release()


@pytest.fixture
def quick(monkeypatch):
    """Ticks a test can wait for."""
    monkeypatch.setattr(run_events, "TICK_S", 0.1)


def start(server, world, *, reach=None, **options):
    run_id = str(uuid4())
    answer = server.start(run_id, **options)
    assert answer.status_code == 202, answer.text
    if reach:
        assert world.calculation.reached[reach].wait(5)
    return run_id


def finished(server, run_id, user=ANA):
    wait_until(
        lambda: server.http.get(f"{RUNS}/{run_id}", headers=headers(user)).json()[
            "data"
        ]["state"]
        == "completed"
    )


def test_each_step_arrives_while_the_check_is_still_running(server, world):
    run_id = start(server, world, reach="capturing")
    page = server.watch(run_id)
    wait_until(lambda: page.steps())
    assert page.steps() == [("running", "capturing")]
    world.calculation.release("capturing")
    wait_until(lambda: len(page.steps()) == 2)
    assert page.steps()[1] == ("running", "evaluating")
    world.calculation.release()
    assert page.reason() == "finished"
    assert page.steps()[-1] == ("completed", "done")
    page.join(10)
    assert not page.is_alive(), "the server closes a finished stream"
    wait_until(lambda: server.streams == 0)

    revisions = [s["revision"] for s in page.of("status")]
    assert revisions == sorted(set(revisions))
    assert [id for _, name, id, _ in page.frames if name == "status"] == [
        str(r) for r in revisions
    ]
    allowed = {"v", "run_id", "portfolio_id", "revision", "state", "step", "updated_at"}
    assert all(set(s) == allowed for s in page.of("status"))
    assert page.headers["content-type"].startswith("text/event-stream")
    assert "no-transform" in page.headers["cache-control"]
    assert page.headers["x-accel-buffering"] == "no"


def test_a_check_that_is_already_finished_says_so_at_once(server, world):
    world.calculation.release()
    run_id = start(server, world)
    finished(server, run_id)
    page = server.watch(run_id)
    assert page.reason() == "finished" and page.steps() == [("completed", "done")]


def test_a_reconnect_repeats_nothing_and_misses_nothing(server, world):
    run_id = start(server, world, reach="capturing")
    page = server.watch(run_id)
    wait_until(lambda: page.steps())
    last = page.of("status")[-1]["revision"]
    page.leave()
    wait_until(lambda: server.streams == 0)

    same = server.watch(run_id, last=last)
    wait_until(lambda: same.frames)
    time.sleep(0.2)
    assert same.steps() == []
    same.leave()
    world.calculation.release("capturing")
    assert world.calculation.reached["evaluating"].wait(5)
    behind = server.watch(run_id, last=last)
    wait_until(lambda: behind.steps())
    assert behind.steps() == [("running", "evaluating")]
    # A number this run never reached, or not a number, asks for the present.
    for nonsense in (10**9, "abc", "-1"):
        page = server.watch(run_id, last=nonsense)
        wait_until(lambda page=page: page.steps())
        page.leave()


def test_leaving_stops_the_watching_and_not_the_check(server, world):
    run_id = start(server, world, reach="capturing")
    pages = [server.watch(run_id) for _ in range(3)]
    wait_until(lambda: all(p.steps() for p in pages))
    assert server.streams == 3
    for page in pages:
        page.leave()
    wait_until(lambda: server.streams == 0)
    world.calculation.release()
    finished(server, run_id)
    assert len(world.calculation.calls) == 1


def test_cancelling_reaches_every_page_that_watches(server, world):
    run_id = start(server, world, reach="capturing")
    pages = [server.watch(run_id), server.watch(run_id)]
    wait_until(lambda: all(p.steps() for p in pages))
    answer = server.http.post(f"{RUNS}/{run_id}/cancel", headers=headers())
    assert answer.json()["data"]["state"] == "cancelled"
    for page in pages:
        assert page.reason() == "finished" and page.steps()[-1][0] == "cancelled"


def test_who_may_watch(server, world, monkeypatch):
    run_id = start(server, world)
    url = f"{RUNS}/{run_id}/events"
    asked = {"expected_portfolio_id": MAIN}
    assert server.http.get(url, params=asked).status_code == 401
    in_url = {**asked, "token": token(), "access_token": token()}
    assert (
        server.http.get(url, params=in_url).status_code == 401
    ), "never from the address"
    assert server.http.get(url, params=asked, headers=headers(BEN)).status_code == 404
    other = {"expected_portfolio_id": SECOND}
    assert server.http.get(url, params=other, headers=headers()).status_code == 409
    assert server.http.get(url, headers=headers()).status_code == 422
    missing = server.http.get(
        f"{RUNS}/{uuid4()}/events", params=asked, headers=headers()
    )
    assert missing.status_code == 404
    # A check that ran inside its request has no steps to watch.
    world.calculation.release()
    inside = str(uuid4())
    wait_until(lambda: server.start(inside, background=False).status_code == 200)
    url = f"{RUNS}/{inside}/events"
    assert server.http.get(url, params=asked, headers=headers()).status_code == 404
    monkeypatch.setenv("MINDMARKET_ASYNC_ANALYSIS_ENABLED", "false")
    reset_settings_cache()
    assert server.http.get(url, params=asked, headers=headers()).status_code == 503
    assert server.streams == 0, "a refused reader keeps no place"


def test_an_expiring_token_ends_the_stream_and_a_new_one_goes_on(server, world):
    run_id = start(server, world, reach="capturing")
    page = server.watch(run_id, seconds=1.2)
    assert page.reason() == "reauthenticate"
    assert page.frames[-1][0] > 0.5
    wait_until(lambda: server.streams == 0)
    again = server.watch(run_id, last=page.of("status")[-1]["revision"])
    wait_until(lambda: again.frames)
    world.calculation.release()
    assert again.reason() == "finished"


def test_a_stream_has_a_longest_life(server, world, monkeypatch):
    monkeypatch.setattr(run_events, "LIFETIME_S", 0.3)
    page = server.watch(start(server, world))
    assert page.reason() == "expired"


def test_places_are_limited_per_user_and_in_total(server, world, monkeypatch):
    run_id = start(server, world, reach="capturing")
    bens = start(server, world, portfolio_id=BENS, user=BEN)
    mine = [server.watch(run_id) for _ in range(run_events.MAX_STREAMS_PER_USER)]
    wait_until(lambda: all(p.steps() for p in mine))
    refused = server.watch(run_id)
    wait_until(lambda: refused.status)
    assert refused.status == 429
    other = server.watch(bens, BENS, BEN)
    wait_until(lambda: other.steps())
    monkeypatch.setattr(run_events, "MAX_STREAMS", server.streams)
    late = server.watch(bens, BENS, BEN)
    wait_until(lambda: late.status)
    assert late.status == 429
    mine[0].leave()
    wait_until(lambda: server.streams == run_events.MAX_STREAMS - 1)
    again = server.watch(run_id)
    wait_until(lambda: again.steps())


def test_a_check_another_server_runs_is_noticed(world, server, quick):
    """Two instances on one table. The second only has the slow re-read."""
    from backend.app.main import create_app

    with Server(create_app()) as second:
        run_id = start(server, world, reach="capturing")
        page = second.watch(run_id)
        wait_until(lambda: page.steps())
        repeat = second.start(run_id)
        assert repeat.status_code == 202 and repeat.json()["data"]["state"] == "running"
        world.calculation.release()
        assert page.reason() == "finished" and page.steps()[-1] == ("completed", "done")
    assert len(world.calculation.calls) == 1


def test_the_right_to_watch_is_checked_again(server, world, quick):
    run_id = start(server, world, reach="capturing")
    page = server.watch(run_id)
    wait_until(lambda: page.steps())
    with world.table.lock:
        row = world.table.rows.pop(run_id)
    assert page.reason() == "gone"
    world.table.rows[run_id] = row


def test_a_database_that_fails_or_hangs_does_not_end_the_stream(
    server, world, quick, monkeypatch
):
    monkeypatch.setattr(run_events, "REREAD_TIMEOUT_S", 0.1)
    run_id = start(server, world, reach="capturing")
    pages = [server.watch(run_id) for _ in range(4)]
    wait_until(lambda: all(p.steps() for p in pages))
    world.table.fail = APIError(503, "run_storage_unavailable", "down")
    beats = len(pages[0].of("comment"))
    wait_until(lambda: len(pages[0].of("comment")) > beats + 2)
    world.table.fail = None
    threads = threading.active_count()
    world.table.lock.acquire()  # every read now hangs
    try:
        for page in pages:
            beats = len(page.of("comment"))
            wait_until(
                lambda page=page, beats=beats: len(page.of("comment")) > beats + 4
            )
        # Sixteen reads have been given up on by now. They do not pile up.
        assert threading.active_count() <= threads + run_events.REREAD_THREADS
    finally:
        world.table.lock.release()
    world.calculation.release()
    for page in pages:
        assert page.reason() == "finished"


def test_waiting_holds_no_thread_and_reads_once_a_tick(server, world, monkeypatch):
    monkeypatch.setattr(run_events, "TICK_S", 0.5)
    run_id = start(server, world, reach="capturing")
    time.sleep(0.1)
    threads, reads = threading.active_count(), world.table.reads
    pages = [server.watch(run_id) for _ in range(4)]
    wait_until(lambda: all(len(p.of("comment")) >= 3 for p in pages))
    ours = len(pages)
    extra = threading.active_count() - threads - ours
    # The pool every request uses, and the re-read's own; not one per stream.
    assert extra <= 4 + run_events.REREAD_THREADS
    assert world.table.reads - reads <= ours * 4


def test_minutes_of_streaming_are_not_latency(server, world):
    metrics.reset()
    run_id = start(server, world, reach="capturing")
    page = server.watch(run_id)
    wait_until(lambda: page.steps())
    time.sleep(2)
    page.leave()

    def row():
        routes = metrics.snapshot()["routes"]
        return next((r for r in routes if r["route"].endswith("/events")), None)

    wait_until(row)
    assert row()["count"] == 1 and row()["avg_ms"] < 1800


def test_a_browser_on_another_origin_may_reconnect(server):
    answer = server.http.options(
        f"{RUNS}/{uuid4()}/events",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "authorization,last-event-id",
        },
    )
    assert answer.status_code == 200
    assert "Last-Event-ID" in answer.headers["access-control-allow-headers"]


def test_a_re_read_gives_its_connection_back(monkeypatch):
    """The real store against a local stand-in for the database's API."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from backend.app.services.copilot_jobs import JobStore

    connections = []

    class Api(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            connections.append("open")

        def finish(self):
            super().finish()
            connections.append("closed")

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"[]")

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Api) as api:
        threading.Thread(target=api.serve_forever, daemon=True).start()
        monkeypatch.setenv("SUPABASE_URL", f"http://127.0.0.1:{api.server_port}")
        monkeypatch.setenv("SUPABASE_ANON_KEY", "sb_publishable_test")
        store = JobStore(token(), ANA)
        assert store.get(str(uuid4())) is None and connections == ["open"]
        store.close()
        wait_until(lambda: connections == ["open", "closed"])
        api.shutdown()


def status(revision, state="running"):
    return run_events.RunStatus(
        "r", "p", revision, state, "evaluating", "2026-12-16T17:00:00Z"
    )


@pytest.mark.anyio
async def test_a_slow_reader_gets_the_present_and_not_a_backlog():
    watchers = run_events.RunWatchers()
    watcher = watchers.join("u", "r")
    frames = watchers.events(
        watcher, status(0), seen=None, expires_at=time.time() + 60, reread=lambda: None
    )
    assert await anext(frames) == run_events.OPENED
    assert b'"revision":0' in await anext(frames)
    for revision in range(1, 5001):  # while the reader takes nothing
        watcher.offer(status(revision))
    watcher.offer(status(17))  # late and older: ignored
    assert b'"revision":5000' in await anext(frames)
    watcher.offer(status(5001, "completed"))
    assert b'"revision":5001' in await anext(frames)
    assert b"finished" in await anext(frames)


@pytest.fixture
def anyio_backend():
    return "asyncio"


def test_telling_a_page_whose_loop_has_stopped_is_harmless():
    import asyncio

    async def join():
        watchers = run_events.RunWatchers()
        watcher = watchers.join("u", "r")
        return watchers, watcher

    watchers, watcher = asyncio.run(join())
    watcher.call(watcher.offer, status(1))
    watchers.close()


STOPPING = """
import sys, uvicorn
from backend.app.main import create_app
from backend.tests.run_world import World
world = World(setattr)
uvicorn.run(create_app(), host="127.0.0.1", port=int(sys.argv[1]), log_level="error")
"""


@pytest.mark.parametrize("number", [signal.SIGTERM, signal.SIGINT])
def test_stopping_the_server_ends_the_streams_instead_of_waiting_for_them(number):
    """A process of its own, because signals belong to the main thread."""
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    process = subprocess.Popen(
        [sys.executable, "-c", STOPPING, str(port)], env={**os.environ, **ENV}
    )
    try:
        import httpx

        http = httpx.Client(base_url=f"http://127.0.0.1:{port}", timeout=5)

        def up():
            try:
                return http.get("/api/v1/health").status_code == 200
            except httpx.TransportError:
                return False

        wait_until(up, 30)
        run_id = str(uuid4())
        body = {"id": run_id, "expected_portfolio_id": MAIN, "background": True}
        assert http.post(RUNS, json=body, headers=headers()).status_code == 202
        page = Reader(f"http://127.0.0.1:{port}", run_id, MAIN, ANA)
        wait_until(lambda: page.steps())
        http.close()
        asked = time.monotonic()
        process.send_signal(number)
        assert page.reason() == "shutdown"
        process.wait(8)
        assert time.monotonic() - asked < 8
    finally:
        process.kill()
        process.wait(5)
    assert page.of("end") == [{"v": 1, "reason": "shutdown"}]
