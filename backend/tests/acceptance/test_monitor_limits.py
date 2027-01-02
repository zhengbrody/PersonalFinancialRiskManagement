"""A limit the user asks to have watched.

Written from ``docs/risk-monitor-2027-01.md`` alone, before the feature existed.
That document names no fields, so how the routes are called is in ``Limits``
below and nowhere else.

Most of it needs a real database (see ``monitor_postgres``) and is skipped
without one. A skip here means it was not checked.

The account is $25,000: $20,000 of stock and $5,000 of cash. A fall of a tenth
costs $2,000, which is over a limit of $1,800.
"""

from __future__ import annotations

import os
import re
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest
from postgrest.exceptions import APIError

from backend.app.services import risk_monitor_job
from backend.tests.acceptance import edges
from backend.tests.acceptance.conftest import PUT, STOCKS, data
from backend.tests.acceptance.edges import Clock
from backend.tests.acceptance.monitor_edges import Feed, Gate
from backend.tests.acceptance.monitor_postgres import MIGRATIONS, open_hosted

TRIGGER_SECRET = "acceptance-trigger-" + "y" * 32
real_database = pytest.mark.skipif(
    not os.environ.get("MINDMARKET_TEST_PG_SOCKET"), reason="Disposable PostgreSQL not requested"
)


class Limits:
    """The watched limit of one portfolio, over HTTP."""

    PATH, RUN, HEADER = "/risk/limits/{portfolio_id}", "/risk/limits/run", "X-Risk-Monitor-Token"

    def __init__(self, world) -> None:
        self.world, self.http = world, world.http

    def url(self, pid=None) -> str:
        return self.PATH.format(portfolio_id=pid or self.world.pid)

    def put(self, limit=1800.0, pid=None, user=None, **over):
        seen = self.get(pid=pid, user=user)
        current = data(seen)["limit"] if seen.status_code == 200 else None
        body = {
            "version": current["version"] if current else 0,
            "shock_pct": -0.10,
            "max_loss_usd": limit,
            "currency": "USD",
            "scope": "whole_account",
            "frequency": "each_close",
            "confirmed": True,
            **over,
        }
        body = {k: v for k, v in body.items() if v is not None}
        return self.world.call("PUT", self.url(pid), json=body, user=user)

    def get(self, pid=None, user=None):
        return self.world.call("GET", self.url(pid), user=user)

    def stop(self, pid=None, user=None):
        return self.world.call("DELETE", self.url(pid), user=user)

    def trigger(self, secret: str | None = TRIGGER_SECRET):
        headers = {} if secret is None else {self.HEADER: secret}
        return self.http.post(f"/api/v1{self.RUN}", headers=headers)

    # What the tests ask, in their own words.

    def confirm(self, limit=1800.0, **kw) -> None:
        answer = self.put(limit, **kw)
        assert answer.status_code in (200, 201), f"{answer.status_code}: {answer.text[:300]}"

    def check(self) -> None:
        """One run of the job, finished. The route answers before it is."""
        for _ in range(3):  # "busy": another test thread's run is still going
            answer = self.trigger()
            assert answer.status_code == 200, f"{answer.status_code}: {answer.text[:300]}"
            with risk_monitor_job._running:
                pass
            if data(answer)["status"] == "started":
                return
        raise AssertionError("the job never started")

    def rule(self, **kw):
        return data(self.get(**kw))["limit"]

    def watching(self) -> bool:
        return data(self.get())["watching"]

    def last(self) -> dict | None:
        return data(self.get())["last_check"]

    def state(self) -> str:
        return (self.last() or {}).get("state")

    def notices(self) -> list[str]:
        """The state each notice reports, oldest first."""
        return [c["state"] for c in reversed(data(self.get())["history"]) if c["is_notice"]]


@pytest.fixture
def switches(monkeypatch):
    monkeypatch.setenv("MINDMARKET_RISK_MONITOR_ENABLED", "true")
    monkeypatch.setenv("RISK_MONITOR_CRON_TOKEN", TRIGGER_SECRET)


@pytest.fixture(scope="module")
def routes() -> set[tuple[str, str]]:
    """Read before the clock is held, which the schema builder does not survive."""
    from backend.app.main import create_app

    paths = create_app().openapi()["paths"]
    return {(m.upper(), p.removeprefix("/api/v1")) for p, ms in paths.items() for m in ms}


# ── without a database ─────────────────────────────────────────────


def test_door_the_routes_exist(routes):
    wanted = {(m, Limits.PATH) for m in ("PUT", "GET", "DELETE")} | {("POST", Limits.RUN)}
    assert wanted <= routes


@pytest.mark.parametrize("secret", [None, "", "wrong", TRIGGER_SECRET[:-1], "ünicode"])
def test_door_the_job_is_closed_without_its_secret(routes, switches, world, secret):
    assert ("POST", Limits.RUN) in routes
    headers = {} if secret is None else {Limits.HEADER: secret.encode()}
    answer = world.http.post(f"/api/v1{Limits.RUN}", headers=headers)
    assert answer.status_code in (401, 403)


def test_door_a_users_own_token_does_not_open_the_job(routes, switches, book1):
    assert ("POST", Limits.RUN) in routes
    assert book1.call("POST", Limits.RUN).status_code in (401, 403)


def test_door_a_blank_secret_keeps_the_job_closed(routes, world, monkeypatch):
    from backend.app.core.config import reset_settings_cache

    monkeypatch.setenv("MINDMARKET_RISK_MONITOR_ENABLED", "true")
    monkeypatch.setenv("RISK_MONITOR_CRON_TOKEN", "")
    reset_settings_cache()
    assert ("POST", Limits.RUN) in routes
    for secret in (None, ""):
        assert Limits(world).trigger(secret).status_code in (401, 403, 503)


def test_door_everything_is_off_by_default(routes, book1):
    assert ("PUT", Limits.PATH) in routes
    limits = Limits(book1)
    for answer in (limits.put(), limits.trigger()):
        assert answer.status_code in (404, 503), answer.text[:300]


def test_door_signing_in_is_required(routes, switches, book1):
    assert ("GET", Limits.PATH) in routes
    path = f"/api/v1{Limits(book1).url()}"
    for method in ("GET", "DELETE"):
        assert book1.http.request(method, path).status_code == 401
    assert book1.http.put(path, json={}).status_code == 401


# ── with one ───────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def hosted():
    with open_hosted("0001", "9999") as db:
        yield db


@pytest.fixture
def connected(hosted, switches, monkeypatch):
    hosted.reset()
    hosted.run("truncate public.risk_monitor_heartbeat;")  # belongs to no user
    monkeypatch.setattr(edges, "Database", lambda: hosted)


@pytest.fixture
def limits(connected, book1, monkeypatch):
    """The $25,000 account, and every module asking the real database."""
    import sys

    from libs.auth import client as auth_client

    for name, module in list(sys.modules.items()):
        own = name.startswith(("backend.app.", "libs."))
        if own and module is not auth_client and hasattr(module, "get_supabase"):
            monkeypatch.setattr(module, "get_supabase", book1.db.client)
    return Limits(book1)


def close(world, day: str, **changed) -> None:
    """A new close for everything, and the clock the next morning."""
    world.market.add_close(day, **{**STOCKS, "SPY": 500.0, **changed})
    Clock.set(f"{day}T23:30:00Z")
    world.fresh_market()


@real_database
def test_sequence_over_repeated_missing_recovered_over_again_revoked(limits):
    world = limits.world
    limits.confirm(1800)
    assert limits.last() is None and limits.notices() == []

    limits.check()  # 8 December: 20,000 x 10% = 2,000
    last = limits.last()
    assert (last["state"], last["session"]) == ("over", "2026-12-08")
    assert abs(last["loss_usd"]) == pytest.approx(2000)
    assert limits.notices() == ["over"]

    limits.check()  # the same close
    close(world, "2026-12-09")  # another close, the same 2,000
    limits.check()
    assert limits.last()["session"] == "2026-12-09"
    assert limits.state() == "over" and limits.notices() == ["over"]

    world.db.edit(
        world.pid, holdings={**dict.fromkeys(STOCKS, {"shares": 100}), "ZZZ": {"shares": 1}}
    )
    close(world, "2026-12-10", AAA=50.0)  # without ZZZ this would be 1,500
    limits.check()
    assert limits.state() == "unknown"
    assert "ok" not in limits.notices(), "a missing price was taken for a recovery"

    world.db.edit(world.pid, holdings=dict.fromkeys(STOCKS, {"shares": 100}))
    close(world, "2026-12-11", AAA=70.0)  # 7,000 + 6,000 + 4,000 = 17,000
    limits.check()
    assert abs(limits.last()["loss_usd"]) == pytest.approx(1700)
    assert limits.state() == "ok" and limits.notices().count("ok") == 1

    close(world, "2026-12-14", AAA=110.0)  # 21,000
    limits.check()
    assert limits.state() == "over" and abs(limits.last()["loss_usd"]) == pytest.approx(2100)
    known = [s for s in limits.notices() if s != "unknown"]
    assert known == ["over", "ok", "over"]

    assert limits.stop().status_code in (200, 204)
    assert limits.rule() is None and limits.watching() is False
    close(world, "2026-12-15", AAA=300.0)
    limits.check()
    after = data(limits.get())  # the job itself still reports that it ran
    assert after["last_check"] is None and after["history"] == [] and after["unread"] == []


@real_database
def test_check_still_over_after_a_gap_is_not_news(limits):
    """My reading of "unknown never counts as a recovery": over, unknown, over is
    one episode, so the user is told once."""
    world = limits.world
    limits.confirm(1800)
    limits.check()
    world.db.edit(
        world.pid, holdings={**dict.fromkeys(STOCKS, {"shares": 100}), "ZZZ": {"shares": 1}}
    )
    close(world, "2026-12-09")
    limits.check()
    assert limits.state() == "unknown"
    world.db.edit(world.pid, holdings=dict.fromkeys(STOCKS, {"shares": 100}))
    close(world, "2026-12-10")
    limits.check()
    assert limits.state() == "over"
    assert [s for s in limits.notices() if s != "unknown"] == ["over"]


@real_database
def test_check_a_loss_equal_to_the_limit_is_at_the_limit(limits):
    limits.confirm(1800)
    close(limits.world, "2026-12-09", AAA=80.0)  # 8,000 + 6,000 + 4,000 = 18,000
    limits.check()
    assert limits.state() == "at_limit"
    assert abs(limits.last()["loss_usd"]) == pytest.approx(1800)


@real_database
def test_check_the_same_close_is_checked_once_however_often_it_runs(limits):
    limits.confirm(1800)
    limits.check()
    before = stored(limits)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: limits.trigger().status_code, range(4)))
    assert set(answers) <= {200, 202, 409}
    limits.check()
    assert stored(limits) == before and limits.notices() == ["over"]


@real_database
def test_check_four_first_runs_at_once_store_one(limits):
    limits.confirm(1800)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(lambda _: limits.trigger(), range(4)))
    limits.check()
    assert limits.state() == "over" and limits.notices() == ["over"]


@real_database
@pytest.mark.parametrize("gap", ["an option", "a holding without a price"])
def test_check_an_account_that_is_not_fully_covered_is_unknown(limits, gap):
    world = limits.world
    world.market.option("AAA", "2027-03-19", "put", 90.0, bid=0.95, ask=1.05, last=1.0)
    extra = {"AAA270319P00090000": dict(PUT)} if gap == "an option" else {"ZZZ": {"shares": 1}}
    world.db.edit(world.pid, holdings={**dict.fromkeys(STOCKS, {"shares": 100}), **extra})
    limits.confirm(1_000_000)  # a limit nothing could reach
    limits.check()
    assert limits.state() == "unknown"
    assert limits.last().get("loss_usd") is None or "ok" not in limits.notices()


@real_database
def test_consent_looking_and_comparing_never_start_it(limits):
    world = limits.world
    data(world.overview(prices="close"))
    data(world.compare({"changes": [], "funding": "cash"}, limit=1800))
    limits.check()
    assert limits.rule() is None and limits.watching() is False and limits.last() is None


@real_database
@pytest.mark.parametrize("consent", [None, False])
def test_consent_is_required(limits, consent):
    answer = limits.put(confirmed=consent)
    assert 400 <= answer.status_code < 500 and limits.rule() is None


@real_database
@pytest.mark.parametrize("limit", [0, -1800, "NaN", "Infinity", "-0"])
def test_consent_needs_a_real_amount(limits, limit):
    answer = limits.put(limit)
    assert 400 <= answer.status_code < 500 and limits.rule() is None


@real_database
def test_consent_withdrawn_while_the_job_works_stores_nothing(limits, monkeypatch):
    import yfinance

    limits.confirm(1800)
    feed, gate = Feed(limits.world.market), Gate()
    feed.before = gate.hold
    monkeypatch.setattr(yfinance, "download", feed.download)
    limits.world.fresh_market()
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(limits.check)
        try:
            assert gate.reached.wait(15), "the job asked for no prices"
            assert limits.stop().status_code in (200, 204)
            kept = stored(limits)
        finally:
            gate.open()
        job.result(30)
    assert stored(limits) == kept, "a result was stored after consent was withdrawn"
    answer = data(limits.get())
    assert answer["limit"] is None and answer["history"] == [] and answer["unread"] == []
    assert (answer["last_check"] or {}).get("state") is None


@real_database
def test_consent_changed_while_the_job_works_is_not_judged_by_the_old_amount(limits, monkeypatch):
    import yfinance

    limits.confirm(1800)
    feed, gate = Feed(limits.world.market), Gate()
    feed.before = gate.hold
    monkeypatch.setattr(yfinance, "download", feed.download)
    limits.world.fresh_market()
    with ThreadPoolExecutor(1) as pool:
        job = pool.submit(limits.check)
        try:
            assert gate.reached.wait(15), "the job asked for no prices"
            limits.confirm(2500)  # a loss of 2,000 is within it
        finally:
            gate.open()
        job.result(30)
    assert limits.state() in (None, "ok") and "over" not in limits.notices()
    limits.check()
    assert limits.state() == "ok"


@real_database
def test_watching_is_said_only_after_the_job_has_reported_lately(limits):
    assert limits.watching() is False
    limits.confirm(1800)
    assert limits.watching() is False, "nothing has run yet"
    limits.check()
    assert limits.watching() is True
    Clock.advance(days=10)
    assert limits.watching() is False, "the job has been silent for ten days"


@real_database
def test_ownership_nobody_else_can_read_set_or_stop_it(limits):
    world, owner = limits.world, limits.world.pid
    limits.confirm(1800)
    limits.check()
    stranger = str(uuid.uuid4())
    world.db.portfolio(stranger, holdings={"AAA": {"shares": 1}})
    for answer in (
        limits.get(pid=owner, user=stranger),
        limits.put(5.0, pid=owner, user=stranger),
        limits.stop(pid=owner, user=stranger),
    ):
        assert answer.status_code in (403, 404, 409), answer.text[:300]
        assert "1800" not in answer.text and "2000" not in answer.text
    assert limits.rule() is not None and limits.state() == "over"


@real_database
def test_ownership_the_job_leaves_the_selected_portfolio_alone(limits):
    world, watched = limits.world, limits.world.pid
    limits.confirm(1800)
    world.db.edit(watched, is_default=False)
    other = world.db.portfolio(world.user, holdings={"AAA": {"shares": 1}})
    limits.check()
    selected = [p["id"] for p in world.db.table("portfolios") if p["is_default"]]
    assert selected == [other]
    # The watched one is the one that was checked: 2,000, not one share of AAA.
    found = [r for r in everything(limits) if watched in str(r)]
    assert found and not [r for r in everything(limits) if other in str(r)]


@real_database
def test_ownership_deleting_the_portfolio_leaves_nothing_behind(limits):
    limits.confirm(1800)
    limits.check()
    assert everything(limits)
    limits.world.db.run(f"delete from public.portfolios where id = '{limits.world.pid}';")
    assert not [r for r in everything(limits) if limits.world.pid in str(r)]


# ── what the database itself allows ────────────────────────────────


def migration() -> str:
    found = sorted(MIGRATIONS.glob("0024*.sql"))
    assert found, "migration 0024 does not exist"
    return found[0].read_text()


def tables() -> list[str]:
    pattern = r"create table (?:if not exists )?(?:public\.)?\"?(\w+)"
    return re.findall(pattern, migration(), re.I)


def everything(limits) -> list[dict]:
    return [row for name in tables() for row in limits.world.db.table(name)]


def stored(limits) -> int:
    """Rows about this account, in whatever tables 0024 made."""
    return len([row for row in everything(limits) if limits.world.pid in str(row)])


def job_role() -> str:
    roles = set(re.findall(r"create role \"?(\w+)", migration(), re.I))
    assert len(roles) == 1, f"expected one role of its own, found {roles}"
    return roles.pop()


@real_database
def test_database_the_job_can_run_three_functions_and_read_no_table(hosted):
    role = job_role()
    may_run = hosted.ask(f"""select coalesce(json_agg(p.proname order by p.proname), '[]')
        from pg_proc p where p.pronamespace = 'public'::regnamespace
        and has_function_privilege('{role}', p.oid, 'execute')
        and p.prorettype <> 'trigger'::regtype  -- nobody can call those
        and not exists (select 1 from pg_depend d where d.objid = p.oid and d.deptype = 'e')""")
    mine = [name for name in may_run if re.search(rf"\b{name}\b", migration())]
    assert len(mine) == 3, mine
    assert set(may_run) == set(mine), f"it can also run {set(may_run) - set(mine)}"
    readable = hosted.ask(f"""select coalesce(json_agg(c.oid::regclass), '[]') from pg_class c
        where c.relkind in ('r', 'v', 'm', 'p')
        and c.relnamespace in ('public'::regnamespace, 'auth'::regnamespace)
        and has_any_column_privilege('{role}', c.oid, 'select, insert, update')""")
    assert readable == []


@real_database
def test_database_the_job_role_is_reachable_and_reaches_no_further(hosted):
    role = job_role()
    facts = hosted.ask(f"""select json_build_object(
        'switchable', pg_has_role('authenticator', '{role}', 'member'),
        'login', rolcanlogin, 'super', rolsuper, 'bypass', rolbypassrls,
        'member_of', (select count(*) from pg_auth_members where member = r.oid))
        from pg_roles r where rolname = '{role}'""")
    # The API logs in as ``authenticator`` and switches to the role of the token.
    assert facts["switchable"] is True
    assert (facts["login"], facts["super"], facts["bypass"]) == (False, False, False)
    assert facts["member_of"] == 0


@real_database
def test_database_users_cannot_run_the_jobs_functions(hosted):
    """A hosted project opens new functions to both user roles by default."""
    role = job_role()
    open_to = hosted.ask(f"""select coalesce(json_agg(r || ' can run ' || p.proname), '[]')
        from pg_proc p, unnest(array['anon', 'authenticated']) r
        where p.pronamespace = 'public'::regnamespace
        and has_function_privilege('{role}', p.oid, 'execute')
        and has_function_privilege(r, p.oid, 'execute')
        and p.proname = any(regexp_split_to_array({quoted(migration())}, '[^a-z0-9_]+'))""")
    assert open_to == []


def quoted(text: str) -> str:
    return "'" + text.lower().replace("'", "''") + "'"


@real_database
def test_database_a_user_cannot_write_a_result_or_read_anothers(limits):
    world = limits.world
    limits.confirm(1800)
    limits.check()
    stranger = {"sub": str(uuid.uuid4()), "role": "authenticated"}
    owner = {"sub": world.user, "role": "authenticated"}
    for name in tables():
        try:
            seen = world.db.ask(
                f"select coalesce(json_agg(t), '[]') from public.{name} t", stranger
            )
        except APIError as refused:
            assert refused.code == "42501"
            continue
        assert world.pid not in str(seen) and world.user not in str(seen), name
    held = [n for n in tables() if "state" in (world.db.table(n) or [{}])[0]]
    assert held, "no table keeps the state of a check"
    for name in held:
        for sql in (
            f"with r as (update public.{name} set state = 'ok' returning 1) "
            "select to_json(count(*)) from r",
            f"with r as (delete from public.{name} returning 1) select to_json(count(*)) from r",
        ):
            try:
                changed = world.db.ask(sql, owner)
            except APIError as refused:
                assert refused.code == "42501", refused
                continue
            assert changed == 0, f"a user changed {name}"
    assert limits.state() == "over"
