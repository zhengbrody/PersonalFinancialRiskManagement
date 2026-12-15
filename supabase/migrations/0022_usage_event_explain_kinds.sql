-- 0022 — admit 'risk_explain' and 'options_explain' in usage_events.kind.
--
-- WHY: the risk explanation has recorded its cost as kind='risk_explain' since
-- it shipped, and the CHECK (last widened in 0010) never allowed it. Every
-- insert was rejected (23514) and the fail-soft writer swallowed it, so the
-- owner cost view has never contained a single explanation. 'options_explain'
-- is the same surface for option books, recorded from this release on.
--
-- Both kinds are cost visibility only: libs/billing/usage.py UNCHARGED_KINDS
-- keeps them out of every user's budget.
--
-- SAFETY: constraint-widening only. No row is read, changed or deleted; every
-- existing row satisfies the wider check. Drop + add run in one transaction
-- (db-migrate.yml uses --single-transaction).

alter table public.usage_events
  drop constraint usage_events_kind_check;

alter table public.usage_events
  add constraint usage_events_kind_check
  check (
    kind in (
      'analysis',
      'chat',
      'tool_call',
      'anthropic_topup',
      'risk_explain',
      'options_explain'
    )
  );
