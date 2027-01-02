"""The Supabase client, answered by a real disposable PostgreSQL.

The watched limit keeps its promises inside the database (consent, one check
per close, who may run what), so a stand-in written in Python would only test
itself. Each call runs as the role and the user named in its token, the way
PostgREST does it, and ``now()`` in the migrations follows the test clock.

Opt-in, like the other real-database suites: see
``backend/tests/test_comparison_save_postgres.py`` for the three variables.
"""

from __future__ import annotations

import json
import re
import uuid
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import jwt
from postgrest.exceptions import APIError

from backend.tests import test_comparison_save_postgres as shared
from backend.tests.acceptance.edges import Clock

MIGRATIONS = Path(__file__).resolve().parents[3] / "supabase" / "migrations"
_CLOCK = re.compile(
    r"\b(?:pg_catalog\.)?(?:now|clock_timestamp|statement_timestamp|transaction_timestamp)\(\)"
    r"|\bcurrent_timestamp\b",
    re.I,
)
# What a hosted project has before the first migration runs. New functions are
# open to both user roles by default there; a revoke from PUBLIC alone is not enough.
_HOSTED = """
create role service_role nologin bypassrls;
create role authenticator noinherit login;
grant anon, authenticated, service_role to authenticator;
grant usage on schema public, auth to service_role;
alter default privileges in schema public
    grant all on tables to anon, authenticated, service_role;
alter default privileges in schema public
    grant execute on functions to anon, authenticated, service_role;
alter table auth.users add email text, add raw_user_meta_data jsonb;
create function auth.jwt() returns jsonb language sql stable as
    $$ select nullif(current_setting('request.jwt.claims', true), '')::jsonb $$;
create function auth.role() returns text language sql stable as
    $$ select auth.jwt() ->> 'role' $$;
create schema app_clock;
create function app_clock.now() returns timestamptz language sql stable as
    $$ select coalesce(nullif(current_setting('app.now', true), '')::timestamptz,
                       pg_catalog.now()) $$;
grant usage on schema app_clock to public;
"""


def literal(value) -> str:
    if value is None:
        return "null"
    if isinstance(value, (dict, list)):
        value = json.dumps(value)
    return shared.literal(str(value).lower() if isinstance(value, bool) else str(value))


@contextmanager
def open_hosted(first: str, last: str):
    """A throwaway database with every migration from ``first`` to ``last``.

    Roles belong to the whole cluster, so the ones made here are dropped again:
    a grant left from an earlier run would hide that a migration forgot it."""
    roles = "select coalesce(json_agg(rolname), '[]') from pg_roles"
    before: set[str] = set()

    def install(run, _):
        before.update(json.loads(run(roles).stdout))
        run(_HOSTED)
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if first <= path.name[:4] <= last:
                run(_CLOCK.sub("app_clock.now()", path.read_text()))

    run = None
    try:
        with shared.open_database(install) as (run, _, _):
            yield RealDatabase(run)
    finally:
        if run is not None:
            for role in sorted(set(json.loads(run(roles, db="postgres").stdout)) - before):
                run(f'drop role "{role}";', db="postgres")


class RealDatabase:
    """Takes the place of ``edges.Database``."""

    def __init__(self, run) -> None:
        self.run = run

    def client(self, access_token=None):
        return _Client(self, access_token)

    def ask(self, sql: str, claims: dict | None = None):
        """The one JSON value ``sql`` returns, as its token's role, or as owner."""
        before = [f"set local app.now = {literal(Clock.now().isoformat())}"]
        if claims is not None:
            role = claims.get("role") or ("authenticated" if claims.get("sub") else "anon")
            before += [
                f"set local request.jwt.claims = {literal(claims)}",
                f"set local request.jwt.claim.sub = {literal(claims.get('sub') or '')}",
                f'set local role "{role}"',
            ]
        script = "\\set VERBOSITY verbose\nbegin; " + "; ".join([*before, sql]) + "; commit;"
        done = self.run(script, check=False)
        if done.returncode:
            found = re.search(r"(?:ERROR|FATAL):\s+(\w{5}): (.*)", done.stderr)
            code, message = found.groups() if found else ("", done.stderr)
            raise APIError({"code": code, "message": message, "details": None, "hint": None})
        text = done.stdout.strip()
        return json.loads(text) if text else None

    def table(self, name: str) -> list[dict]:
        return self.ask(f"select coalesce(json_agg(t), '[]') from public.\"{name}\" t")

    def reset(self) -> None:
        self.run("truncate auth.users cascade;")

    def portfolio(self, user: str, pid: str | None = None, **fields) -> str:
        pid = pid or str(uuid.uuid4())
        row = {"id": pid, "user_id": user, "name": "Acceptance book", "is_default": True, **fields}
        names = ", ".join(row)
        self.run(f"""insert into auth.users(id) values ({literal(user)}) on conflict do nothing;
            insert into public.portfolios({names}) values
            ({", ".join(literal(v) for v in row.values())});""")
        return pid

    def edit(self, pid: str, **fields) -> None:
        changes = ", ".join(f"{k} = {literal(v)}" for k, v in fields.items())
        self.run(f"update public.portfolios set {changes} where id = {literal(pid)};")


class _Client:
    def __init__(self, db: RealDatabase, token: str | None) -> None:
        self.db = db
        self.claims = jwt.decode(token, options={"verify_signature": False}) if token else {}

    def table(self, name):
        return _Query(self, name)

    from_ = table

    def rpc(self, name, params=None):
        return SimpleNamespace(execute=lambda: self._call(name, params or {}))

    def _call(self, name, params):
        about = self.db.ask(f"""select json_build_object('set', p.proretset,
            'row', t.typtype in ('c', 'p') and t.typname <> 'void', 'void', t.typname = 'void',
            'types', (select json_object_agg(a.name, format_type(a.type, null)) from
                unnest(p.proargnames[1:p.pronargs], p.proargtypes::oid[]) a(name, type)))
            from pg_proc p join pg_type t on t.oid = p.prorettype
            where p.pronamespace = 'public'::regnamespace and p.proname = {literal(name)}""")
        if about is None:
            missing = f"Could not find the function public.{name} in the schema cache"
            raise APIError({"code": "PGRST202", "message": missing, "details": None, "hint": None})
        call = f'public."{name}"({", ".join(self._argument(about, *p) for p in params.items())})'
        if about["void"]:
            sql = f"select null from {call}"
        elif about["set"]:
            sql = f"select coalesce(json_agg(r), '[]') from {call} r"
        elif about["row"]:
            sql = f"select to_json(r) from {call} r"
        else:
            sql = f"select to_json({call})"
        return SimpleNamespace(data=self.db.ask(sql, self.claims))

    @staticmethod
    def _argument(about, name, value) -> str:
        kind = (about["types"] or {}).get(name, "text")
        if isinstance(value, list) and kind.endswith("[]"):
            items = f"array(select jsonb_array_elements_text({literal(value)}::jsonb))"
            return f'"{name}" => {items}::{kind}'
        return f'"{name}" => {literal(value)}'


class _Query:
    """The part of the query builder the app uses."""

    def __init__(self, client: _Client, name: str) -> None:
        self.client, self.name = client, name
        self.verb, self.payload, self.columns = "select", None, "*"
        self.tests: list[str] = []
        self.sorts: list[str] = []
        self.tail, self.one, self.conflict = "", False, ""

    def select(self, *columns, **_):
        self.columns = ", ".join(c for c in columns if c) or "*"
        return self

    def _write(self, verb, payload):
        self.verb, self.payload = verb, payload
        return self

    def insert(self, payload, **_):
        return self._write("insert", payload)

    def update(self, payload, **_):
        return self._write("update", payload)

    def delete(self, **_):
        return self._write("delete", None)

    def upsert(self, payload, on_conflict="id", ignore_duplicates=False, **_):
        row = payload[0] if isinstance(payload, list) else payload
        sets = ", ".join(f'"{c}" = excluded."{c}"' for c in row)
        does = "nothing" if ignore_duplicates else f"update set {sets}"
        self.conflict = f" on conflict ({on_conflict}) do {does}"
        return self._write("insert", payload)

    def _test(self, column, operator, value):
        self.tests.append(f'"{column}" {operator} {value}')
        return self

    def eq(self, c, v):
        return self._test(c, "=", literal(v))

    def neq(self, c, v):
        return self._test(c, "<>", literal(v))

    def gt(self, c, v):
        return self._test(c, ">", literal(v))

    def gte(self, c, v):
        return self._test(c, ">=", literal(v))

    def lt(self, c, v):
        return self._test(c, "<", literal(v))

    def lte(self, c, v):
        return self._test(c, "<=", literal(v))

    def in_(self, c, values):
        return self._test(c, "in", f"({', '.join(map(literal, values)) or 'null'})")

    def is_(self, c, v):
        return self._test(c, "is", "null" if v is None else str(v).lower())

    def order(self, column, desc=False, **_):
        self.sorts.append(f'"{column}" {"desc nulls first" if desc else "asc"}')
        return self

    def limit(self, n, **_):
        self.tail = f" limit {int(n)}"
        return self

    def range(self, first, last, **_):
        self.tail = f" limit {int(last) - int(first) + 1} offset {int(first)}"
        return self

    def single(self):
        self.one = True
        return self

    maybe_single = single

    def execute(self):
        table, where = f'public."{self.name}"', ""
        if self.tests:
            where = " where " + " and ".join(self.tests)
        if self.verb == "select":
            order = f" order by {', '.join(self.sorts)}" if self.sorts else ""
            sql = f"select {self.columns} from {table}{where}{order}{self.tail}"
        elif self.verb == "insert":
            rows = self.payload if isinstance(self.payload, list) else [self.payload]
            names = ", ".join(f'"{c}"' for c in rows[0])
            sql = (
                f"insert into {table} ({names}) select {names} from "
                f"json_populate_recordset(null::{table}, {literal(rows)}){self.conflict} returning *"
            )
        elif self.verb == "update":
            names = ", ".join(f'"{c}"' for c in self.payload)
            sql = (
                f"update {table} set ({names}) = (select {names} from "
                f"json_populate_record(null::{table}, {literal(self.payload)})){where} returning *"
            )
        else:
            sql = f"delete from {table}{where} returning *"
        data = self.client.db.ask(
            f"with r as ({sql}) select coalesce(json_agg(r), '[]') from r", self.client.claims
        )
        count = len(data)
        return SimpleNamespace(data=(data[0] if data else None) if self.one else data, count=count)
