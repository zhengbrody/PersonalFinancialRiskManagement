/**
 * Public contract of the client-side broker-file import engine.
 *
 * Everything here is computed in the browser from a file the user picked;
 * nothing is uploaded. Other modules code against these shapes exactly.
 */

export type ImportFormat = "robinhood_activity" | "holdings_snapshot" | "unknown";

export type ImportedPosition = {
  ticker: string;
  shares: number;
  /** Per-share cost. `null` whenever it cannot be stated honestly. */
  avg_cost: number | null;
  cost_method: "diluted" | "reported" | "unknown";
  /** Remaining diluted cost in $ (buys − sells since the last full close). */
  invested: number | null;
  /** ISO yyyy-mm-dd. */
  first_trade: string | null;
  last_trade: string | null;
  trades: number;
};

export type ImportedOption = {
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  /** ISO yyyy-mm-dd. */
  expiry: string;
  side: "long" | "short";
  contracts: number;
  /** Premium per share paid (long) or received (short) for the open contracts. */
  avg_premium: number | null;
  opened: string | null;
};

export type ImportSummary = {
  /** CANDIDATE for "net contributed capital": Σ cash in − out. Not a balance. */
  net_deposits: number | null;
  dividends: number;
  interest: number;
  margin_interest: number;
  /** Paid by the broker for depositing or holding money there. */
  bonuses: number;
  fees: number;
  closed_tickers: string[];
  date_from: string | null;
  date_to: string | null;
  rows_total: number;
  rows_used: number;
  rows_skipped: number;
};

export type LedgerKind =
  | "buy"
  | "sell"
  | "option_buy_to_open"
  | "option_sell_to_close"
  | "option_sell_to_open"
  | "option_buy_to_close"
  | "option_expired"
  | "option_assigned"
  | "option_exercised"
  | "dividend"
  | "interest"
  | "margin_interest"
  | "bonus"
  | "fee"
  | "deposit"
  | "withdrawal"
  | "unapplied_change"
  | "shares_transferred_in"
  | "shares_transferred_out"
  | "split"
  | "share_grant";

/**
 * One dated event the importer read and used — the same rows the positions and
 * summary were built from, in a form that can be saved. `null` means the file
 * did not state it; nothing here is estimated.
 */
export type LedgerEvent = {
  /** ISO yyyy-mm-dd. */
  occurred_on: string;
  kind: LedgerKind;
  ticker: string | null;
  /** Shares or contracts. Signed only for `split` (a reverse split removes shares). */
  quantity: number | null;
  price: number | null;
  /**
   * Signed cash effect on the account: in is positive, out is negative. A
   * negative deposit is one that was cancelled or returned.
   */
  amount: number | null;
  option_type: "call" | "put" | null;
  strike: number | null;
  /** ISO yyyy-mm-dd. */
  expiry: string | null;
};

export type ImportWarning = {
  code: string;
  message: string;
  count?: number;
  tickers?: string[];
};

export type ImportResult = {
  format: ImportFormat;
  broker: string | null;
  positions: ImportedPosition[];
  options: ImportedOption[];
  /** `null` for holdings snapshots. */
  summary: ImportSummary | null;
  /** Dated events behind an activity file; empty for a holdings snapshot. */
  events: LedgerEvent[];
  warnings: ImportWarning[];
};

export type ImportOptions = { today?: Date };
