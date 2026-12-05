-- 0021 — Transaction ledger: the dated events behind a portfolio (trades,
-- cash in/out, dividends, interest, fees, option lifecycle), saved only when
-- the user opts in at import time.
--
-- Purely ADDITIVE (two new tables, three new functions; no existing data or
-- object is touched) and single-transaction safe. Applied via
-- .github/workflows/db-migrate.yml (psql --single-transaction -v ON_ERROR_STOP=1).
--
-- Design rules enforced HERE, in the database, not only in the API:
--   * Ownership: every row carries user_id; RLS admits only auth.uid()'s rows,
--     and an insert must also name a portfolio the caller owns.
--   * Append-only: there is no UPDATE policy or grant on either table. History
--     is corrected by deleting an import batch (which cascades) and importing
--     again — never by editing a row.
--   * Idempotent: re-importing a file stores nothing twice. The key is derived
--     in SQL from the event's own fields (never taken from the client).
--   * Bounded: at most 10,000 events per call and 50,000 per portfolio.
--   * No raw file, description text or broker account number is stored.
--
-- Rollback (both tables are leaves; nothing else depends on them):
--   drop function public.portfolio_transaction_summary(uuid);
--   drop function public.import_portfolio_transactions(uuid, text, jsonb);
--   drop function public.ledger_keyed_events(jsonb);
--   drop table public.portfolio_transactions;
--   drop table public.transaction_import_batches;

-- ── one row per accepted import ──────────────────────────────────────────
create table if not exists public.transaction_import_batches (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade default auth.uid(),
  portfolio_id uuid not null references public.portfolios (id) on delete cascade,
  source text not null check (source in ('robinhood_activity')),
  -- Span of the events this batch actually stored (duplicates excluded).
  date_from date not null,
  date_to date not null,
  rows_received integer not null check (rows_received between 1 and 10000),
  rows_stored integer not null check (rows_stored between 1 and 10000),
  created_at timestamptz not null default now(),
  check (date_from <= date_to),
  check (rows_stored <= rows_received)
);

create index if not exists transaction_import_batches_owner_idx
  on public.transaction_import_batches (user_id, portfolio_id, created_at desc);

-- ── one row per event ───────────────────────────────────────────────────
create table if not exists public.portfolio_transactions (
  id uuid primary key default pg_catalog.gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade default auth.uid(),
  portfolio_id uuid not null references public.portfolios (id) on delete cascade,
  batch_id uuid not null references public.transaction_import_batches (id) on delete cascade,
  occurred_on date not null check (occurred_on >= date '1970-01-01'),
  kind text not null check (kind in (
    'buy', 'sell',
    'option_buy_to_open', 'option_sell_to_close',
    'option_sell_to_open', 'option_buy_to_close',
    'option_expired', 'option_assigned', 'option_exercised',
    'dividend', 'interest', 'margin_interest', 'fee',
    'deposit', 'withdrawal',
    'shares_transferred_in', 'shares_transferred_out',
    'split', 'share_grant'
  )),
  ticker text check (ticker is null or ticker ~ '^[A-Z][A-Z0-9]{0,9}([.-][A-Z0-9]{1,4})?$'),
  -- Shares or contracts. Signed only for 'split' (a reverse split removes shares).
  quantity numeric(20, 8) check (quantity is null or abs(quantity) < 1e11),
  price numeric(18, 6) check (price is null or (price >= 0 and price < 1e11)),
  -- Signed cash effect on the account: money in is positive, money out negative.
  -- NULL when the event moved no cash (a split, a share transfer) or the
  -- source did not state it.
  amount numeric(16, 2) check (amount is null or abs(amount) < 1e13),
  option_type text check (option_type in ('call', 'put')),
  strike numeric(14, 4) check (strike is null or (strike > 0 and strike < 1e9)),
  expiry date,
  -- sha256 over the event's own fields plus its ordinal among identical events.
  event_key text not null check (event_key ~ '^[0-9a-f]{64}$'),
  created_at timestamptz not null default now(),
  unique (portfolio_id, event_key),
  -- An option event names its whole contract; nothing else names any of it.
  check (
    (starts_with(kind, 'option_') and option_type is not null and strike is not null
       and expiry is not null and ticker is not null)
    or
    (not starts_with(kind, 'option_') and option_type is null and strike is null
       and expiry is null)
  ),
  -- A trade has a positive size; a cash event has an amount; a security event has a ticker.
  -- A trade's amount may be NULL: some broker rows omit it, and an estimate
  -- (price x quantity) is never stored as if the file had stated it.
  check (kind not in ('buy', 'sell', 'option_buy_to_open', 'option_sell_to_close',
                      'option_sell_to_open', 'option_buy_to_close')
         or quantity > 0),
  check (kind not in ('dividend', 'interest', 'margin_interest', 'fee', 'deposit', 'withdrawal')
         or amount is not null),
  check (kind not in ('buy', 'sell', 'shares_transferred_in', 'shares_transferred_out',
                      'split', 'share_grant')
         or (ticker is not null and quantity is not null and quantity <> 0)),
  check (kind <> 'deposit' or amount > 0),
  check (kind <> 'withdrawal' or amount < 0)
);

create index if not exists portfolio_transactions_owner_date_idx
  on public.portfolio_transactions (user_id, portfolio_id, occurred_on);
create index if not exists portfolio_transactions_batch_idx
  on public.portfolio_transactions (batch_id);

-- ── row-level security ──────────────────────────────────────────────────
-- (drop-then-create so applying this file twice is safe)
alter table public.transaction_import_batches enable row level security;
alter table public.portfolio_transactions enable row level security;

drop policy if exists transaction_import_batches_select_own on public.transaction_import_batches;
create policy transaction_import_batches_select_own on public.transaction_import_batches
  for select using (auth.uid() = user_id);
drop policy if exists transaction_import_batches_insert_own on public.transaction_import_batches;
create policy transaction_import_batches_insert_own on public.transaction_import_batches
  for insert with check (
    auth.uid() = user_id
    and exists (select 1 from public.portfolios p
                where p.id = portfolio_id and p.user_id = auth.uid())
  );
drop policy if exists transaction_import_batches_delete_own on public.transaction_import_batches;
create policy transaction_import_batches_delete_own on public.transaction_import_batches
  for delete using (auth.uid() = user_id);

drop policy if exists portfolio_transactions_select_own on public.portfolio_transactions;
create policy portfolio_transactions_select_own on public.portfolio_transactions
  for select using (auth.uid() = user_id);
drop policy if exists portfolio_transactions_insert_own on public.portfolio_transactions;
create policy portfolio_transactions_insert_own on public.portfolio_transactions
  for insert with check (
    auth.uid() = user_id
    and exists (select 1 from public.portfolios p
                where p.id = portfolio_id and p.user_id = auth.uid())
    and exists (select 1 from public.transaction_import_batches b
                where b.id = batch_id and b.user_id = auth.uid()
                  and b.portfolio_id = portfolio_transactions.portfolio_id)
  );
-- No DELETE policy on events: a caller removes history by deleting its batch,
-- and the foreign key cascades. No UPDATE policy on either table.

revoke all on public.transaction_import_batches from anon, authenticated;
revoke all on public.portfolio_transactions from anon, authenticated;
grant select, insert, delete on public.transaction_import_batches to authenticated;
grant select, insert on public.portfolio_transactions to authenticated;

-- ── parse + key (pure) ──────────────────────────────────────────────────
-- Turns the submitted JSON array into typed rows and derives each event's key
-- from its own fields. Pure: it reads no table, so it is safe for anyone to
-- call and gives the same keys for the same input every time.
create or replace function public.ledger_keyed_events(p_events jsonb)
returns table (
  occurred_on date, kind text, ticker text, quantity numeric(20, 8),
  price numeric(18, 6), amount numeric(16, 2), option_type text,
  strike numeric(14, 4), expiry date, event_key text
)
language sql immutable security invoker set search_path = public, pg_temp as $$
  with parsed as (
    select
      e.n,
      (e.obj ->> 'occurred_on')::date as occurred_on,
      e.obj ->> 'kind' as kind,
      nullif(e.obj ->> 'ticker', '') as ticker,
      (e.obj ->> 'quantity')::numeric(20, 8) as quantity,
      (e.obj ->> 'price')::numeric(18, 6) as price,
      (e.obj ->> 'amount')::numeric(16, 2) as amount,
      nullif(e.obj ->> 'option_type', '') as option_type,
      (e.obj ->> 'strike')::numeric(14, 4) as strike,
      (e.obj ->> 'expiry')::date as expiry
    from pg_catalog.jsonb_array_elements(p_events) with ordinality as e(obj, n)
  ),
  canonical as (
    select p.*,
      -- Fixed-scale numerics make the text form stable across imports.
      pg_catalog.concat_ws('|',
        p.occurred_on::text, p.kind, coalesce(p.ticker, ''),
        coalesce(p.quantity::text, ''), coalesce(p.price::text, ''),
        coalesce(p.amount::text, ''), coalesce(p.option_type, ''),
        coalesce(p.strike::text, ''), coalesce(p.expiry::text, '')) as body
    from parsed p
  )
  select c.occurred_on, c.kind, c.ticker, c.quantity, c.price, c.amount,
         c.option_type, c.strike, c.expiry,
    -- Two genuinely identical events on one day (two equal buys) both count:
    -- the ordinal among identical events is part of the key, and any file
    -- covering that day contains the same number of them.
    pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
      c.body || '|' || (pg_catalog.row_number() over (partition by c.body order by c.n))::text,
      'UTF8')), 'hex')
  from canonical c;
$$;

revoke all on function public.ledger_keyed_events(jsonb) from public, anon;
grant execute on function public.ledger_keyed_events(jsonb) to authenticated;

-- ── atomic, idempotent import ───────────────────────────────────────────
-- Runs as the CALLER (security invoker), so every statement below is subject
-- to the policies above. One transaction: either the batch and all of its new
-- events are stored, or nothing is.
create or replace function public.import_portfolio_transactions(
  p_portfolio_id uuid,
  p_source text,
  p_events jsonb
)
returns table (batch_id uuid, rows_received integer, rows_stored integer, rows_duplicate integer)
language plpgsql security invoker set search_path = public, pg_temp as $$
declare
  v_uid uuid := auth.uid();
  v_received integer;
  v_stored integer;
  v_batch uuid;
  v_from date;
  v_to date;
  v_total bigint;
begin
  if v_uid is null then
    raise exception 'ledger_unauthenticated' using errcode = 'P0001';
  end if;
  if p_events is null or pg_catalog.jsonb_typeof(p_events) <> 'array' then
    raise exception 'ledger_invalid_events' using errcode = 'P0001';
  end if;
  v_received := pg_catalog.jsonb_array_length(p_events);
  if v_received < 1 or v_received > 10000 then
    raise exception 'ledger_invalid_events' using errcode = 'P0001';
  end if;
  if not exists (select 1 from public.portfolios p
                 where p.id = p_portfolio_id and p.user_id = v_uid) then
    raise exception 'ledger_portfolio_not_found' using errcode = 'P0001';
  end if;

  -- Serialize imports per portfolio: duplicate detection and the size cap are
  -- then exact, not racy. Released at transaction end.
  perform pg_catalog.pg_advisory_xact_lock(
    pg_catalog.hashtextextended('portfolio_ledger:' || p_portfolio_id::text, 0));

  if exists (select 1 from public.ledger_keyed_events(p_events) i
             where i.occurred_on is null or i.kind is null
                or i.occurred_on > (current_date + 1)) then
    raise exception 'ledger_invalid_events' using errcode = 'P0001';
  end if;

  select pg_catalog.count(*), pg_catalog.min(i.occurred_on), pg_catalog.max(i.occurred_on)
    into v_stored, v_from, v_to
  from public.ledger_keyed_events(p_events) i
  where not exists (select 1 from public.portfolio_transactions t
                    where t.portfolio_id = p_portfolio_id and t.event_key = i.event_key);

  if v_stored = 0 then
    -- Everything was already saved: an idempotent no-op, and no empty batch.
    return query select null::uuid, v_received, 0, v_received;
    return;
  end if;

  select pg_catalog.count(*) into v_total
  from public.portfolio_transactions t where t.portfolio_id = p_portfolio_id;
  if v_total + v_stored > 50000 then
    raise exception 'ledger_full' using errcode = 'P0001';
  end if;

  insert into public.transaction_import_batches
    (user_id, portfolio_id, source, date_from, date_to, rows_received, rows_stored)
  values (v_uid, p_portfolio_id, p_source, v_from, v_to, v_received, v_stored)
  returning id into v_batch;

  insert into public.portfolio_transactions
    (user_id, portfolio_id, batch_id, occurred_on, kind, ticker, quantity, price,
     amount, option_type, strike, expiry, event_key)
  select v_uid, p_portfolio_id, v_batch, i.occurred_on, i.kind, i.ticker, i.quantity,
         i.price, i.amount, i.option_type, i.strike, i.expiry, i.event_key
  from public.ledger_keyed_events(p_events) i
  where not exists (select 1 from public.portfolio_transactions t
                    where t.portfolio_id = p_portfolio_id and t.event_key = i.event_key);

  return query select v_batch, v_received, v_stored, v_received - v_stored;
end;
$$;

revoke all on function public.import_portfolio_transactions(uuid, text, jsonb) from public, anon;
grant execute on function public.import_portfolio_transactions(uuid, text, jsonb) to authenticated;

-- ── per-year totals, aggregated in the database ─────────────────────────
-- Aggregating here keeps a 50,000-row history off the wire. Runs as the
-- caller; RLS (and the explicit user filter) admit only their own rows.
create or replace function public.portfolio_transaction_summary(p_portfolio_id uuid)
returns table (year integer, kind text, events bigint, amount numeric,
               first_on date, last_on date)
language sql stable security invoker set search_path = public, pg_temp as $$
  select
    extract(year from t.occurred_on)::integer,
    t.kind,
    pg_catalog.count(*),
    pg_catalog.sum(t.amount),
    pg_catalog.min(t.occurred_on),
    pg_catalog.max(t.occurred_on)
  from public.portfolio_transactions t
  where t.portfolio_id = p_portfolio_id and t.user_id = auth.uid()
  group by 1, 2
  order by 1, 2;
$$;

revoke all on function public.portfolio_transaction_summary(uuid) from public, anon;
grant execute on function public.portfolio_transaction_summary(uuid) to authenticated;
