-- 0024 — Watch one loss limit per portfolio after each market close.
--
-- Purely ADDITIVE: three new tables, five functions, two triggers on the new
-- table and one role. No existing row, table or grant changes, so older
-- application versions are unaffected. Needs 0012 (read marks) and 0015 (the
-- portfolio version). Single-transaction safe and safe to run twice. Applied via
-- .github/workflows/db-migrate.yml (psql --single-transaction -v ON_ERROR_STOP=1).
--
-- Enforced HERE, not only in the API:
--   * Consent is a row. No row, or a paused one: nothing is checked. Deleting it
--     removes its checks and read marks.
--   * Owners read, pause and delete their own limit and may change only its
--     move, amount and status. The version is the database's: it goes up by one
--     when the rule changes and can neither be set nor lowered by anyone.
--   * Checks are append-only. Owners read them and cannot write them.
--   * The job signs in as risk_monitor, which reads no table and may run exactly
--     three functions. Publishing takes the locks a deletion or an edit needs and
--     looks again at consent, rule version, account version and the previous
--     check, so a limit deleted or edited during a check gets no result.
--
-- After restoring a backup into a new project, run this file again: a dump
-- doesn't carry the role, and without it pg_restore also loses the REVOKEs below.
-- Each function therefore checks who is calling as well.
--
-- Rollback (nothing else depends on these):
--   drop function public.risk_monitor_report(date);
--   drop function public.risk_monitor_publish(uuid, integer, uuid, integer, date, text, text, numeric, text, text[], text, boolean);
--   drop function public.risk_monitor_claim(date, text, timestamptz, integer);
--   drop table public.risk_monitor_heartbeat;
--   drop table public.risk_limit_checks;
--   drop table public.risk_limits;
--   drop function public.forget_risk_limit_read_marks();
--   drop function public.guard_risk_limit();
--   revoke usage on schema public from risk_monitor;
--   revoke risk_monitor from authenticator;
--   drop role risk_monitor;

-- ── the consented limit ─────────────────────────────────────────────────
create table if not exists public.risk_limits (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade default auth.uid(),
  portfolio_id uuid not null unique references public.portfolios (id) on delete cascade,
  -- Every stock, fund and coin falls by this much at once. A fall only: these
  -- accounts hold no short positions, so a rise can't break a loss limit.
  shock_pct numeric(5, 4) not null check (shock_pct between -0.95 and -0.01),
  max_loss_usd numeric(14, 2) not null check (max_loss_usd > 0 and max_loss_usd <= 1000000000),
  currency text not null default 'USD' check (currency = 'USD'),
  scope text not null default 'whole_account' check (scope = 'whole_account'),
  frequency text not null default 'each_close' check (frequency = 'each_close'),
  status text not null default 'active' check (status in ('active', 'paused')),
  version integer not null default 1,
  consented_at timestamptz not null default now(),
  -- The owner's last action. The job does not touch it.
  updated_at timestamptz not null default now(),
  -- The job's own note: nobody else takes this limit before then.
  claimed_until timestamptz
);

create index if not exists risk_limits_user_idx on public.risk_limits (user_id);

-- ── one row per check ───────────────────────────────────────────────────
create table if not exists public.risk_limit_checks (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  limit_id uuid not null references public.risk_limits (id) on delete cascade,
  user_id uuid not null,  -- the limit's owner, for row security; goes with the limit
  number integer not null check (number > 0),  -- 1, 2, 3 … within one limit
  rule_version integer not null,
  account_version uuid not null,
  method_version text not null check (length(method_version) between 1 and 80),
  -- The close the account was valued at. For 'unknown': the close looked for.
  session date not null,
  state text not null check (state in ('ok', 'at_limit', 'over', 'unknown')),
  loss_usd numeric(16, 2) check (loss_usd >= 0 and loss_usd < 1e13),
  limit_usd numeric(14, 2) not null,
  shock_pct numeric(5, 4) not null,
  reason text check (reason ~ '^[a-z_]{1,40}$'),
  blocked_by text[] not null default '{}' check (
    cardinality(blocked_by) <= 5 and length(array_to_string(blocked_by, ',', '')) <= 200
  ),
  change text not null check (change in (
    'first_check', 'no_change', 'reached_limit', 'went_over', 'still_over', 'over_again',
    'back_under', 'not_enough_data', 'limit_edited', 'method_changed'
  )),
  is_notice boolean not null,
  -- The portfolio was saved since the result this one is compared with, so the
  -- owner may have caused the change, not prices. Null: nothing to compare with.
  account_saved boolean,
  checked_at timestamptz not null default clock_timestamp(),
  unique (limit_id, number),
  -- The state is arithmetic, and a result without an amount is not one.
  check ((state = 'unknown') = (loss_usd is null)),
  check ((state = 'unknown') = (reason is not null)),
  check ((state = 'unknown') = (change = 'not_enough_data')),
  check (state <> 'ok' or loss_usd < limit_usd),
  check (state <> 'at_limit' or loss_usd = limit_usd),
  check (state <> 'over' or loss_usd > limit_usd)
);

-- However often the job runs: one result for one rule, account, close and
-- method. "Could not tell" is kept apart, so a price that arrives later the
-- same day can still be used.
create unique index if not exists risk_limit_checks_once_idx on public.risk_limit_checks
  (limit_id, rule_version, account_version, method_version, session, (state = 'unknown'));

-- ── when the job last finished a pass ───────────────────────────────────
create table if not exists public.risk_monitor_heartbeat (
  only_row boolean primary key default true check (only_row),
  session date not null,  -- the newest finished close when it ran
  reported_at timestamptz not null
);

-- ── who may do what ─────────────────────────────────────────────────────
alter table public.risk_limits enable row level security;
alter table public.risk_limit_checks enable row level security;
alter table public.risk_monitor_heartbeat enable row level security;

drop policy if exists risk_limits_select_own on public.risk_limits;
create policy risk_limits_select_own on public.risk_limits
  for select to authenticated using (user_id = auth.uid());
drop policy if exists risk_limits_insert_own on public.risk_limits;
create policy risk_limits_insert_own on public.risk_limits
  for insert to authenticated with check (
    user_id = auth.uid()
    and exists (select 1 from public.portfolios p
                where p.id = portfolio_id and p.user_id = auth.uid())
  );
drop policy if exists risk_limits_update_own on public.risk_limits;
create policy risk_limits_update_own on public.risk_limits
  for update to authenticated using (user_id = auth.uid()) with check (user_id = auth.uid());
drop policy if exists risk_limits_delete_own on public.risk_limits;
create policy risk_limits_delete_own on public.risk_limits
  for delete to authenticated using (user_id = auth.uid());

drop policy if exists risk_limit_checks_select_own on public.risk_limit_checks;
create policy risk_limit_checks_select_own on public.risk_limit_checks
  for select to authenticated using (user_id = auth.uid());

-- Says only whether the job is running; nothing about anyone's account.
drop policy if exists risk_monitor_heartbeat_select on public.risk_monitor_heartbeat;
create policy risk_monitor_heartbeat_select on public.risk_monitor_heartbeat
  for select to authenticated using (true);

revoke all on public.risk_limits, public.risk_limit_checks, public.risk_monitor_heartbeat
  from public, anon, authenticated;
grant select, delete on public.risk_limits to authenticated;
grant insert (portfolio_id, shock_pct, max_loss_usd, currency, scope, frequency)
  on public.risk_limits to authenticated;
grant update (shock_pct, max_loss_usd, status) on public.risk_limits to authenticated;
grant select on public.risk_limit_checks, public.risk_monitor_heartbeat to authenticated;

create or replace function public.guard_risk_limit()
returns trigger language plpgsql set search_path = '' as $$
declare
  v_rule_changed boolean;
begin
  if tg_op = 'INSERT' then
    new.version := 1;
    new.consented_at := now();
    new.updated_at := now();
    new.claimed_until := null;
    return new;
  end if;
  if (new.id, new.user_id, new.portfolio_id) is distinct from
     (old.id, old.user_id, old.portfolio_id) then
    raise exception 'risk_limit_identity' using errcode = 'P0001';
  end if;
  v_rule_changed := (new.shock_pct, new.max_loss_usd, new.currency, new.scope, new.frequency)
    is distinct from (old.shock_pct, old.max_loss_usd, old.currency, old.scope, old.frequency);
  new.version := old.version + v_rule_changed::integer;
  new.consented_at := case when v_rule_changed then now() else old.consented_at end;
  new.updated_at := old.updated_at;
  if v_rule_changed or new.status is distinct from old.status then
    new.updated_at := now();
    new.claimed_until := null;  -- a check of the old rule must not delay the new one
  end if;
  return new;
end;
$$;
drop trigger if exists risk_limits_guard on public.risk_limits;
create trigger risk_limits_guard before insert or update on public.risk_limits
  for each row execute function public.guard_risk_limit();

-- Read marks live with the other alerts' (0012), which know nothing of limits.
-- SECURITY DEFINER: when an account is deleted this runs as the auth service,
-- which has no rights on that table and would otherwise fail the deletion.
create or replace function public.forget_risk_limit_read_marks()
returns trigger language plpgsql security definer set search_path = '' as $$
begin
  delete from public.risk_alert_states s
  where s.user_id = old.user_id and s.portfolio_id = old.portfolio_id
    and starts_with(s.alert_key, 'risk_limit:');
  return null;
end;
$$;
drop trigger if exists risk_limits_forget_read_marks on public.risk_limits;
create trigger risk_limits_forget_read_marks after delete on public.risk_limits
  for each row execute function public.forget_risk_limit_read_marks();

-- ── the job's role ──────────────────────────────────────────────────────
-- No login and no rights of its own. The API gateway's role may become it when
-- a request carries a token that names it, signed with the project's secret.
do $$
begin
  if not exists (select 1 from pg_catalog.pg_roles where rolname = 'risk_monitor') then
    create role risk_monitor nologin;
  end if;
end;
$$;
grant risk_monitor to authenticator;
grant usage on schema public to risk_monitor;

-- ── take the next limits to check ───────────────────────────────────────
-- Due: active, and no result yet for this rule, account and method at
-- p_session. p_started_at is the value the first call of a pass returned, so a
-- pass meets each limit once. Returns what the loss depends on: no owner, name,
-- cash, loan, cost or broker account. Holdings that can't be read are null.
create or replace function public.risk_monitor_claim(
  p_session date, p_method text, p_started_at timestamptz, p_batch integer
)
returns table (
  limit_id uuid, rule_version integer, account_version uuid,
  shock_pct numeric, max_loss_usd numeric,
  holdings jsonb,
  last_check jsonb, last_known jsonb, was_over boolean, started_at timestamptz
)
language sql security definer set search_path = '' as $$
  with due as (
    select l.id
    from public.risk_limits l
    join public.portfolios p on p.id = l.portfolio_id and p.user_id = l.user_id
    where current_setting('role', true) = 'risk_monitor'
      and l.status = 'active'
      and (l.claimed_until is null
           or l.claimed_until < least(coalesce(p_started_at, now()), now()))
      and not exists (
        select 1 from public.risk_limit_checks c
        where c.limit_id = l.id and c.rule_version = l.version
          and c.account_version = p.comparison_revision
          and c.method_version = p_method and c.session >= p_session and c.state <> 'unknown')
    order by l.claimed_until nulls first, l.id
    limit greatest(1, least(p_batch, 50))
    for update of l skip locked
  ), claimed as (
    update public.risk_limits l set claimed_until = now() + interval '3 minutes'
    from due where l.id = due.id
    returning l.id, l.portfolio_id, l.version, l.shock_pct, l.max_loss_usd
  )
  select
    k.id, k.version, p.comparison_revision, k.shock_pct, k.max_loss_usd,
    -- CASE, not AND: jsonb_each fails on anything that is not an object, and one
    -- unreadable portfolio must not stop everybody else's check.
    case jsonb_typeof(p.holdings) when 'object' then (
      select case when bool_and(h.trimmed is not null) is false then null
                  else coalesce(jsonb_object_agg(h.key, h.trimmed), '{}'::jsonb) end
      from (
        select e.key, case jsonb_typeof(e.value) when 'object' then coalesce((
          select jsonb_object_agg(f.key, f.value) from jsonb_each(e.value) f
          where f.key in ('shares', 'asset_type', 'currency')), '{}'::jsonb) end as trimmed
        from jsonb_each(p.holdings) e) h)
    end,
    (select to_jsonb(x) from (
      select c.number, c.state, c.session, c.rule_version, c.account_version, c.method_version
      from public.risk_limit_checks c where c.limit_id = k.id
      order by c.number desc limit 1) x),
    (select to_jsonb(x) from (
      select c.number, c.state, c.session, c.rule_version, c.account_version, c.method_version
      from public.risk_limit_checks c where c.limit_id = k.id and c.state <> 'unknown'
      order by c.number desc limit 1) x),
    exists (select 1 from public.risk_limit_checks c
            where c.limit_id = k.id and c.rule_version = k.version and c.state = 'over'),
    coalesce(p_started_at, now())
  from claimed k
  join public.portfolios p on p.id = k.portfolio_id;
$$;

-- ── store one check, if it is still wanted ──────────────────────────────
-- Returns 'published', or why nothing was stored: 'revoked', 'paused',
-- 'rule_changed', 'account_changed', 'superseded' or 'duplicate'.
create or replace function public.risk_monitor_publish(
  p_limit_id uuid, p_rule_version integer, p_account_version uuid, p_previous_number integer,
  p_session date, p_method text, p_state text, p_loss_usd numeric,
  p_reason text, p_blocked_by text[], p_change text, p_is_notice boolean
)
returns text language plpgsql security definer set search_path = '' as $$
declare
  v_portfolio uuid;
  v_account uuid;
  v_limit public.risk_limits;
  v_last integer;
begin
  if current_setting('role', true) is distinct from 'risk_monitor' then
    raise exception 'risk_monitor only' using errcode = '42501';
  end if;
  select l.portfolio_id into v_portfolio from public.risk_limits l where l.id = p_limit_id;
  -- Portfolio first, then limit: the order in which a deletion locks them.
  select p.comparison_revision into v_account
    from public.portfolios p where p.id = v_portfolio for share;
  select l.* into v_limit from public.risk_limits l where l.id = p_limit_id for update;
  if not found then return 'revoked'; end if;
  if v_limit.status <> 'active' then return 'paused'; end if;
  if v_limit.version is distinct from p_rule_version then return 'rule_changed'; end if;
  if v_account is distinct from p_account_version then return 'account_changed'; end if;
  select coalesce(max(c.number), 0) into v_last
    from public.risk_limit_checks c where c.limit_id = p_limit_id;
  if v_last is distinct from p_previous_number then return 'superseded'; end if;

  insert into public.risk_limit_checks (
    limit_id, user_id, number, rule_version, account_version, method_version, session,
    state, loss_usd, limit_usd, shock_pct, reason, blocked_by, change, is_notice, account_saved
  ) values (
    p_limit_id, v_limit.user_id, v_last + 1, v_limit.version, v_account, p_method, p_session,
    p_state, p_loss_usd, v_limit.max_loss_usd, v_limit.shock_pct, p_reason,
    coalesce(p_blocked_by, '{}'), p_change, p_is_notice,
    (select c.account_version <> v_account from public.risk_limit_checks c
     where c.limit_id = p_limit_id and c.state <> 'unknown' order by c.number desc limit 1)
  ) on conflict do nothing;
  if not found then return 'duplicate'; end if;
  update public.risk_limits set claimed_until = clock_timestamp() where id = p_limit_id;
  return 'published';
end;
$$;

-- ── a pass is done ──────────────────────────────────────────────────────
create or replace function public.risk_monitor_report(p_session date)
returns void language sql security definer set search_path = '' as $$
  insert into public.risk_monitor_heartbeat (session, reported_at)
  select p_session, clock_timestamp()
  where current_setting('role', true) = 'risk_monitor'
  on conflict (only_row) do update
    set session = excluded.session, reported_at = excluded.reported_at;
$$;

-- Supabase grants new functions to its API roles by default; these are the job's.
revoke all on function public.guard_risk_limit() from public, anon, authenticated, service_role;
revoke all on function public.forget_risk_limit_read_marks()
  from public, anon, authenticated, service_role;
revoke all on function public.risk_monitor_claim(date, text, timestamptz, integer)
  from public, anon, authenticated, service_role;
revoke all on function public.risk_monitor_publish(
  uuid, integer, uuid, integer, date, text, text, numeric, text, text[], text, boolean
) from public, anon, authenticated, service_role;
revoke all on function public.risk_monitor_report(date)
  from public, anon, authenticated, service_role;
grant execute on function public.risk_monitor_claim(date, text, timestamptz, integer)
  to risk_monitor;
grant execute on function public.risk_monitor_publish(
  uuid, integer, uuid, integer, date, text, text, numeric, text, text[], text, boolean
) to risk_monitor;
grant execute on function public.risk_monitor_report(date) to risk_monitor;
