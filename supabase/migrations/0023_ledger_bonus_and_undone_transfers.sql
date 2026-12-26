-- 0023 — let the transaction ledger state three things it had to misstate.
--
-- WHY:
--   * A cancelled or returned bank transfer undoes an earlier one. It could only
--     be stored as the opposite kind: a deposit that bounced read as money the
--     owner took out, so "you put in" and "you took out" were both too large by
--     the same amount, and a return measured against deposits was too small. It
--     is now the same kind with the sign turned (deposit -500).
--   * 'bonus' is money the broker pays for depositing or keeping money there. It
--     is neither interest nor something the owner put in.
--   * 'unapplied_change' marks a merger or the like whose effect on a holding
--     the file does not give. Without a mark, gains and the account's return
--     were worked out as if nothing had happened to it.
--
-- SAFETY: constraint-widening only. No row is changed or deleted, and every
-- row the old checks admit satisfies the new ones. The constraint names
-- are the ones PostgreSQL generated for 0021; there is no "if exists", so an
-- unexpected name fails here and changes nothing (db-migrate.yml runs the file
-- in one transaction).
--
-- ORDER: apply before deploying the application. A browser that sends the new
-- events to a database without this has its whole import refused.
--
-- ROLLBACK: the old checks can be restored only while no bonus, no undone
-- transfer and no unapplied change has been saved.

alter table public.portfolio_transactions
  drop constraint portfolio_transactions_kind_check,
  drop constraint portfolio_transactions_check2,
  drop constraint portfolio_transactions_check5,
  drop constraint portfolio_transactions_check7,
  drop constraint portfolio_transactions_check8,
  add constraint portfolio_transactions_kind_check check (kind in (
    'buy', 'sell',
    'option_buy_to_open', 'option_sell_to_close',
    'option_sell_to_open', 'option_buy_to_close',
    'option_expired', 'option_assigned', 'option_exercised',
    'dividend', 'interest', 'margin_interest', 'bonus', 'fee',
    'deposit', 'withdrawal', 'unapplied_change',
    'shares_transferred_in', 'shares_transferred_out',
    'split', 'share_grant'
  )),
  add constraint portfolio_transactions_cash_states_amount check (
    kind not in ('dividend', 'interest', 'margin_interest', 'bonus', 'fee', 'deposit', 'withdrawal')
    or amount is not null
  ),
  add constraint portfolio_transactions_cash_names_nothing_else check (
    kind not in ('interest', 'margin_interest', 'bonus', 'fee', 'deposit', 'withdrawal')
    or (quantity is null and price is null and ticker is null)
  ),
  -- What the row says it did to the holding is exactly what is not known.
  add constraint portfolio_transactions_unapplied_states_no_size check (
    kind <> 'unapplied_change' or (quantity is null and price is null)
  ),
  add constraint portfolio_transactions_transfer_moves_cash check (
    kind not in ('deposit', 'withdrawal') or amount <> 0
  );
