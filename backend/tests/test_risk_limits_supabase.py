"""Watched limits through a real local Supabase: GoTrue sign-in, PostgREST with a
real role switch, the API and the job as processes of their own, made-up prices.
Opt-in: started by scripts/run_risk_limits_acceptance.py, which owns the project."""

import json
import os
import re
import subprocess
import sys
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
import requests

from scripts import run_risk_limits_acceptance as acceptance
from scripts.run_risk_limits_acceptance import API_PORT, demo

pytestmark = pytest.mark.skipif(
    not os.environ.get("MINDMARKET_TEST_RISK_LIMITS_STACK"),
    reason="Local Supabase acceptance not requested",
)

API = f"http://127.0.0.1:{API_PORT}"
AGREED = {
    "confirmed": True, "version": 0, "shock_pct": -0.1, "max_loss_usd": 1800,
    "currency": "USD", "scope": "whole_account", "frequency": "each_close",
}  # fmt: skip


@pytest.fixture(scope="module")
def stack(tmp_path_factory):
    acceptance.use_own_project()
    status = demo.local.command(
        ["supabase", "status", "--workdir", str(demo.STATE), "--output", "json"], timeout=30
    )
    keys = json.loads(status[status.index("{") :])
    assert keys["API_URL"] == "http://127.0.0.1:8341"
    published = demo.local.command(["docker", "port", f"supabase_kong_{demo.PROJECT}"])
    assert "0.0.0.0" not in published and "[::]" not in published
    env = {**demo.api_env(keys), "MINDMARKET_RISK_MONITOR_ENABLED": "true"}
    work = tmp_path_factory.mktemp("processes")
    with (work / "api.log").open("w") as log:
        api = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "scripts.local_demo.server:app"]
            + ["--host", "127.0.0.1", "--port", str(API_PORT)],
            cwd=work, env={**env, "RISK_MONITOR_CRON_TOKEN": "local-cron-token"},
            stdout=log, stderr=log,
        )  # fmt: skip
    try:
        demo.wait_for(f"{API}/api/v1/health", api, 60)
        yield SimpleNamespace(keys=keys, env=env, work=work, sql=demo.sql)
    finally:
        api.terminate()
        api.wait(15)


@pytest.fixture
def people(stack):
    """Two accounts made by Auth itself, signed in with their passwords."""
    admin = {"apikey": stack.keys["SERVICE_ROLE_KEY"]}
    admin["Authorization"] = f"Bearer {stack.keys['SERVICE_ROLE_KEY']}"
    made = []
    for _ in range(2):
        login = {"email": f"{uuid4().hex}@mindmarket.test", "password": demo.PASSWORD}
        user = requests.post(
            f"{stack.keys['API_URL']}/auth/v1/admin/users",
            headers=admin, json={**login, "email_confirm": True}, timeout=15,
        ).json()["id"]  # fmt: skip
        token = requests.post(
            f"{stack.keys['API_URL']}/auth/v1/token?grant_type=password",
            headers={"apikey": stack.keys["ANON_KEY"]}, json=login, timeout=15,
        ).json()["access_token"]  # fmt: skip
        made.append(SimpleNamespace(id=user, token=token))
    yield made
    for person in made:
        requests.delete(
            f"{stack.keys['API_URL']}/auth/v1/admin/users/{person.id}", headers=admin, timeout=15
        )


def api(person, method, path, expect=200, **kwargs):
    headers = {"Authorization": f"Bearer {person.token}"} if person else {}
    response = requests.request(method, API + path, headers=headers, timeout=60, **kwargs)
    assert response.status_code == expect, response.text
    return response.json()["data"]


def rest(stack, token, method, path, **kwargs):
    """Straight to PostgREST, past the API."""
    headers = {"apikey": stack.keys["ANON_KEY"], "Authorization": f"Bearer {token}"}
    url = f"{stack.keys['API_URL']}/rest/v1/{path}"
    return requests.request(method, url, headers=headers, timeout=15, **kwargs)


def portfolio(person, name, selected=False):
    """AAA 100 x $100, BBB 100 x $60, CCC 100 x $40: a 10% fall costs $2,000."""
    holdings = {t: {"shares": 100, "avg_cost": 50} for t in ("AAA", "BBB", "CCC")}
    body = {"name": name, "holdings": holdings, "cash_balance": 5000, "is_default": selected}
    return api(person, "POST", "/api/v1/portfolios", json=body)["id"]


def run_job(stack, expect=0, **env):
    """The command, in a process that has no user's token."""
    # Prices are cached on disk where it runs: another market, another place.
    place = stack.work / ("-".join(env.values()) or "usual")
    place.mkdir(exist_ok=True)
    done = subprocess.run(
        [sys.executable, "-m", "scripts.local_demo.watch", "--once"],
        cwd=place, env={**stack.env, **env}, capture_output=True, text=True, timeout=120,
    )  # fmt: skip
    assert done.returncode == expect, done.stdout + done.stderr[-2000:]
    return json.loads(done.stdout)


def job_token(stack):
    """What the job signs in with, made by its own code under the job's settings."""
    code = (
        "from datetime import datetime, timezone;"
        "from backend.app.services.risk_monitor_store import monitor_token;"
        "print(monitor_token(datetime.now(timezone.utc)))"
    )
    return subprocess.run(
        [sys.executable, "-c", code], env=stack.env, capture_output=True, text=True, check=True
    ).stdout.strip()


def test_one_limit_from_consent_to_revocation(stack, people):
    me, other = people
    selected = portfolio(me, "Selected", selected=True)
    book = portfolio(me, "Watched")
    url = f"/api/v1/risk/limits/{book}"
    edits = iter((90, 30, 95))

    def save_shares(aaa):
        mine = api(me, "GET", "/api/v1/portfolios/me")["portfolios"]
        holdings = next(p for p in mine if p["id"] == book)["holdings"]
        holdings["AAA"]["shares"] = aaa
        api(me, "PATCH", f"/api/v1/portfolios/{book}", json={"holdings": holdings})

    def told():
        return [(c["state"], c["change"]) for c in reversed(api(me, "GET", url)["unread"])]

    assert api(me, "GET", url)["not_watching"] == "no_limit"
    assert run_job(stack) == {"status": "done", "reported": 1}  # nobody agreed to anything
    data = api(me, "PUT", url, json=AGREED)
    assert data["watching"] is True and data["last_check"] is None

    # Over, and told once however often the job runs.
    first = run_job(stack)
    assert (first["published"], first["notices"]) == (1, 1)
    again = run_job(stack)
    assert "published" not in again and again["status"] == "done"
    data = api(me, "GET", url)
    assert data["watching"] is True
    assert (data["last_check"]["state"], data["last_check"]["loss_usd"]) == ("over", 2000)
    assert told() == [("over", "first_check")]

    # BBB has no recent close. Not a recovery, and it says who is behind.
    save_shares(next(edits))
    run_job(stack, MM_DEMO_BEHIND="BBB=4")
    check = api(me, "GET", url)["last_check"]
    assert (check["state"], check["loss_usd"], check["blocked_by"]) == ("unknown", None, ["BBB"])
    # Its close arrives: still over, as before the gap. Nothing new to tell.
    run_job(stack)
    assert api(me, "GET", url)["last_check"]["change"] == "still_over"
    assert told() == [("over", "first_check"), ("unknown", "not_enough_data")]

    # Less than the limit, then more again.
    save_shares(next(edits))
    run_job(stack)
    lower = api(me, "GET", url)["last_check"]
    # They sold; prices did not move. The result says which.
    assert (lower["loss_usd"], lower["account_saved"]) == (1300, True)
    save_shares(next(edits))
    run_job(stack)
    assert told()[2:] == [("ok", "back_under"), ("over", "over_again")]

    # Reading one leaves the others.
    newest = api(me, "GET", url)["unread"][0]["id"]
    api(me, "POST", f"{url}/notices/{newest}/read")
    assert len(told()) == 3

    # Nobody else sees any of it, through the API or past it.
    api(other, "GET", url, expect=404)
    for table in ("risk_limits", "risk_limit_checks"):
        assert rest(stack, other.token, "GET", table).json() == []
        assert len(rest(stack, me.token, "GET", table).json()) >= 1
    # The user's selection never moved.
    books = api(me, "GET", "/api/v1/portfolios/me")["portfolios"]
    assert [p["id"] for p in books if p["is_default"]] == [selected]

    # Revoked: no checks, no marks, and no later result.
    api(me, "DELETE", url)
    save_shares(500)
    assert run_job(stack) == {"status": "done", "reported": 1}
    counts = "select (select count(*) from risk_limits), (select count(*) from risk_limit_checks),"
    counts += " (select count(*) from risk_alert_states);"
    assert stack.sql(counts) == "0|0|0"
    assert api(me, "GET", url)["history"] == []


def test_revoked_or_edited_between_taking_and_storing(stack, people):
    me, _ = people
    book = portfolio(me, "Watched")
    url = f"/api/v1/risk/limits/{book}"
    token = job_token(stack)

    def rpc(name, **params):
        response = rest(stack, token, "POST", f"rpc/{name}", json=params)
        assert response.status_code in (200, 204), response.text
        return response.json() if response.content else None

    def take():
        (row,) = rpc(
            "risk_monitor_claim",
            p_session="2026-12-15",
            p_method="m1",
            p_started_at=None,
            p_batch=5,
        )
        return row

    def store(row):
        return rpc(
            "risk_monitor_publish", p_limit_id=row["limit_id"], p_rule_version=row["rule_version"],
            p_account_version=row["account_version"], p_previous_number=0, p_session="2026-12-15",
            p_method="m1", p_state="over", p_loss_usd="2000", p_reason=None, p_blocked_by=[],
            p_change="first_check", p_is_notice=True,
        )  # fmt: skip

    api(me, "PUT", url, json=AGREED)
    row = take()
    api(me, "PUT", url, json={**AGREED, "version": 1, "max_loss_usd": 1900})
    assert store(row) == "rule_changed"
    row = take()
    api(me, "POST", f"{url}/pause")
    assert store(row) == "paused"
    api(me, "POST", f"{url}/resume")
    row = take()
    api(me, "PATCH", f"/api/v1/portfolios/{book}", json={"cash_balance": 1})
    assert store(row) == "account_changed"
    stack.sql("update risk_limits set claimed_until = null;")
    row = take()
    api(me, "DELETE", url)
    assert store(row) == "revoked"
    assert stack.sql("select count(*) from risk_limit_checks;") == "0"


def test_only_the_jobs_token_can_do_the_jobs_work(stack, people):
    me, _ = people
    book = portfolio(me, "Watched")
    api(me, "PUT", f"/api/v1/risk/limits/{book}", json=AGREED)
    calls = {
        "risk_monitor_claim": {
            "p_session": "2026-12-15", "p_method": "m1", "p_started_at": None, "p_batch": 5,
        },
        "risk_monitor_report": {"p_session": "2026-12-15"},
    }  # fmt: skip
    for token in (me.token, stack.keys["ANON_KEY"], stack.keys["SERVICE_ROLE_KEY"]):
        for name, params in calls.items():
            refused = rest(stack, token, "POST", f"rpc/{name}", json=params)
            assert refused.status_code in (401, 403), (name, refused.status_code)
            assert refused.json()["code"] == "42501"
    # And it can do nothing else: no table, no other function, no account, no API.
    token = job_token(stack)
    for table in (
        "portfolios",
        "risk_limits",
        "risk_limit_checks",
        "risk_alert_states",
        "profiles",
    ):
        refused = rest(stack, token, "GET", table)
        assert refused.status_code in (401, 403) and refused.json()["code"] == "42501", table
    other = rest(stack, token, "POST", "rpc/activate_portfolio", json={"p_id": book})
    assert other.status_code in (401, 403)
    account = requests.get(
        f"{stack.keys['API_URL']}/auth/v1/user",
        headers={"apikey": stack.keys["ANON_KEY"], "Authorization": f"Bearer {token}"}, timeout=15,
    )  # fmt: skip
    assert account.status_code in (401, 403)
    response = requests.get(
        f"{API}/api/v1/portfolios/me", headers={"Authorization": f"Bearer {token}"}, timeout=15
    )
    assert response.status_code == 401


def test_the_owner_cannot_get_past_the_api_either(stack, people):
    me, other = people
    book, theirs = portfolio(me, "Mine"), portfolio(other, "Theirs")
    rule = {"shock_pct": -0.1, "max_loss_usd": 1800}
    for body in (
        {**rule, "portfolio_id": theirs},
        {**rule, "portfolio_id": book, "version": 5},
        {**rule, "portfolio_id": book, "user_id": other.id},
        {**rule, "portfolio_id": book, "max_loss_usd": 0},
    ):
        assert rest(stack, me.token, "POST", "risk_limits", json=body).status_code in (400, 403)
    created = rest(stack, me.token, "POST", "risk_limits", json={**rule, "portfolio_id": book})
    assert created.status_code == 201
    path = f"risk_limits?portfolio_id=eq.{book}"
    assert rest(stack, me.token, "PATCH", path, json={"version": 9}).status_code == 403
    assert rest(stack, other.token, "DELETE", path).status_code == 204
    assert stack.sql("select count(*) from risk_limits;") == "1"


def test_deleting_an_account_through_auth_removes_everything(stack, people):
    me, _ = people
    book = portfolio(me, "Watched")
    url = f"/api/v1/risk/limits/{book}"
    api(me, "PUT", url, json=AGREED)
    run_job(stack)
    notice = api(me, "GET", url)["unread"][0]["id"]
    api(me, "POST", f"{url}/notices/{notice}/read")
    gone = requests.delete(
        f"{stack.keys['API_URL']}/auth/v1/admin/users/{me.id}",
        headers={
            "apikey": stack.keys["SERVICE_ROLE_KEY"],
            "Authorization": f"Bearer {stack.keys['SERVICE_ROLE_KEY']}",
        },
        timeout=15,
    )
    assert gone.status_code == 200, gone.text
    left = " + ".join(
        f"(select count(*) from {t})"
        for t in ("risk_limits", "risk_limit_checks", "risk_alert_states")
    )
    assert stack.sql(f"select {left};") == "0"


def test_the_scheduler_starts_the_same_job(stack, people):
    me, _ = people
    book = portfolio(me, "Watched")
    url = f"/api/v1/risk/limits/{book}"
    api(me, "PUT", url, json=AGREED)
    run = f"{API}/api/v1/risk/limits/run"
    for headers in ({}, {"Authorization": f"Bearer {me.token}"}):
        assert requests.post(run, headers=headers, timeout=15).status_code == 401
    started = requests.post(run, headers={"X-Risk-Monitor-Token": "local-cron-token"}, timeout=15)
    assert started.json()["data"] == {"status": "started"}
    for _ in range(60):
        if api(me, "GET", url)["last_check"]:
            break
        time.sleep(0.5)
    assert api(me, "GET", url)["last_check"]["state"] == "over"
    log = re.sub(r"\x1b\[\d*m", "", (stack.work / "api.log").read_text())
    (line,) = [text for text in log.splitlines() if "risk_monitor.pass" in text]
    assert "published=1" in line and "status=done" in line
    for private in ("AAA", book, me.id, me.token, "2000"):
        assert private not in line


def test_rolling_back_and_applying_again_as_the_projects_own_role(stack):
    from backend.tests.test_risk_limits_postgres import MIGRATION, rollback_script

    # Not a superuser here, unlike in the plain PostgreSQL suite.
    assert stack.sql("select rolsuper from pg_roles where rolname = current_user;") == "f"
    stack.sql("begin; " + rollback_script() + " commit;")
    assert stack.sql("select count(*) from pg_roles where rolname = 'risk_monitor';") == "0"
    stack.sql("begin; " + MIGRATION.read_text() + " commit;")
    stack.sql("notify pgrst, 'reload schema';")
    assert stack.sql("select count(*) from risk_limits;") == "0"


def test_without_the_migration_the_api_says_unavailable(stack, people):
    from backend.tests.test_risk_limits_postgres import MIGRATION, rollback_script

    me, _ = people
    book = portfolio(me, "Watched")
    url = f"/api/v1/risk/limits/{book}"
    try:
        stack.sql("begin; " + rollback_script() + " commit; notify pgrst, 'reload schema';")
        time.sleep(2)
        api(me, "GET", url, expect=503)
        api(me, "PUT", url, expect=503, json=AGREED)
        assert run_job(stack, expect=1)["status"] == "failed"
        # Everything else goes on as before.
        assert len(api(me, "GET", "/api/v1/portfolios/me")["portfolios"]) == 1
    finally:
        stack.sql(MIGRATION.read_text() + " notify pgrst, 'reload schema';")


def test_nothing_tried_to_reach_the_internet(stack):
    log = demo.STATE / "blocked-hosts.log"
    assert not log.exists() or log.read_text() == ""
