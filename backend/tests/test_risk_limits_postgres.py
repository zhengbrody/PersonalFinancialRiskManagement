"""Migration 0024 against a REAL PostgreSQL: who may do what, one result per
close, races between the job and the owner, removal, and the whole story of one
limit told by the real job with made-up prices. Opt-in via
MINDMARKET_TEST_PG_SOCKET (a disposable local cluster; never an existing one)."""

import json
import os
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from backend.app.services import risk_monitor_job as job
from backend.app.services.market_data import LatestPrice
from backend.app.services.risk_monitor import CloseValue
from backend.app.services.risk_monitor_store import MonitorDatabase
from backend.tests import test_comparison_save_postgres as shared

pytestmark = pytest.mark.skipif(
    not os.environ.get("MINDMARKET_TEST_PG_SOCKET"), reason="Disposable PostgreSQL not requested"
)

USER, OTHER = shared.USER, shared.OTHER
MINE = "55555555-5555-4555-8555-555555555555"
SECOND = "66666666-6666-4666-8666-666666666666"  # the caller's, not selected
THEIRS = "77777777-7777-4777-8777-777777777777"
MIGRATION = Path(__file__).resolve().parents[2] / "supabase/migrations/0024_risk_limits.sql"
HOLDINGS = {
    "AAA": {"shares": 100, "avg_cost": 82, "asset_type": "public_security", "account": "margin"},
    "BBB": {"shares": 100, "avg_cost": 55},
    "CCC": {"shares": 100},
}


def _migrations(run, root, upto=lambda: None):
    # The roles and default grants a Supabase project starts with: the migration
    # has to hold with them in place.
    run("""
        create role service_role nologin bypassrls;
        create role authenticator noinherit;
        grant anon, authenticated, service_role to authenticator;
        alter default privileges in schema public
            grant all on tables to anon, authenticated, service_role;
        alter default privileges in schema public
            grant execute on functions to anon, authenticated, service_role;
        create role auth_service;
        grant usage on schema auth to auth_service;
        grant select, delete on auth.users to auth_service;
    """)
    run((root / "0001_init.sql").read_text())
    run((root / "0012_risk_ops.sql").read_text())
    run((root / "0015_comparison_confirmations.sql").read_text())
    upto()
    run(MIGRATION.read_text())
    run(MIGRATION.read_text())  # safe to apply twice


@contextmanager
def open_database(migrations=_migrations):
    """The shared throwaway database, plus the cluster-wide roles made above."""
    admin = []
    try:
        with shared.open_database(migrations) as handle:
            admin.append(handle[0])
            yield handle
    finally:
        for role in ("risk_monitor", "authenticator", "service_role", "auth_service"):
            if admin:
                admin[0](f"drop role if exists {role};", db="postgres")


@pytest.fixture(scope="module")
def database():
    with open_database() as handle:
        yield handle


@pytest.fixture
def run(database):
    run, _, _ = database
    run("delete from public.portfolios; delete from public.risk_monitor_heartbeat;")
    holdings = shared.literal(json.dumps(HOLDINGS))
    run(f"""insert into public.portfolios(id, user_id, name, holdings, cash_balance, is_default)
        values ('{MINE}', '{USER}', 'Mine', {holdings}, 5000, true),
               ('{SECOND}', '{USER}', 'Second', {holdings}, 0, false),
               ('{THEIRS}', '{OTHER}', 'Theirs', {holdings}, 0, true);""")
    return run


def one(result):
    return result.stdout.strip()


def watch(run, book=MINE, user=USER, limit=1800, shock=-0.1):
    return one(
        run(
            f"insert into risk_limits(portfolio_id, shock_pct, max_loss_usd) "
            f"values ('{book}', {shock}, {limit}) returning id;",
            user,
        )
    )


def refused(run, sql, user=USER):
    result = run(sql, user, check=False)
    assert result.returncode != 0, f"was accepted: {sql}"
    return result.stderr


AS_JOB = "set role risk_monitor; "


class SocketDatabase(MonitorDatabase):
    """The job's real calls, over a local socket instead of HTTP: same functions,
    same role, same parameters and the same JSON back."""

    def __init__(self, run):
        self._run, self._started_at = run, None

    def _call(self, function, **params):
        def value(raw):
            if raw is None:
                return "null"
            if isinstance(raw, list):
                return "array[" + ",".join(shared.literal(v) for v in raw) + "]::text[]"
            return shared.literal(str(raw))

        call = f"{function}({', '.join(f'{k} => {value(v)}' for k, v in params.items())})"
        rows = function == "risk_monitor_claim"
        sql = f"select json_agg(f) from {call} f;" if rows else f"select to_json({call});"
        out = one(self._run(AS_JOB + sql))
        return json.loads(out) if out else None


# ── applying and undoing it ────────────────────────────────────────


def rollback_script():
    lines = MIGRATION.read_text().split("-- Rollback", 1)[1].splitlines()[1:]
    script = []
    for line in lines:
        if not line.startswith("--   "):
            break
        script.append(line.removeprefix("--   "))
    return "\n".join(script)


EXISTING = """
    select string_agg(line, e'\\n' order by line) from (
      select format('column %s.%s %s %s', table_name, column_name, data_type, column_default) line
        from information_schema.columns where table_schema = 'public'
      union all select format('policy %s %s %s %s', tablename, policyname, cmd, qual)
        from pg_policies where schemaname = 'public'
      union all select format('table grant %s %s', relname, relacl) from pg_class
        where relnamespace = 'public'::regnamespace and relkind = 'r'
      union all select format('trigger %s %s', tgrelid::regclass, pg_get_triggerdef(oid))
        from pg_trigger where not tgisinternal
      union all select format('constraint %s %s', conrelid::regclass, pg_get_constraintdef(oid))
        from pg_constraint where connamespace = 'public'::regnamespace
    ) existing where line !~ '(risk_limit|risk_monitor)';"""


def test_nothing_that_was_there_before_is_changed():
    """So the version of the app that knows nothing of limits keeps working."""
    seen = {}

    def before_and_after(run, root):
        _migrations(run, root, upto=lambda: seen.setdefault("before", one(run(EXISTING))))
        seen["after"] = one(run(EXISTING))

    with open_database(before_and_after):
        pass
    assert seen["before"] == seen["after"] and "column portfolios.holdings" in seen["before"]


def test_the_documented_rollback_removes_everything_and_nothing_else():
    script = rollback_script()
    assert script.count("drop ") == 9 and script.count("revoke ") == 2
    with open_database() as (run, _, _):
        run(f"insert into portfolios(id, user_id, name) values ('{MINE}', '{USER}', 'Mine');")
        watch(run)
        before = one(
            run("select count(*) from pg_proc where pronamespace = 'public'::regnamespace;")
        )
        run("begin; " + script + " commit;")
        left = "select count(*) from pg_class where relname like 'risk_limit%' or relname like 'risk_monitor%';"
        assert one(run(left)) == "0"
        assert one(run("select count(*) from pg_roles where rolname = 'risk_monitor';")) == "0"
        after = one(
            run("select count(*) from pg_proc where pronamespace = 'public'::regnamespace;")
        )
        assert int(before) - int(after) == 5
        # What was there before still works, and the file can be applied again.
        run(f"update portfolios set cash_balance = 10 where id = '{MINE}';", USER)
        assert one(run("select name from portfolios;", USER)) == "Mine"
        run(MIGRATION.read_text())
        watch(run)


# ── the owner ──────────────────────────────────────────────────────


def test_an_owner_agrees_to_edits_pauses_and_revokes_their_own_limit(run):
    limit = watch(run, SECOND)  # the selected portfolio doesn't matter
    row = f"select version, status, max_loss_usd from risk_limits where id = '{limit}';"
    assert one(run(row, USER)) == "1|active|1800.00"
    consent = one(run(f"select consented_at from risk_limits where id = '{limit}';"))

    run(f"update risk_limits set max_loss_usd = 1900 where id = '{limit}';", USER)
    assert one(run(row, USER)) == "2|active|1900.00"
    assert one(run(f"select consented_at from risk_limits where id = '{limit}';")) > consent
    # The same numbers again are not an edit, and a pause is not a new rule.
    run(f"update risk_limits set max_loss_usd = 1900 where id = '{limit}';", USER)
    run(f"update risk_limits set status = 'paused' where id = '{limit}';", USER)
    assert one(run(row, USER)) == "2|paused|1900.00"

    assert one(run("select count(*) from risk_limits;", OTHER)) == "0"
    run(f"delete from risk_limits where id = '{limit}';", OTHER)
    assert one(run("select count(*) from risk_limits;")) == "1"
    run(f"delete from risk_limits where id = '{limit}';", USER)
    assert one(run("select count(*) from risk_limits;")) == "0"


def test_the_database_refuses_what_no_page_would_send(run):
    def insert(**over):
        row = {"portfolio_id": f"'{MINE}'", "shock_pct": "-0.1", "max_loss_usd": "1800", **over}
        return f"insert into risk_limits({', '.join(row)}) values ({', '.join(row.values())});"

    for bad in (
        {"shock_pct": "0.1"}, {"shock_pct": "0"}, {"shock_pct": "-0.96"}, {"shock_pct": "'NaN'"},
        {"max_loss_usd": "0"}, {"max_loss_usd": "-5"}, {"max_loss_usd": "'NaN'"},
        {"max_loss_usd": "1000000001"}, {"currency": "'EUR'"}, {"scope": "'part'"},
        {"frequency": "'hourly'"},
    ):  # fmt: skip
        assert "violates check constraint" in refused(run, insert(**bad)), bad
    for taken in (
        {"version": "9"}, {"user_id": f"'{OTHER}'"}, {"claimed_until": "now()"},
        {"consented_at": "'2020-01-01'"}, {"status": "'active'"},
    ):  # fmt: skip
        assert "permission denied" in refused(run, insert(**taken)), taken
    # Someone else's portfolio, and a second limit for one portfolio.
    assert "row-level security" in refused(run, insert(portfolio_id=f"'{THEIRS}'"))
    watch(run)
    assert "duplicate key" in refused(run, insert())
    for column in ("version = 1", f"portfolio_id = '{SECOND}'", f"user_id = '{OTHER}'",
                   "consented_at = now()", "claimed_until = null"):  # fmt: skip
        assert "permission denied" in refused(run, f"update risk_limits set {column};")
    for column in ("max_loss_usd = 0", "shock_pct = 0.2", "status = 'gone'"):
        assert "violates check constraint" in refused(run, f"update risk_limits set {column};")
    assert one(run("update risk_limits set max_loss_usd = 1 returning id;", OTHER)) == ""


def test_not_even_an_administrator_can_turn_the_version_back(run):
    watch(run)
    run("update risk_limits set max_loss_usd = 1900;", USER)
    run("update risk_limits set version = 1, consented_at = '2020-01-01';")
    assert one(run("select version, consented_at > '2026-01-01' from risk_limits;")) == "2|t"
    assert "risk_limit_identity" in refused(
        run, f"update risk_limits set portfolio_id = '{SECOND}';", user=None
    )


def publish(run, limit, *, check=True, **over):
    version, account = one(
        run(
            "select l.version, p.comparison_revision from risk_limits l "
            f"join portfolios p on p.id = l.portfolio_id where l.id = '{limit}';"
        )
    ).split("|")
    last = one(
        run(f"select coalesce(max(number), 0) from risk_limit_checks where limit_id = '{limit}';")
    )
    values = {
        "p_limit_id": limit, "p_rule_version": version, "p_account_version": account,
        "p_previous_number": last, "p_session": "2026-12-15", "p_method": "m1",
        "p_state": "over", "p_loss_usd": "2000", "p_reason": None, "p_blocked_by": [],
        "p_change": "went_over", "p_is_notice": "true", **over,
    }  # fmt: skip
    return SocketDatabase(run)._call("risk_monitor_publish", **values)


def test_checks_belong_to_the_owner_and_only_the_job_writes_them(run):
    limit = watch(run)
    assert publish(run, limit) == "published"
    assert one(run("select state, loss_usd, limit_usd from risk_limit_checks;", USER)) == (
        "over|2000.00|1800.00"
    )
    assert one(run("select count(*) from risk_limit_checks;", OTHER)) == "0"
    for sql in (
        "update risk_limit_checks set state = 'ok';",
        "delete from risk_limit_checks;",
        "insert into risk_limit_checks select * from risk_limit_checks;",
        "update risk_monitor_heartbeat set reported_at = now();",
        "insert into risk_monitor_heartbeat values (true, current_date, now());",
    ):
        assert "permission denied" in refused(run, sql), sql
    for sql in ("select * from risk_limits;", "select * from risk_limit_checks;"):
        denied = run("set role anon; " + sql, check=False)
        assert "permission denied" in denied.stderr


def test_a_stored_result_has_to_add_up(run):
    limit = watch(run)
    for wrong in (
        {"p_state": "ok"}, {"p_state": "at_limit"}, {"p_loss_usd": None}, {"p_loss_usd": "-1"},
        {"p_loss_usd": "1800"}, {"p_loss_usd": "NaN"}, {"p_change": "market_fell"},
        {"p_state": "unknown", "p_loss_usd": None, "p_change": "back_under", "p_reason": "no_price"},
        {"p_state": "unknown", "p_loss_usd": None, "p_change": "not_enough_data"},
        {"p_reason": "no_price"},
    ):  # fmt: skip
        with pytest.raises(AssertionError, match="violates check constraint"):
            publish(run, limit, **wrong)
    assert one(run("select count(*) from risk_limit_checks;")) == "0"


# ── removal ────────────────────────────────────────────────────────


def marks(run):
    return one(run("select string_agg(alert_key, ',' order by alert_key) from risk_alert_states;"))


@pytest.fixture
def watched(run):
    limit = watch(run)
    publish(run, limit)
    for book in (MINE, SECOND):
        for key in ("risk_limit:a", "concentration:AAA:high"):
            run(
                "insert into risk_alert_states(user_id, portfolio_id, alert_key, state) "
                f"values ('{USER}', '{book}', '{key}', 'seen');",
                USER,
            )
    return limit


def test_deleting_the_limit_removes_its_checks_and_only_its_read_marks(run, watched):
    run(f"delete from risk_limits where id = '{watched}';", USER)
    assert one(run("select count(*) from risk_limit_checks;")) == "0"
    kept = "select portfolio_id, alert_key from risk_alert_states order by 1, 2;"
    assert one(run(kept)).splitlines() == [
        f"{MINE}|concentration:AAA:high",
        f"{SECOND}|concentration:AAA:high",
        f"{SECOND}|risk_limit:a",
    ]


def test_deleting_the_portfolio_or_the_account_leaves_nothing(run, watched):
    run(f"delete from portfolios where id = '{MINE}';", USER)
    counts = "select (select count(*) from risk_limits), (select count(*) from risk_limit_checks);"
    assert one(run(counts)) == "0|0"
    limit = watch(run, SECOND)
    publish(run, limit)
    # The auth service deletes the user. It has no rights on these tables.
    run(f"set role auth_service; delete from auth.users where id = '{USER}';")
    assert one(run(counts)) == "0|0"
    assert one(run("select count(*) from risk_alert_states;")) == "0"
    run(f"insert into auth.users values ('{USER}');")


# ── the job's identity ─────────────────────────────────────────────

FUNCTIONS = ("risk_monitor_claim", "risk_monitor_publish", "risk_monitor_report")


def test_the_role_can_run_three_functions_and_read_nothing(run):
    tables = one(run("""
        select count(*) from pg_class c join pg_namespace n on n.oid = c.relnamespace
        where c.relkind in ('r', 'v', 'p') and n.nspname in ('public', 'auth')
          and (has_table_privilege('risk_monitor', c.oid, 'select,insert,update,delete')
               or has_any_column_privilege('risk_monitor', c.oid, 'select,insert,update'));"""))
    assert tables == "0"
    allowed = one(run("""
        select string_agg(proname, ',' order by proname) from pg_proc
        where pronamespace = 'public'::regnamespace and proname ~ '^(risk_monitor|guard_risk|forget_risk)'
          and has_function_privilege('risk_monitor', oid, 'execute');"""))
    assert tuple(allowed.split(",")) == FUNCTIONS
    others = one(run("""
        select count(*) from pg_proc p, unnest(array['anon', 'authenticated', 'service_role']) r
        where p.pronamespace = 'public'::regnamespace
          and p.proname ~ '^(risk_monitor|guard_risk|forget_risk)'
          and has_function_privilege(r, p.oid, 'execute');"""))
    assert others == "0"
    public = one(run("""
        select count(*) from pg_proc p, aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a
        where p.proname ~ '^(risk_monitor|guard_risk|forget_risk)' and a.grantee = 0;"""))
    assert public == "0"
    definer = one(run("""
        select bool_and(prosecdef and proconfig = array['search_path=""']) from pg_proc
        where proname like 'risk\\_monitor\\_%';"""))
    assert definer == "t"
    attributes = "select rolcanlogin, rolsuper, rolbypassrls, rolcreaterole from pg_roles"
    assert one(run(attributes + " where rolname = 'risk_monitor';")) == "f|f|f|f"


def test_only_a_request_that_names_the_role_gets_it(run):
    become = "set session authorization authenticator; set role risk_monitor; select current_user;"
    assert one(run(become)) == "risk_monitor"
    # Without naming it, the API's own connection has none of its rights.
    call = "select count(*) from risk_monitor_claim('2026-12-15', 'm1', null, 5);"
    plain = run("set session authorization authenticator; " + call, check=False)
    assert "permission denied for function" in plain.stderr
    assert "permission denied for function" in refused(run, call)
    assert "permission denied for function" in refused(
        run, "select risk_monitor_report('2026-12-15');"
    )
    read = run(AS_JOB + "select * from portfolios;", check=False)
    assert "permission denied for table portfolios" in read.stderr
    denied = run("set session authorization authenticated; set role risk_monitor;", check=False)
    assert "permission denied to set role" in denied.stderr


def test_a_restored_backup_does_not_open_the_functions_to_everyone(run):
    """pg_restore sends an object's grants as one batch. In a new project without
    the role that batch fails, and with it the REVOKE: everyone may then run the
    functions until the migration is applied again. They check for themselves."""
    limit = watch(run)
    publish(run, limit)
    functions = (
        "risk_monitor_claim(date, text, timestamptz, integer)",
        "risk_monitor_publish(uuid, integer, uuid, integer, date, text, text, numeric, text, "
        "text[], text, boolean)",
        "risk_monitor_report(date)",
    )
    for function in functions:
        run(f"grant execute on function public.{function} to public;")
    try:
        for role in ("anon", "authenticated"):
            as_role = f"set role {role}; "
            taken = "select * from risk_monitor_claim('2026-12-16', 'm1', null, 5);"
            assert one(run(as_role + taken)) == ""
            stored = run(
                as_role + "select risk_monitor_publish(gen_random_uuid(), 1, gen_random_uuid(), 0,"
                " '2026-12-16', 'm1', 'ok', 0, null, null, 'first_check', false);",
                check=False,
            )
            assert "risk_monitor only" in stored.stderr
            run(as_role + "select risk_monitor_report('2026-12-16');")
        assert one(run("select count(*) from risk_monitor_heartbeat;")) == "0"
        assert one(run("select claimed_until > now() from risk_limits;")) == "f"
    finally:
        run(MIGRATION.read_text())
    assert "permission denied" in refused(run, "select risk_monitor_report('2026-12-16');")


# ── taking limits ──────────────────────────────────────────────────


def claim(run, session="2026-12-15", method="m1", batch=10, started=None):
    return SocketDatabase(run)._call(
        "risk_monitor_claim",
        p_session=session,
        p_method=method,
        p_started_at=started,
        p_batch=batch,
    )


def free(run):
    run("update risk_limits set claimed_until = null;")


def test_a_claim_returns_only_what_the_loss_depends_on(run):
    watch(run, SECOND)
    (row,) = claim(run)
    assert set(row) == {
        "limit_id", "rule_version", "account_version", "shock_pct", "max_loss_usd", "holdings",
        "last_check", "last_known", "was_over", "started_at",
    }  # fmt: skip
    assert row["holdings"] == {
        "AAA": {"shares": 100, "asset_type": "public_security"},
        "BBB": {"shares": 100},
        "CCC": {"shares": 100},
    }
    assert (row["last_check"], row["last_known"], row["was_over"]) == (None, None, False)
    # The user's selection is as it was.
    assert one(run("select id from portfolios where is_default and user_id = '%s';" % USER)) == MINE


def test_one_unreadable_portfolio_does_not_stop_the_others(run):
    for book, holdings in ((MINE, "[1, 2]"), (SECOND, '{"AAA": 5, "BBB": {"shares": 1}}')):
        run(f"update portfolios set holdings = '{holdings}' where id = '{book}';")
        watch(run, book)
    watch(run, THEIRS, OTHER)
    run(f"""update portfolios set holdings = '{{"AAA": {{"shares": null}}, "BBB": {{}}}}'
            where id = '{THEIRS}';""")
    assert sorted(json.dumps(row["holdings"]) for row in claim(run)) == [
        "null",
        "null",
        # A quantity saved as null stays null: it must not turn into none held.
        '{"AAA": {"shares": null}, "BBB": {}}',
    ]


def test_due_means_no_result_yet_for_this_close_rule_account_and_method(run):
    limit = watch(run)
    assert len(claim(run)) == 1
    assert claim(run) is None  # taken
    free(run)
    assert publish(run, limit) == "published"
    assert claim(run) is None  # answered
    assert len(claim(run, session="2026-12-16")) == 1  # a newer close
    free(run)
    assert len(claim(run, method="m2")) == 1  # another method
    free(run)
    run("update portfolios set cash_balance = 1 where id = '%s';" % MINE, USER)
    assert len(claim(run)) == 1  # the account was saved again
    publish(run, limit)
    run("update risk_limits set max_loss_usd = 1900;", USER)
    assert len(claim(run)) == 1  # the limit was edited, and is free at once
    run("update risk_limits set status = 'paused';", USER)
    free(run)
    assert claim(run) is None
    run("update risk_limits set status = 'active';", USER)
    assert len(claim(run)) == 1


def test_an_edit_or_a_resume_does_not_wait_for_a_check_of_the_old_limit(run):
    watch(run)
    for change in ("max_loss_usd = 1900", "status = 'paused'"):
        assert len(claim(run)) == 1 and claim(run) is None
        run(f"update risk_limits set {change};", USER)
    run("update risk_limits set status = 'active';", USER)
    assert len(claim(run)) == 1


def test_a_result_says_whether_the_portfolio_was_saved_in_between(run):
    """A fall below the limit after a save may be the owner's doing, not prices'."""
    limit = watch(run)
    publish(run, limit, p_session="2026-12-11")
    publish(run, limit, p_session="2026-12-14")
    run(f"update portfolios set cash_balance = 1 where id = '{MINE}';", USER)
    gap = {"p_state": "unknown", "p_loss_usd": None, "p_reason": "no_price",
           "p_change": "not_enough_data"}  # fmt: skip
    publish(run, limit, p_session="2026-12-15", **gap)
    # Compared with the last result, which the gap in between is not.
    publish(run, limit, p_session="2026-12-15", p_state="ok", p_loss_usd="5", p_change="back_under")
    publish(run, limit, p_session="2026-12-16", p_state="ok", p_loss_usd="6", p_change="no_change")
    saved = "select string_agg(coalesce(account_saved::text, '-'), ',' order by number) from risk_limit_checks;"
    assert one(run(saved, USER)) == "-,false,true,true,false"


def test_could_not_tell_stays_due_until_there_is_a_result(run):
    limit = watch(run)
    unknown = {"p_state": "unknown", "p_loss_usd": None, "p_reason": "no_price",
               "p_change": "not_enough_data"}  # fmt: skip
    assert publish(run, limit, **unknown) == "published"
    (row,) = claim(run)
    assert row["last_check"]["state"] == "unknown" and row["last_known"] is None
    assert publish(run, limit, **unknown) == "duplicate"
    # The price came later the same day: that close now has its result.
    assert publish(run, limit, p_change="first_check") == "published"
    assert claim(run) is None
    assert one(run("select string_agg(state, ',' order by number) from risk_limit_checks;")) == (
        "unknown,over"
    )


def test_a_pass_meets_each_limit_once_and_a_lost_claim_comes_back(run):
    for book, user in ((MINE, USER), (SECOND, USER), (THEIRS, OTHER)):
        watch(run, book, user)
    worker = SocketDatabase(run)
    day = datetime(2026, 12, 15).date()
    seen = []
    while batch := worker.claim(day, 1):
        seen += [due.limit_id for due in batch]
    assert len(seen) == len(set(seen)) == 3
    assert SocketDatabase(run).claim(day, 10) == []
    # That worker died. Its claims run out by themselves.
    run("update risk_limits set claimed_until = claimed_until - interval '4 minutes';")
    assert len(SocketDatabase(run).claim(day, 10)) == 3


def session_with(base, env, sql):
    """A psql session left inside an open transaction."""
    process = subprocess.Popen(
        base, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, env=env, bufsize=1,
    )  # fmt: skip
    process.stdin.write(f"begin; {sql} select 'open';\n")
    process.stdin.flush()
    while process.stdout.readline().strip() != "open":
        assert process.poll() is None, process.stderr.read()
    return process


def finish(process, how="commit"):
    process.stdin.write(f"{how};\n\\q\n")
    process.stdin.flush()
    assert process.wait(timeout=10) == 0


def test_two_workers_at_once_never_hold_the_same_limit(database, run):
    _, base, env = database
    for book, user in ((MINE, USER), (SECOND, USER), (THEIRS, OTHER)):
        watch(run, book, user)
    first = session_with(
        base, env, AS_JOB + "select limit_id from risk_monitor_claim('2026-12-15','m1',null,2);"
    )
    # The first worker's claim isn't committed. The second doesn't wait for it.
    began = time.monotonic()
    rest = claim(run)
    assert len(rest) == 1 and time.monotonic() - began < 5
    finish(first)
    assert claim(run) is None
    assert one(run("select count(*) from risk_limits where claimed_until > now();")) == "3"


# ── between taking and storing ─────────────────────────────────────


@pytest.mark.parametrize(
    "what,outcome",
    [
        ("delete from risk_limits;", "revoked"),
        (f"delete from portfolios where id = '{MINE}';", "revoked"),
        ("update risk_limits set status = 'paused';", "paused"),
        ("update risk_limits set max_loss_usd = 1900;", "rule_changed"),
        ("update risk_limits set shock_pct = -0.2;", "rule_changed"),
        (f"update portfolios set cash_balance = 7 where id = '{MINE}';", "account_changed"),
    ],
)
@pytest.mark.parametrize("committed", [True, False], ids=["done before", "still committing"])
def test_what_the_owner_does_during_a_check_wins(database, run, what, outcome, committed):
    _, base, env = database
    limit = watch(run)
    worker = SocketDatabase(run)
    (due,) = worker.claim(datetime(2026, 12, 15).date(), 5)
    check = job.check_limit(due, close_value(date="2026-12-15"), NOW)
    owner = f"set role authenticated; set request.jwt.claim.sub = '{USER}'; "
    if committed:
        run(owner + what)
        assert worker.publish(due, check) == outcome
    else:
        # The job waits for the owner's transaction and then sees its result.
        open_session = session_with(base, env, owner + what)
        with ThreadPoolExecutor(1) as pool:
            publishing = pool.submit(worker.publish, due, check)
            wait_for_lock(run)
            assert not publishing.done()
            finish(open_session)
            assert publishing.result(timeout=10) == outcome
    assert one(run("select count(*) from risk_limit_checks;")) == "0"
    assert limit


def wait_for_lock(run):
    blocked = (
        "select count(*) from pg_stat_activity where wait_event_type = 'Lock' "
        "and query like '%risk_monitor_publish%' and pid <> pg_backend_pid();"
    )
    for _ in range(200):
        if one(run(blocked)) == "1":
            return
        time.sleep(0.02)
    raise AssertionError("publishing did not reach the owner's lock")


def test_a_result_worked_out_from_an_older_check_is_refused(run):
    limit = watch(run)
    slow, fast = SocketDatabase(run), SocketDatabase(run)
    day = datetime(2026, 12, 15).date()
    (stale,) = slow.claim(day, 5)
    free(run)
    (due,) = fast.claim(day, 5)
    check = job.check_limit(due, close_value(date="2026-12-15"), NOW)
    with ThreadPoolExecutor(2) as pool:
        outcomes = sorted(pool.map(lambda w: w.publish(due, check), (slow, fast)))
    assert outcomes == ["published", "superseded"]
    assert slow.publish(stale, check) == "superseded"
    assert one(run(f"select count(*) from risk_limit_checks where limit_id = '{limit}';")) == "1"


# ── the whole story ────────────────────────────────────────────────

NOW = datetime(2026, 12, 15, 23, 0, tzinfo=timezone.utc)  # Tuesday evening


def close_value(date="2026-12-15"):
    stocks = {"AAA": Decimal(10000), "BBB": Decimal(6000), "CCC": Decimal(4000)}
    return CloseValue(datetime.fromisoformat(date).date(), stocks)


class Prices:
    """Final closes by ticker and day, in the real shape. Counts what was asked."""

    def __init__(self):
        self.closes: dict[str, dict[str, float]] = {}
        self.asked: list[list[str]] = []

    def add(self, day, **prices):
        for ticker, price in prices.items():
            self.closes.setdefault(ticker, {})[day] = price

    def __call__(self, tickers):
        self.asked.append(list(tickers))
        out = {}
        for ticker in tickers:
            if closes := tuple(sorted(self.closes.get(ticker, {}).items())):
                out[ticker] = LatestPrice(
                    ticker, closes[-1][1], closes[-1][0], closes=closes, close_source="yfinance"
                )
        return out


def test_over_repeated_missing_recovered_over_again_and_revoked(run):
    """Nobody is signed in: no browser, no user's token. AAA 100 x $100, BBB 100 x
    $60, CCC 100 x $40: a 10% fall costs $2,000 against a limit of $1,800."""
    limit = watch(run, SECOND)
    prices = Prices()
    prices.add("2026-12-14", AAA=100, BBB=60, CCC=40)

    def evening(day, times=1):
        now = datetime.fromisoformat(f"{day}T23:00:00+00:00")
        result = {}
        for _ in range(times):
            result = job.run_once(SocketDatabase(run), prices, now)
            free(run)
        return result

    def story():
        rows = one(
            run(
                "select session, state, coalesce(loss_usd::text, '-'), change, is_notice "
                f"from risk_limit_checks where limit_id = '{limit}' order by number;",
                USER,
            )
        )
        return [tuple(line.split("|")) for line in rows.splitlines()]

    # Over on the first check, and told once however often the job runs.
    evening("2026-12-14", times=3)
    assert story() == [("2026-12-14", "over", "2000.00", "first_check", "t")]
    # The next close says the same: recorded, not news.
    prices.add("2026-12-15", AAA=101, BBB=60, CCC=40)
    evening("2026-12-15", times=2)
    assert story()[1:] == [("2026-12-15", "over", "2010.00", "still_over", "f")]
    # One holding loses its prices. Not a recovery; said once over two evenings.
    bbb = prices.closes.pop("BBB")
    prices.add("2026-12-16", AAA=70, CCC=30)
    prices.add("2026-12-17", AAA=70, CCC=30)
    evening("2026-12-16", times=2)
    evening("2026-12-17")
    assert story()[2:] == [
        ("2026-12-16", "unknown", "-", "not_enough_data", "t"),
        ("2026-12-17", "unknown", "-", "not_enough_data", "f"),
    ]
    # Back, lower: a real recovery, compared with the last result there was.
    prices.closes["BBB"] = bbb
    prices.add("2026-12-17", BBB=50)
    evening("2026-12-17", times=2)
    assert story()[4:] == [("2026-12-17", "ok", "1500.00", "back_under", "t")]
    # Exactly the limit, then over it again.
    prices.add("2026-12-18", AAA=90, BBB=55, CCC=35)
    evening("2026-12-18", times=2)
    prices.add("2026-12-21", AAA=95, BBB=55, CCC=35)
    evening("2026-12-21", times=2)
    assert story()[5:] == [
        ("2026-12-18", "at_limit", "1800.00", "reached_limit", "t"),
        ("2026-12-21", "over", "1850.00", "over_again", "t"),
    ]
    # Their own edit is not the market's doing.
    run("update risk_limits set max_loss_usd = 2500;", USER)
    evening("2026-12-21", times=2)
    assert story()[7:] == [("2026-12-21", "ok", "1850.00", "limit_edited", "f")]

    # Revoked. New closes, higher prices: nothing is asked for and nothing kept.
    run("delete from risk_limits;", USER)
    prices.add("2026-12-22", AAA=300, BBB=200, CCC=100)
    asked = len(prices.asked)
    assert evening("2026-12-22", times=2) == {"reported": 1}
    assert len(prices.asked) == asked
    assert one(run("select count(*) from risk_limit_checks;")) == "0"
    assert one(run("select is_default from portfolios where id = '%s';" % SECOND)) == "f"
    assert one(run("select session from risk_monitor_heartbeat;", USER)) == "2026-12-22"


def test_many_accounts_ask_for_each_price_once(run):
    for book, user in ((MINE, USER), (SECOND, USER), (THEIRS, OTHER)):
        watch(run, book, user, limit=2000)
    prices = Prices()
    prices.add("2026-12-15", AAA=100, BBB=60, CCC=40)
    counts = job.run_once(SocketDatabase(run), prices, NOW)
    assert prices.asked == [["AAA", "BBB", "CCC"]]
    assert counts == {"claimed": 3, "published": 3, "notices": 3, "reported": 1}
    assert one(run("select string_agg(distinct state, ',') from risk_limit_checks;")) == "at_limit"


def test_the_heartbeat_moves_and_a_restart_changes_nothing(run):
    worker = SocketDatabase(run)
    worker.report(datetime(2026, 12, 14).date())
    worker.report(datetime(2026, 12, 15).date())
    row = "select count(*), max(session), max(reported_at) > now() - interval '1 minute' from risk_monitor_heartbeat;"
    assert one(run(row, USER)) == "1|2026-12-15|t"
