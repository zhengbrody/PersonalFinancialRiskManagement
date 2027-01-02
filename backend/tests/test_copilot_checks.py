"""Risk checks in the background: real routes, journal and worker on a shared
in-memory run table. Database rules are proven in test_copilot_jobs_postgres."""

import json
import time
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

import pandas as pd
import pytest

from backend.app.api.v1 import risk
from backend.app.core.responses import APIError
from backend.app.services import copilot_jobs as jobs
from backend.app.services import copilot_runs as runs
from backend.tests.run_world import (
    ANA,
    BEN,
    BENS,
    ENV,
    MAIN,
    RUNS,
    SECOND,
    World,
    headers,
    wait_until,
)

REAL_REPORT = risk.compute_active_report


@pytest.fixture
def world(monkeypatch):
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    return World(monkeypatch.setattr)


@pytest.fixture
def api(world, test_client):
    def call(method, path="", user=ANA, **options):
        return test_client.request(method, RUNS + path, headers=headers(user), **options)

    call.client = test_client
    yield call
    world.calculation.release()


def body(run_id, portfolio_id=MAIN, **more):
    return {"id": run_id, "expected_portfolio_id": portfolio_id, "background": True, **more}


def read(api, run_id, user=ANA):
    return api("GET", f"/{run_id}", user).json()["data"]


def settle(api, run_id, *states, user=ANA):
    wait_until(lambda: read(api, run_id, user)["state"] in states)
    return read(api, run_id, user)


def test_answers_at_once_and_reports_each_step_as_it_is_reached(api, world):
    run_id, calculation = str(uuid4()), world.calculation
    answer = api("POST", json=body(run_id))
    assert answer.status_code == 202
    assert answer.json()["data"]["state"] == "queued" and answer.json()["data"]["revision"] == 0
    assert calculation.reached["capturing"].wait(5)
    reading = read(api, run_id)
    assert (reading["state"], reading["step"], reading["result"]) == ("running", "capturing", None)
    calculation.release("capturing")
    assert calculation.reached["evaluating"].wait(5)
    working = read(api, run_id)
    assert (working["state"], working["step"], working["result"]) == ("running", "evaluating", None)
    assert working["revision"] > reading["revision"]
    calculation.release()
    done = settle(api, run_id, "completed")
    assert done["step"] == "done" and done["result"]["portfolio_id"] == MAIN
    assert done["revision"] > working["revision"]


def test_the_real_report_says_when_it_reads_prices_and_when_it_calculates(
    world, api, monkeypatch, request
):
    """The steps come from the report itself, not from the worker around it."""
    from backend.app.services import snapshots, user_journey
    from backend.tests import test_report_from_active as fixtures

    monkeypatch.undo()  # the real compute_active_report back
    for name, value in ENV.items():
        monkeypatch.setenv(name, value)
    World(monkeypatch.setattr, world.table)
    monkeypatch.setattr(risk, "compute_active_report", REAL_REPORT)
    monkeypatch.setattr(snapshots, "get_snapshot_history", lambda *a, **k: [])
    monkeypatch.setattr(user_journey, "record_milestone", lambda *a: None)
    prices = fixtures.fake_price_history.__wrapped__(monkeypatch)
    prices.set(fixtures._make_history(["AAA", "BBB"]))
    engine = fixtures.fake_engine.__wrapped__(monkeypatch)
    engine.last_report = fixtures._FakeReport()
    from backend.app.services import market_data

    run_id, seen = str(uuid4()), []
    monkeypatch.setattr(
        market_data,
        "get_price_history",
        lambda *a, **k: seen.append(("prices", world.stored(run_id)["step"])) or prices(*a, **k),
    )
    calculate = engine.run
    monkeypatch.setattr(
        engine,
        "run",
        lambda self: seen.append(("engine", world.stored(run_id)["step"])) or calculate(self),
    )
    assert api("POST", json=body(run_id)).status_code == 202
    done = settle(api, run_id, "completed", "failed")
    assert done["state"] == "completed", done
    # (The benchmark for the volatility chart is read after the calculation.)
    assert seen[:2] == [("prices", "capturing"), ("engine", "evaluating")]
    assert {m["key"] for m in done["result"]["metrics"]} >= {"volatility"}


def test_the_switches_are_needed_and_nothing_else_is_opened(api, monkeypatch, world):
    from backend.app.core.config import reset_settings_cache

    def switched(name, value):
        monkeypatch.setenv(name, value)
        reset_settings_cache()

    run_id = str(uuid4())
    for name, code in (
        ("MINDMARKET_ASYNC_ANALYSIS_ENABLED", "background_unavailable"),
        ("MINDMARKET_COPILOT_RUNS_ENABLED", "runs_unavailable"),
    ):
        switched(name, "false")
        for call in (
            lambda: api("POST", json=body(run_id)),
            lambda: api("POST", f"/{run_id}/resume"),
        ):
            refused = call()
            assert refused.status_code == 503 and refused.json()["error"]["code"] == code
        switched(name, "true")
    assert world.table.rows == {}
    # Decision support is off in this world: its runs stay closed.
    from backend.tests.test_copilot_candidates import task

    candidate = {"id": run_id, "task": task().model_dump(mode="json")}
    refused = api.client.post("/api/v1/copilot/decision-runs", json=candidate, headers=headers(ANA))
    assert refused.status_code == 503 and refused.json()["error"]["code"] == "jobs_unavailable"
    assert api("POST", json=body(run_id)).status_code == 202


def test_without_background_the_request_waits_as_before(api, world):
    world.calculation.release()
    run_id = str(uuid4())
    plain = {"id": run_id, "expected_portfolio_id": MAIN}
    for payload in (plain, {**plain, "background": False}):
        answer = api("POST", json=payload)
        assert answer.status_code == 200
        assert answer.json()["data"]["state"] == "completed"
        assert answer.json()["data"]["step"] is None
    assert len(world.calculation.calls) == 1 and world.stored(run_id)["version"] == 1
    assert read(api, run_id)["state"] == "completed"
    assert api("POST", f"/{run_id}/cancel").json()["data"]["state"] == "completed"


def test_one_check_at_a_time_and_a_repeat_is_the_same_check(api, world):
    first, second = str(uuid4()), str(uuid4())
    assert api("POST", json=body(first)).status_code == 202
    assert world.calculation.reached["capturing"].wait(5)
    again = api("POST", json=body(first))
    assert again.status_code == 202 and again.json()["data"]["state"] == "running"
    refused = api("POST", json=body(second))
    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "too_many_active_runs"
    # Named, so another tab or device can watch it instead of starting one.
    assert refused.json()["error"]["details"] == {"run_id": first, "portfolio_id": MAIN}
    assert api("POST", user=BEN, json=body(str(uuid4()), BENS)).status_code == 202
    world.calculation.release()
    settle(api, first, "completed")
    done = api("POST", json=body(first))
    assert done.status_code == 200 and done.json()["data"]["state"] == "completed"
    assert second not in world.table.rows


def test_a_user_sees_neither_another_users_check_nor_another_portfolios(api, world):
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    for method, path in (
        ("GET", f"/{run_id}"),
        ("POST", f"/{run_id}/cancel"),
        ("POST", f"/{run_id}/resume"),
    ):
        assert api(method, path, BEN).status_code == 404, path
    assert api("POST", json=body(run_id, SECOND)).status_code == 409
    assert api("POST", json=body(str(uuid4()), BENS)).status_code in (409, 429)
    assert len(world.table.rows) == 1


def test_editing_the_portfolio_ends_the_check_and_choosing_another_does_not(api, world):
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    assert world.calculation.reached["capturing"].wait(5)
    world.choose(SECOND)
    world.calculation.release()
    assert settle(api, run_id, "completed", "failed")["state"] == "completed"

    # Edited while it was still waiting: nothing is calculated at all.
    world.choose(MAIN)
    world.books[ANA][0]["margin_loan"] = 1
    waiting = str(uuid4())
    with risk._check_capacity:
        api("POST", json=body(waiting))
        world.books[ANA][0]["margin_loan"] = 2
    assert settle(api, waiting, "completed", "failed")["error_code"] == "portfolio_changed"
    assert len(world.calculation.calls) == 1

    world.calculation.hold()
    edited = str(uuid4())
    api("POST", json=body(edited))
    assert world.calculation.reached["capturing"].wait(5)
    world.books[ANA][0]["cash_balance"] = 1
    world.calculation.release()
    failed = settle(api, edited, "completed", "failed")
    assert (failed["state"], failed["error_code"], failed["result"]) == (
        "failed",
        "portfolio_changed",
        None,
    )


@pytest.mark.parametrize(
    "error,code",
    [
        (APIError(422, "no_market_data", "Could not fetch prices."), "no_market_data"),
        (APIError(500, "server_error", "private detail"), "analysis_failed"),
        (RuntimeError("holdings and token must not reach logs"), "analysis_failed"),
    ],
)
def test_a_failure_keeps_only_a_code(api, world, error, code, caplog):
    world.calculation.error = error
    world.calculation.release()
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    failed = settle(api, run_id, "failed")
    assert failed["error_code"] == code and failed["result"] is None
    assert "holdings and token" not in caplog.text + json.dumps(world.stored(run_id))


def test_cancelling_while_queued_means_it_never_starts(api, world):
    assert risk._check_capacity.acquire(blocking=False)
    try:
        run_id = str(uuid4())
        assert api("POST", json=body(run_id)).json()["data"]["state"] == "queued"
        assert api("POST", f"/{run_id}/cancel").json()["data"]["state"] == "cancelled"
    finally:
        risk._check_capacity.release()
    dispatcher = api.client.app.state.copilot_dispatcher
    wait_until(lambda: not dispatcher.pending)
    assert world.calculation.calls == [] and read(api, run_id)["state"] == "cancelled"


def test_cancelling_while_running_keeps_the_late_result_out(api, world):
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    assert world.calculation.reached["capturing"].wait(5)
    assert api("POST", f"/{run_id}/cancel").json()["data"]["state"] == "cancelled"
    world.calculation.release()
    wait_until(lambda: not api.client.app.state.copilot_dispatcher.pending)
    after = read(api, run_id)
    assert after["state"] == "cancelled" and after["result"] is None
    assert api("POST", json=body(str(uuid4()))).status_code == 202, "the slot is free again"


def interrupted(world, run_id, attempts=1):
    """What a worker that died leaves behind, once its lease has run out."""
    record = world.stored(run_id)
    now = runs.utcnow()
    log = jobs.JobJournal(world.table.view(None, ANA), jobs.key(), ANA)
    row, stored = log.read(run_id)
    lost = stored.model_copy(
        update={
            "state": "running",
            "attempts": attempts,
            "lease_until": now - timedelta(seconds=1),
            "execution_deadline": now + timedelta(minutes=1),
            "revision": record["revision"] + 1,
        }
    )
    world.table.rows[run_id] = runs.encode(lost, log.key)


def test_an_interrupted_check_says_so_and_runs_again_only_when_asked(api, world):
    run_id = str(uuid4())
    assert risk._check_capacity.acquire(blocking=False)  # the worker cannot get to it
    try:
        api("POST", json=body(run_id))
        interrupted(world, run_id)
        stopped = read(api, run_id)
        assert (stopped["state"], stopped["error_code"]) == ("interrupted", "execution_expired")
        # The worker leaves it alone; the user is asked.
        dispatcher = api.client.app.state.copilot_dispatcher
        user = SimpleNamespace(id=ANA, access_token=headers()["Authorization"].split()[1])
        dispatched, _ = dispatcher.recover(user, MAIN, jobs.CheckRunRecord)
        assert dispatched == 0 and read(api, run_id)["state"] == "interrupted"
        again = api("POST", f"/{run_id}/resume")
        assert again.status_code == 202 and again.json()["data"]["state"] == "queued"
    finally:
        risk._check_capacity.release()
    world.calculation.release()
    assert settle(api, run_id, "completed")["result"]
    assert len(world.calculation.calls) == 1 and world.stored(run_id)["attempts"] == 2


def test_a_check_interrupted_twice_is_not_run_a_third_time(api, world):
    run_id = str(uuid4())
    with risk._check_capacity:
        api("POST", json=body(run_id))
        interrupted(world, run_id, attempts=2)
        refused = api("POST", f"/{run_id}/resume")
        assert refused.status_code == 409
        assert refused.json()["error"]["code"] == "run_not_resumable"
        assert read(api, run_id)["state"] == "interrupted"


def test_a_stored_check_nobody_picked_up_starts_when_asked_again(api, world, monkeypatch):
    """A server that stopped with the check still queued drops it from memory."""
    dispatcher = api.client.app.state.copilot_dispatcher
    real = dispatcher.submit
    monkeypatch.setattr(dispatcher, "submit", lambda user, id: False)
    run_id = str(uuid4())
    refused = api("POST", json=body(run_id))
    assert refused.status_code == 429 and refused.json()["error"]["details"] == {"saved": True}
    assert read(api, run_id)["state"] == "queued"
    monkeypatch.setattr(dispatcher, "submit", real)
    world.calculation.release()
    assert api("POST", f"/{run_id}/resume").status_code == 202
    settle(api, run_id, "completed")
    assert len(world.calculation.calls) == 1


def test_checks_and_candidate_runs_do_not_see_each_other(api, world, monkeypatch):
    """Same table and same signing key: the signed kind keeps them apart."""
    from backend.tests.test_copilot_candidates import task

    log = jobs.JobJournal(world.table.view(None, ANA), jobs.key(), ANA)
    check, candidate = str(uuid4()), str(uuid4())
    world.calculation.release()
    api("POST", json=body(check))
    settle(api, check, "completed")
    snapshot = log.read(check)[1].snapshot
    log.reserve(
        candidate,
        task().model_copy(update={"expected_portfolio_id": snapshot.portfolio_id}),
        snapshot,
        uuid4(),
    )
    answer = api("GET", f"/{candidate}")
    assert answer.status_code == 409 and answer.json()["error"]["code"] == "untrusted_run"
    assert api("POST", f"/{candidate}/resume").status_code == 404

    def decisions(path):
        url = f"/api/v1/copilot/decision-runs{path}"
        return api.client.get(url, headers=headers(ANA))

    assert decisions(f"/{check}").status_code == 404
    listed = decisions(f"?expected_portfolio_id={MAIN}").json()["data"]
    assert [r["id"] for r in listed["runs"]] == [candidate] and listed["untrusted_records"] == 0
    # Both count towards the one active job an owner may have.
    refused = api("POST", json=body(str(uuid4())))
    assert refused.status_code == 429 and not refused.json()["error"].get("details")


def test_a_stored_kind_cannot_be_changed_without_the_key(api, world):
    world.calculation.release()
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    settle(api, run_id, "completed")
    row = world.table.rows[run_id]
    row["record"] = row["record"].replace('"kind":"risk_check",', "")
    assert api("GET", f"/{run_id}").json()["error"]["code"] == "untrusted_run"


def test_storage_holds_no_token_and_the_answer_no_holdings(api, world):
    world.calculation.release()
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    done = settle(api, run_id, "completed")
    assert headers()["Authorization"][7:40] not in world.table.rows[run_id]["record"]
    assert not {"snapshot", "user_id", "attempts", "lease_until"} & set(done)


def test_looking_for_waiting_checks_is_one_read_however_many_there_are(api, world):
    """The worker looks after every job."""
    world.calculation.release()
    for _ in range(3):
        run_id = str(uuid4())
        wait_until(lambda run_id=run_id: api("POST", json=body(run_id)).status_code == 202)
        settle(api, run_id, "completed")
    wait_until(lambda: not api.client.app.state.copilot_dispatcher.pending)
    log = jobs.JobJournal(world.table.view(None, ANA), jobs.key(), ANA)
    time.sleep(0.2)
    before = world.table.reads
    records, _ = log.recent(MAIN)
    assert len(records) == 3 and world.table.reads - before == 1


def test_a_check_finished_by_newer_code_is_still_a_check(api, world, monkeypatch):
    """Candidates are tied to the code that reserved them; a check is not, so
    a deploy between asking and calculating does not waste it."""
    run_id = str(uuid4())
    with risk._check_capacity:
        api("POST", json=body(run_id))
        monkeypatch.setattr(jobs, "execution_fingerprint", lambda: "newer")
    world.calculation.release()
    settle(api, run_id, "completed")


def test_empty_prices_fail_with_something_to_act_on(api, world, monkeypatch):
    from backend.app.services import market_data

    monkeypatch.setattr(risk, "compute_active_report", REAL_REPORT)
    monkeypatch.setattr(market_data, "get_price_history", lambda *a, **k: pd.DataFrame())
    run_id = str(uuid4())
    api("POST", json=body(run_id))
    assert settle(api, run_id, "failed")["error_code"] == "no_market_data"
