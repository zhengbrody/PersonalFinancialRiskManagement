"""Limit endpoints: who is asked for what, consent, versions, what "watching"
means, and the scheduler's door. The database is a small in-memory stand-in with
PostgREST's row shapes; its real rules are proven in test_risk_limits_postgres.py
and, over HTTP, in test_risk_limits_supabase.py."""

import logging
import threading
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from postgrest.exceptions import APIError as PostgrestError

from backend.app.core.config import reset_settings_cache
from backend.app.services import risk_monitor_job as job
from backend.app.services.risk_monitor_store import monitor_token

BOOK = "55555555-5555-4555-8555-555555555555"
THEIRS = "77777777-7777-4777-8777-777777777777"
LIMIT = "88888888-8888-4888-8888-888888888888"
ACCOUNT = "11111111-1111-4111-8111-111111111111"
ME = "user-abc-123"
URL = f"/api/v1/risk/limits/{BOOK}"
AGREED = {
    "confirmed": True, "version": 0, "shock_pct": -0.1, "max_loss_usd": 1800,
    "currency": "USD", "scope": "whole_account", "frequency": "each_close",
}  # fmt: skip
NOW = datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)  # Wednesday noon in New York


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOW


def db_error(code):
    return PostgrestError({"code": code, "message": "AAA row", "details": None, "hint": None})


class Tables:
    """Rows by table. Updates and deletes return the rows they touched, a missing
    table is PGRST205 and a second limit for one portfolio 23505."""

    def __init__(self):
        self.tokens, self.writes, self.missing, self.fail = [], [], set(), None
        self.rows = {
            "portfolios": [
                {"id": BOOK, "user_id": ME, "comparison_revision": ACCOUNT},
                {"id": THEIRS, "user_id": "someone-else", "comparison_revision": ACCOUNT},
            ],
            "risk_limits": [],
            "risk_limit_checks": [],
            "risk_monitor_heartbeat": [],
            "risk_alert_states": [],
        }

    def table(self, name):
        return _Query(self, name)

    def watch(self, **over):
        at = "2026-12-01T12:00:00+00:00"
        row = {
            "id": LIMIT, "user_id": ME, "portfolio_id": BOOK, "shock_pct": -0.1,
            "max_loss_usd": 1800.0, "currency": "USD", "scope": "whole_account",
            "frequency": "each_close", "status": "active", "version": 1, "consented_at": at,
            "updated_at": at, "claimed_until": None, **over,
        }  # fmt: skip
        self.rows["risk_limits"] = [row]

    def checked(self, number, state="over", loss=2000.0, **over):
        row = {
            "id": f"0000000{number}-0000-4000-8000-000000000000", "limit_id": LIMIT, "user_id": ME,
            "number": number, "rule_version": 1, "account_version": ACCOUNT,
            "method_version": "account-value-v2", "session": "2026-12-15", "state": state,
            "loss_usd": loss, "limit_usd": 1800.0, "shock_pct": -0.1, "reason": None,
            "blocked_by": [], "change": "went_over", "is_notice": True, "account_saved": False,
            "checked_at": "2026-12-15T22:30:00.123456+00:00", **over,
        }  # fmt: skip
        self.rows["risk_limit_checks"].append(row)
        return row["id"]

    def reported(self, session="2026-12-15"):
        self.rows["risk_monitor_heartbeat"] = [
            {"session": session, "reported_at": f"{session}T22:31:00+00:00"}
        ]


class _Query:
    def __init__(self, db, name):
        self.db, self.name, self.verb, self.values = db, name, "select", None
        self.filters, self.sort, self.most = {}, None, None

    def select(self, _):
        return self

    def _write(self, verb, values=None):
        self.verb, self.values = verb, values
        return self

    def insert(self, values):
        return self._write("insert", values)

    def upsert(self, values, on_conflict):
        return self._write("insert", values)

    def update(self, values):
        return self._write("update", values)

    def delete(self):
        return self._write("delete")

    def eq(self, key, value):
        self.filters[key] = value
        return self

    def order(self, key, desc=False):
        self.sort = (key, desc)
        return self

    def limit(self, most):
        self.most = most
        return self

    def execute(self):
        db = self.db
        if self.name in db.missing:
            raise db_error("PGRST205")
        if db.fail:
            raise db.fail
        rows = db.rows[self.name]
        if self.verb != "select":
            db.writes.append((self.verb, self.name, self.values, dict(self.filters)))
        if self.verb == "insert":
            if self.name == "risk_limits":
                if rows:
                    raise db_error("23505")
                db.watch(**self.values)
                return SimpleNamespace(data=db.rows["risk_limits"])
            rows.append(dict(self.values))
            return SimpleNamespace(data=[self.values])
        found = [r for r in rows if all(r[k] == v for k, v in self.filters.items())]
        if self.verb == "delete":
            db.rows[self.name] = [r for r in rows if r not in found]
            db.rows["risk_limit_checks"] = []
        if self.verb == "update":
            for r in found:
                r["version"] += any(r.get(k) != v for k, v in self.values.items() if k != "status")
                r.update(self.values)
        if self.sort:
            found = sorted(found, key=lambda r: r[self.sort[0]], reverse=self.sort[1])
        return SimpleNamespace(data=[dict(r) for r in found[: self.most]])


@pytest.fixture
def db(monkeypatch):
    tables = Tables()

    # The real client factory is replaced, so the store's own token handling runs.
    def connect(access_token=None):
        tables.tokens.append(access_token)
        return tables

    monkeypatch.setattr("libs.auth.client.get_supabase", connect)
    monkeypatch.setattr("backend.app.api.v1.risk_limits.datetime", Clock)
    return tables


@pytest.fixture
def switch(monkeypatch, test_client, jwt_secret):
    def flip(on):
        monkeypatch.setenv("MINDMARKET_RISK_MONITOR_ENABLED", "true" if on else "false")
        reset_settings_cache()

    flip(True)
    yield flip
    reset_settings_cache()


@pytest.fixture
def auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


@pytest.fixture
def call(test_client, auth, switch):
    def send(method, path="", expect=200, url=URL, **kwargs):
        response = test_client.request(method, url + path, headers=auth, **kwargs)
        assert response.status_code == expect, response.text
        body = response.json()
        return body["data"] if expect == 200 else body["error"]

    return send


# ── who ────────────────────────────────────────────────────────────

CALLS = [
    ("GET", ""), ("PUT", ""), ("POST", "/pause"), ("POST", "/resume"), ("DELETE", ""),
    ("POST", f"/notices/{LIMIT}/read"),
]  # fmt: skip


@pytest.mark.parametrize("method,path", CALLS)
def test_every_call_needs_a_signed_in_user(test_client, db, switch, method, path):
    for headers in ({}, {"Authorization": f"Bearer {monitor_token(datetime.now(timezone.utc))}"}):
        response = test_client.request(method, URL + path, json=AGREED, headers=headers)
        # The job's own token is a database identity, not a user of this API.
        assert response.status_code == 401
    assert db.tokens == []


@pytest.mark.parametrize("method,path", CALLS)
def test_someone_elses_portfolio_does_not_exist(db, call, method, path):
    other = f"/api/v1/risk/limits/{THEIRS}"
    error = call(method, path, 404, other, json=AGREED if method == "PUT" else None)
    assert error["code"] == "not_found"
    assert db.writes == []


def test_the_database_is_asked_with_the_callers_own_token(db, call, auth):
    db.watch()
    db.checked(1)
    call("GET")
    assert set(db.tokens) == {auth["Authorization"].removeprefix("Bearer ")}


# ── agreeing and changing ──────────────────────────────────────────


def test_nothing_is_saved_without_a_clear_yes(db, call):
    assert call("PUT", json={**AGREED, "confirmed": False}, expect=422)["code"] == (
        "confirmation_required"
    )
    for missing in AGREED:
        body = {k: v for k, v in AGREED.items() if k != missing}
        call("PUT", json=body, expect=422)
    for bad in (
        {"confirmed": "true"}, {"confirmed": 1}, {"shock_pct": 0.1}, {"shock_pct": -0.96},
        {"shock_pct": -0.10005}, {"max_loss_usd": 0}, {"max_loss_usd": 10.001},
        {"max_loss_usd": "1800"}, {"currency": "EUR"}, {"scope": "stocks"},
        {"frequency": "hourly"}, {"version": -1}, {"email": "a@b.test"},
    ):  # fmt: skip
        call("PUT", json={**AGREED, **bad}, expect=422)
    assert db.writes == []


def test_agreeing_stores_exactly_what_was_agreed(db, call):
    data = call("PUT", json=AGREED)
    rule = {k: v for k, v in AGREED.items() if k not in ("confirmed", "version")}
    assert db.writes == [("insert", "risk_limits", {"portfolio_id": BOOK, **rule}, {})]
    assert data["limit"]["max_loss_usd"] == 1800 and data["limit"]["version"] == 1
    assert data["last_check"] is None and data["history"] == []


def test_an_edit_names_the_version_it_changes(db, call):
    db.watch(version=3)
    edit = {**AGREED, "version": 3, "max_loss_usd": 1900}
    assert call("PUT", json=edit)["limit"]["version"] == 4
    (write,) = db.writes
    assert write[2] == {"shock_pct": -0.1, "max_loss_usd": 1900}
    assert write[3] == {"portfolio_id": BOOK, "user_id": ME, "version": 3}
    # The answer was lost and the same request comes again: it is already so.
    assert call("PUT", json=edit)["limit"]["version"] == 4


@pytest.mark.parametrize("version", [0, 2, 9])
def test_a_limit_changed_elsewhere_is_not_overwritten(db, call, version):
    db.watch(version=3)
    error = call("PUT", json={**AGREED, "version": version, "max_loss_usd": 1900}, expect=409)
    assert error["code"] == "limit_changed"
    assert db.rows["risk_limits"][0]["max_loss_usd"] == 1800


def test_editing_a_paused_limit_keeps_it_paused(db, call):
    db.watch(status="paused")
    data = call("PUT", json={**AGREED, "version": 1, "max_loss_usd": 1900})
    assert (data["limit"]["status"], data["not_watching"]) == ("paused", "paused")


def test_pause_resume_and_delete(db, call):
    for path in ("/pause", "/resume"):
        assert call("POST", path, expect=404)["code"] == "not_found"
    db.watch()
    db.reported()
    db.checked(1)
    data = call("POST", "/pause")
    assert (data["limit"]["status"], data["watching"]) == ("paused", False)
    assert data["limit"]["version"] == 1
    assert call("POST", "/resume")["watching"] is True
    gone = call("DELETE")
    assert (gone["limit"], gone["not_watching"], gone["history"]) == (None, "no_limit", [])
    assert call("DELETE")["limit"] is None  # asking twice is fine


# ── what is shown ──────────────────────────────────────────────────


def test_the_status_says_what_was_found_and_how_far_off_it_is(db, call):
    db.watch()
    db.reported()
    db.checked(
        1, session="2026-12-14", state="ok", loss=1700.25, change="first_check", is_notice=False
    )
    db.checked(2)
    data = call("GET")
    assert data["watching"] is True and data["message"] is None
    assert data["job_reported_at"].startswith("2026-12-15T22:31")
    assert (data["last_check"]["state"], data["last_check"]["remaining_usd"]) == ("over", -200)
    assert [c["session"] for c in data["history"]] == ["2026-12-15", "2026-12-14"]
    assert data["history"][1]["remaining_usd"] == 99.75
    assert data["last_check"]["account_saved"] is False
    assert [c["id"] for c in data["unread"]] == [data["last_check"]["id"]]
    assert data["account_saved_since"] is False
    assert "claimed_until" not in str(data) and "user_id" not in str(data)


def test_unknown_has_a_reason_and_no_amount(db, call):
    db.watch()
    db.reported()
    db.checked(1, "unknown", None, change="not_enough_data", reason="no_price", blocked_by=["BBB"])
    check = call("GET")["last_check"]
    assert check["loss_usd"] is None and check["remaining_usd"] is None
    assert check["message"] == "No price was found for BBB."


def test_a_check_of_the_old_limit_is_history_not_the_current_state(db, call):
    db.watch(version=2, max_loss_usd=2500.0)
    db.reported()
    db.checked(1)
    data = call("GET")
    assert data["last_check"] is None and len(data["history"]) == 1
    assert data["history"][0]["limit_usd"] == 1800


def test_a_portfolio_saved_after_the_check_says_so(db, call):
    db.watch()
    db.checked(1, account_version="99999999-9999-4999-8999-999999999999")
    assert call("GET")["account_saved_since"] is True


def test_watching_needs_a_job_that_reported_since_the_last_close(db, call, switch):
    db.watch()
    db.checked(1)
    data = call("GET")
    assert (data["watching"], data["not_watching"]) == (False, "job_not_reporting")
    assert data["job_reported_at"] is None and data["message"]
    db.reported("2026-12-11")
    assert call("GET")["not_watching"] == "job_not_reporting"
    db.reported("2026-12-15")
    assert call("GET")["watching"] is True
    switch(False)
    off = call("GET")
    assert (off["watching"], off["not_watching"], off["limit"]["version"]) == (False, "off", 1)


def test_a_notice_is_read_once_and_only_its_own(db, call):
    db.watch()
    first, second = db.checked(1), db.checked(2, change="over_again")
    quiet = db.checked(3, change="still_over", is_notice=False)
    assert [c["id"] for c in call("GET")["unread"]] == [second, first]
    assert [c["id"] for c in call("POST", f"/notices/{second}/read")["unread"]] == [first]
    assert db.rows["risk_alert_states"][0]["alert_key"] == f"risk_limit:{second}"
    call("POST", f"/notices/{quiet}/read", expect=404)
    call("POST", f"/notices/{LIMIT}/read", expect=404)
    assert len(db.rows["risk_alert_states"]) == 1


# ── switched off, not installed, broken ────────────────────────────


def test_switched_off_nobody_can_agree_but_everyone_can_stop(db, call, switch):
    db.watch()
    switch(False)
    assert call("PUT", json=AGREED, expect=503)["code"] == "service_unavailable"
    call("POST", "/resume", expect=503)
    assert db.writes == []
    assert call("POST", "/pause")["limit"]["status"] == "paused"
    assert call("DELETE")["limit"] is None


@pytest.mark.parametrize("method,path", CALLS)
def test_without_the_migration_it_is_unavailable_not_broken(db, call, method, path):
    db.missing = {"risk_limits", "risk_limit_checks", "risk_monitor_heartbeat"}
    error = call(method, path, 503, json=AGREED if method == "PUT" else None)
    assert error["code"] == "service_unavailable"


def test_a_failure_repeats_nothing_from_the_database(db, call, caplog):
    db.fail = db_error("57014")
    with caplog.at_level(logging.DEBUG):
        error = call("GET", expect=500)
    assert "AAA" not in str(error) and "AAA" not in caplog.text
    assert "risk_limits.failed err=APIError" in caplog.text


# ── the scheduler ──────────────────────────────────────────────────

RUN = "/api/v1/risk/limits/run"


@pytest.fixture
def token(monkeypatch, switch):
    monkeypatch.setenv("RISK_MONITOR_CRON_TOKEN", "correct-horse")
    reset_settings_cache()
    return {"X-Risk-Monitor-Token": "correct-horse"}


def run_status(client, headers):
    response = client.post(RUN, headers=headers)
    return response.status_code, (response.json()["data"] or {}).get("status")


def finish_pass():
    for thread in threading.enumerate():
        if thread.name == "risk-monitor":
            thread.join(5)
    assert not job._running.locked()


def test_the_door_is_shut_without_the_right_token(test_client, db, switch, auth, monkeypatch):
    monkeypatch.setattr(job, "MonitorDatabase", lambda: pytest.fail("ran"))
    monkeypatch.delenv("RISK_MONITOR_CRON_TOKEN", raising=False)
    reset_settings_cache()
    for headers in ({}, {"X-Risk-Monitor-Token": ""}, {"X-Risk-Monitor-Token": "x"}):
        assert run_status(test_client, headers)[0] == 503
    monkeypatch.setenv("RISK_MONITOR_CRON_TOKEN", "correct-horse")
    reset_settings_cache()
    for headers in ({}, auth, {"X-Risk-Monitor-Token": "correct-hors"}):
        assert run_status(test_client, headers)[0] == 401
    assert test_client.post(RUN, headers={"X-Risk-Monitor-Token": "é".encode()}).status_code == 401


def test_one_pass_at_a_time_and_an_answer_at_once(test_client, token, monkeypatch):
    begin, release = threading.Event(), threading.Event()

    def slow(_database):
        begin.set()
        assert release.wait(10)
        return {"reported": 1}

    monkeypatch.setattr(job, "MonitorDatabase", lambda: None)
    monkeypatch.setattr(job, "run_once", slow)
    try:
        assert run_status(test_client, token) == (200, "started")
        assert begin.wait(5)
        assert run_status(test_client, token) == (200, "busy")
    finally:
        release.set()
    finish_pass()
    assert run_status(test_client, token) == (200, "started")
    finish_pass()


def test_a_failed_pass_frees_the_way_and_is_reported(test_client, token, monkeypatch, caplog):
    def broken():
        raise ConnectionError("https://secret.example")

    monkeypatch.setattr(job, "MonitorDatabase", broken)
    for _ in range(2):
        assert run_status(test_client, token) == (200, "started")
        finish_pass()
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert [r.getMessage() for r in errors] == ["risk_monitor.pass_failed err=ConnectionError"] * 2


def test_switched_off_the_scheduler_is_told(test_client, token, switch, monkeypatch):
    monkeypatch.setattr(job, "MonitorDatabase", lambda: pytest.fail("ran"))
    switch(False)
    assert run_status(test_client, token) == (200, "off")


# ── the job's identity ─────────────────────────────────────────────


def test_the_jobs_token_names_its_role_and_nothing_else(jwt_secret):
    import jwt

    now = datetime.now(timezone.utc)
    claims = jwt.decode(monitor_token(now), jwt_secret, algorithms=["HS256"])
    assert set(claims) == {"role", "iat", "exp"}
    assert claims["role"] == "risk_monitor"
    # Long enough for a pass, whatever it meets on the way; useless soon after.
    assert job.PASS_SECONDS * 1.5 <= claims["exp"] - claims["iat"] <= 900


def test_the_job_signs_in_as_its_role_and_calls_only_its_three_functions(monkeypatch, jwt_secret):
    import jwt

    from backend.app.services.risk_monitor_store import MonitorDatabase

    asked = []

    def connect(access_token=None):
        claims = jwt.decode(access_token, jwt_secret, algorithms=["HS256"])

        def rpc(name, params):
            asked.append((claims["role"], name))
            return SimpleNamespace(execute=lambda: SimpleNamespace(data=[]))

        return SimpleNamespace(rpc=rpc)  # a table() call would fail here

    monkeypatch.setattr("libs.auth.client.get_supabase", connect)
    monkeypatch.setattr(
        "libs.auth.admin_client.get_supabase_admin", lambda: pytest.fail("used the service key")
    )
    job.run_once(MonitorDatabase(), lambda _: {}, NOW)
    assert asked == [
        ("risk_monitor", "risk_monitor_claim"),
        ("risk_monitor", "risk_monitor_report"),
    ]
