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
  /** Closed round-trips of this ticker. */
  realized_pnl: number | null;
};

export type ImportedOption = {
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  /** ISO yyyy-mm-dd. */
  expiry: string;
  side: "long" | "short";
  contracts: number;
  /** Net premium per share paid (long) or received (short). */
  avg_premium: number | null;
  opened: string | null;
};

export type ImportSummary = {
  /** CANDIDATE for "net contributed capital": Σ cash in − out. Not a balance. */
  net_deposits: number | null;
  dividends: number;
  interest: number;
  margin_interest: number;
  fees: number;
  realized_pnl_stocks: number;
  realized_pnl_options: number;
  closed_tickers: string[];
  date_from: string | null;
  date_to: string | null;
  rows_total: number;
  rows_used: number;
  rows_skipped: number;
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
  warnings: ImportWarning[];
};

export type ImportOptions = { today?: Date };
