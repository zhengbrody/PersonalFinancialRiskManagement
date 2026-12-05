/**
 * Robinhood account-activity CSV → positions, open option legs and a summary.
 *
 * Cost basis is the "diluted cost" method: per ticker
 *   invested = Σ buy amounts − Σ sell amounts,  shares = Σ bought − Σ sold,
 *   avg_cost = invested / shares,
 * using the actual cash Amount of each trade (never price × quantity), so
 * dollar-based fractional buys reconcile to the cent. When shares return to
 * zero the round-trip is closed: realized P&L += −invested and the cost resets.
 *
 * What an activity file can NOT establish — and this module never claims —
 * is the current cash balance or margin loan: history may be partial, and
 * crypto / other accounts sit outside it. `net_deposits` is only a candidate
 * for "net contributed capital".
 */

import { isBlankRow } from "./csv";
import {
  EPS,
  Warnings,
  isoDay,
  parseDate,
  parseMoney,
  parseQuantity,
  parseTicker,
  tidy,
} from "./parse";
import type {
  ImportedOption,
  ImportedPosition,
  ImportResult,
  ImportSummary,
  ImportWarning,
  LedgerEvent,
  LedgerKind,
} from "./types";

const REQUIRED_HEADERS = ["activity date", "trans code", "amount"];
const CONTRACT_MULTIPLIER = 100;

const OPTION_TRADE = new Set(["BTO", "STC", "STO", "BTC"]);
const OPTION_EVENT = new Set(["OEXP", "OASGN", "OEXCS"]);
/** Cash moving between the account and the outside world. */
const CASH_FLOW = new Set(["ACH", "RTP", "DCF", "XENT", "ITRF", "ACATI", "ACATO"]);
const MARGIN_INTEREST = new Set(["MINT", "MRGS"]);
const FEES = new Set(["GOLD", "DTAX", "AFEE", "DFEE"]);
/** Shares granted at zero cost. */
const GRANTS = new Set(["REC", "GIFT"]);

const OPTION_KIND: Record<string, LedgerKind> = {
  BTO: "option_buy_to_open",
  STC: "option_sell_to_close",
  STO: "option_sell_to_open",
  BTC: "option_buy_to_close",
  OEXP: "option_expired",
  OASGN: "option_assigned",
  OEXCS: "option_exercised",
};

/**
 * Whether the ledger can hold this event: not dated in the future, and with a
 * size that survived rounding (a trade of a billionth of a share rounds to 0).
 */
function recordable(event: LedgerEvent, latestDay: string): boolean {
  return event.occurred_on <= latestDay && event.quantity !== 0;
}

/** The row was used, but states nothing that can be recorded as an event. */
const USED = Symbol("used");
type Applied = LedgerEvent | typeof USED | null;

function places(x: number, digits: number): number {
  const f = 10 ** digits;
  const r = Math.round(x * f) / f;
  return r === 0 ? 0 : r;
}

/**
 * The event a used row stands for. Values are rounded to what a ledger keeps
 * (8 dp of quantity, 6 of price, cents of cash) so the same row always yields
 * the same event.
 */
function ledgerEvent(
  row: Row,
  kind: LedgerKind,
  f: {
    ticker?: string | null;
    quantity?: number | null;
    amount?: number | null;
    contract?: { option_type: "call" | "put"; strike: number; expiry: string };
  },
): LedgerEvent {
  const price = parseMoney(row.price);
  const security = f.ticker != null && f.quantity != null;
  return {
    occurred_on: row.date,
    kind,
    ticker: f.ticker ?? null,
    quantity: f.quantity == null ? null : places(f.quantity, 8),
    // A price belongs to a security event; a cash row's price cell is noise.
    price: security && price !== null ? places(Math.abs(price), 6) : null,
    amount: f.amount == null ? null : places(f.amount, 2),
    option_type: f.contract?.option_type ?? null,
    strike: f.contract ? places(f.contract.strike, 4) : null,
    expiry: f.contract?.expiry ?? null,
  };
}

type Cols = {
  date: number;
  instrument: number;
  description: number;
  code: number;
  quantity: number;
  price: number;
  amount: number;
};

type Row = {
  date: string;
  instrument: string;
  description: string;
  code: string;
  quantity: string;
  price: string;
  amount: string;
};

type StockState = {
  shares: number;
  invested: number;
  realized: number;
  trades: number;
  first: string | null;
  last: string | null;
  /** More was sold than this file ever shows being bought. */
  incomplete: boolean;
  /** Shares arrived by transfer; their cost is not in the file. */
  costUnknown: boolean;
};

type OptionState = {
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  expiry: string;
  /** Signed contracts: long > 0, short < 0. */
  net: number;
  /** Signed cash: premium paid is negative, premium received positive. */
  cash: number;
  bto: number;
  stc: number;
  sto: number;
  btc: number;
  opened: string | null;
  realized: number;
  incomplete: boolean;
  flipped: boolean;
};

/** Locate the activity header within the first rows; null when absent. */
export function findRobinhoodHeader(
  rows: string[][],
): { index: number; cols: Cols } | null {
  const limit = Math.min(rows.length, 50);
  for (let i = 0; i < limit; i++) {
    const h = rows[i].map((c) => c.trim().toLowerCase());
    if (!REQUIRED_HEADERS.every((r) => h.includes(r))) continue;
    return {
      index: i,
      cols: {
        date: h.indexOf("activity date"),
        instrument: h.indexOf("instrument"),
        description: h.indexOf("description"),
        code: h.indexOf("trans code"),
        quantity: h.indexOf("quantity"),
        price: h.indexOf("price"),
        amount: h.indexOf("amount"),
      },
    };
  }
  return null;
}

const OPTION_DESC_RE =
  /([A-Za-z][A-Za-z0-9.\-]*)\s+(\d{1,2}\/\d{1,2}\/\d{2,4})\s+(call|put)\s+\$?\s*([\d,]*\.?\d+)/i;

function parseOptionDescription(
  description: string,
  instrument: string,
): Pick<OptionState, "underlying" | "option_type" | "strike" | "expiry"> | null {
  const m = OPTION_DESC_RE.exec(description.replace(/\s+/g, " "));
  if (!m) return null;
  const underlying = parseTicker(instrument) ?? parseTicker(m[1]);
  const expiry = parseDate(m[2]);
  const strike = Number(m[4].replace(/,/g, ""));
  if (!underlying || !expiry || !Number.isFinite(strike) || strike <= 0) return null;
  return {
    underlying,
    expiry,
    option_type: m[3].toLowerCase() === "call" ? "call" : "put",
    strike,
  };
}

function cell(row: string[], i: number): string {
  return i >= 0 ? (row[i] ?? "").trim() : "";
}

/**
 * Put rows in chronological order. Robinhood exports newest-first, so the
 * file order is reversed (keeping same-day rows in execution order) and then
 * stably sorted by date; an oldest-first file is left in its own order.
 * A file whose first and last rows share a date gives no direction to detect
 * and is read as newest-first.
 */
function chronological(rows: Row[]): Row[] {
  if (rows.length < 2) return rows.slice();
  const newestFirst = rows[0].date >= rows[rows.length - 1].date;
  const ordered = newestFirst ? rows.slice().reverse() : rows.slice();
  return ordered
    .map((row, i) => ({ row, i }))
    .sort((a, b) => (a.row.date < b.row.date ? -1 : a.row.date > b.row.date ? 1 : a.i - b.i))
    .map((x) => x.row);
}

export function importRobinhoodActivity(
  table: string[][],
  header: { index: number; cols: Cols },
  today: Date,
): ImportResult {
  const { cols } = header;
  const warn = new Warnings();
  const unknownCodes = new Map<string, number>();

  // Only rows with a real activity date are transactions; the blank line and
  // the free-text disclaimer at the end of the export are not counted.
  const raw: Row[] = [];
  let skippedUndated = 0;
  for (let i = header.index + 1; i < table.length; i++) {
    const r = table[i];
    if (isBlankRow(r)) continue;
    const date = parseDate(cell(r, cols.date));
    if (!date) {
      // The trailing disclaimer has no trans code. A row that HAS one but an
      // unreadable date is a transaction we are dropping: say so.
      if (cell(r, cols.code).trim() !== "") {
        warn.add(
          "row_unparsed",
          "Some rows had a date that could not be read and were skipped — shares for the affected holdings may be understated.",
          parseTicker(cell(r, cols.instrument)),
        );
        skippedUndated += 1;
      }
      continue;
    }
    raw.push({
      date,
      instrument: cell(r, cols.instrument),
      description: cell(r, cols.description),
      code: cell(r, cols.code).toUpperCase(),
      quantity: cell(r, cols.quantity),
      price: cell(r, cols.price),
      amount: cell(r, cols.amount),
    });
  }
  const rows = chronological(raw);

  const stocks = new Map<string, StockState>();
  const contracts = new Map<string, OptionState>();
  let used = 0;
  /** One per used row, in chronological order. */
  const events: LedgerEvent[] = [];
  // The ledger accepts nothing dated after tomorrow (a day of slack for time zones).
  const latestDay = isoDay(new Date(today.getTime() + 86_400_000));
  let netDeposits: number | null = null;
  let dividends = 0;
  let interest = 0;
  let marginInterest = 0;
  let fees = 0;

  const stock = (ticker: string): StockState => {
    let s = stocks.get(ticker);
    if (!s) {
      s = {
        shares: 0,
        invested: 0,
        realized: 0,
        trades: 0,
        first: null,
        last: null,
        incomplete: false,
        costUnknown: false,
      };
      stocks.set(ticker, s);
    }
    return s;
  };
  const touch = (s: StockState, date: string) => {
    if (!s.first) s.first = date;
    s.last = date;
  };
  /** A position that returns to zero is closed: book P&L, reset the cost. */
  const closeIfFlat = (s: StockState) => {
    if (Math.abs(s.shares) < EPS) {
      s.realized = tidy(s.realized - s.invested);
      s.invested = 0;
      s.shares = 0;
    }
  };
  const closeContractIfFlat = (o: OptionState) => {
    if (Math.abs(o.net) < EPS) {
      o.realized = tidy(o.realized + o.cash);
      o.cash = 0;
      o.net = 0;
      o.opened = null;
    }
  };

  /** Cash of a trade: the Amount column, else price × quantity (flagged). */
  const tradeCash = (row: Row, qty: number, multiplier: number): number | null => {
    const amount = parseMoney(row.amount);
    if (amount !== null) return Math.abs(amount);
    const price = parseMoney(row.price);
    if (price === null) return null;
    warn.add(
      "amount_missing",
      "Some trades had no Amount, so price × quantity was used; fees on those trades are not reflected.",
      parseTicker(row.instrument),
    );
    return Math.abs(price) * qty * multiplier;
  };

  const unparsed = (): null => {
    warn.add(
      "row_unparsed",
      "Some rows were missing a ticker, quantity or amount and were skipped.",
    );
    return null;
  };

  const applyRow = (row: Row, dayStocks: Set<string>, dayContracts: Set<string>): Applied => {
    const { code } = row;
    const amount = parseMoney(row.amount);
    const qty = parseQuantity(row.quantity);
    const ticker = parseTicker(row.instrument);

    if (code === "BUY" || code === "SELL") {
      if (!ticker || !qty || qty.value <= 0) {
        return unparsed();
      }
      const cash = tradeCash(row, qty.value, 1);
      if (cash === null) {
        return unparsed();
      }
      const s = stock(ticker);
      if (code === "BUY") {
        s.shares = tidy(s.shares + qty.value);
        s.invested = tidy(s.invested + cash);
      } else {
        s.shares = tidy(s.shares - qty.value);
        s.invested = tidy(s.invested - cash);
      }
      s.trades += 1;
      touch(s, row.date);
      closeIfFlat(s);
      dayStocks.add(ticker);
      return ledgerEvent(row, code === "BUY" ? "buy" : "sell", {
        ticker,
        quantity: qty.value,
        // Only what the file states: a cash figure derived from price ×
        // quantity (flagged above) is an estimate and is not recorded.
        amount: amount === null ? null : code === "BUY" ? -cash : cash,
      });
    }

    if (OPTION_TRADE.has(code) || OPTION_EVENT.has(code)) {
      const spec = parseOptionDescription(row.description, row.instrument);
      if (!spec) {
        warn.add(
          "option_unparsed",
          "Some option rows did not describe a contract (underlying, expiry, type, strike) and were skipped.",
          ticker,
        );
        return null;
      }
      const contract = {
        option_type: spec.option_type,
        strike: spec.strike,
        expiry: spec.expiry,
      };
      const key = `${spec.underlying}|${spec.expiry}|${spec.option_type}|${spec.strike}`;
      let o = contracts.get(key);
      if (!o) {
        o = {
          ...spec,
          net: 0,
          cash: 0,
          bto: 0,
          stc: 0,
          sto: 0,
          btc: 0,
          opened: null,
          realized: 0,
          incomplete: false,
          flipped: false,
        };
        contracts.set(key, o);
      }
      dayContracts.add(key);

      if (OPTION_TRADE.has(code)) {
        if (!qty || qty.value <= 0) {
          return unparsed();
        }
        const cash = tradeCash(row, qty.value, CONTRACT_MULTIPLIER);
        if (cash === null) {
          return unparsed();
        }
        if (Math.abs(o.net) < EPS) o.opened = row.date;
        const before = o.net;
        if (code === "BTO") {
          o.net = tidy(o.net + qty.value);
          o.cash = tidy(o.cash - cash);
          o.bto += qty.value;
        } else if (code === "STC") {
          o.net = tidy(o.net - qty.value);
          o.cash = tidy(o.cash + cash);
          o.stc += qty.value;
        } else if (code === "STO") {
          o.net = tidy(o.net - qty.value);
          o.cash = tidy(o.cash + cash);
          o.sto += qty.value;
        } else {
          o.net = tidy(o.net + qty.value);
          o.cash = tidy(o.cash - cash);
          o.btc += qty.value;
        }
        if (before * o.net < 0) {
          // One trade took the contract from long to short (or back). The cash
          // then mixes a closing P&L with the new leg's premium and the two
          // cannot be separated, so the premium is withheld rather than shown.
          o.flipped = true;
          o.opened = row.date;
        }
        closeContractIfFlat(o);
        return ledgerEvent(row, OPTION_KIND[code], {
          ticker: spec.underlying,
          quantity: qty.value,
          amount: amount === null ? null : code === "BTO" || code === "BTC" ? -cash : cash,
          contract,
        });
      }

      // Expiry / assignment / exercise remove contracts without a premium.
      const wrongSide =
        (code === "OASGN" && o.net > 0) || (code === "OEXCS" && o.net < 0);
      if (Math.abs(o.net) < EPS || wrongSide) {
        warn.add(
          "option_event_unmatched",
          "An option expiry, assignment or exercise had no matching open contract in this file (it was probably opened before the export starts).",
          spec.underlying,
        );
        return null;
      }
      const open = Math.abs(o.net);
      const closing = qty && qty.value > 0 ? Math.min(qty.value, open) : open;
      o.net = tidy(o.net > 0 ? o.net - closing : o.net + closing);
      if (amount !== null) o.cash = tidy(o.cash + amount);
      closeContractIfFlat(o);
      return ledgerEvent(row, OPTION_KIND[code], {
        ticker: spec.underlying,
        // Only the count the row states. `closing` can be inferred from what
        // this file happens to show as open, which another export of the
        // same account may show differently.
        quantity: qty && qty.value > 0 ? qty.value : null,
        amount,
        contract,
      });
    }

    // Described as margin interest → margin interest, whatever the code.
    if (MARGIN_INTEREST.has(code) || /margin interest/i.test(row.description)) {
      if (amount === null) {
        return unparsed();
      }
      marginInterest = tidy(marginInterest - amount);
      return ledgerEvent(row, "margin_interest", { amount });
    }

    if (code === "CDIV") {
      if (amount === null) return unparsed();
      dividends = tidy(dividends + amount);
      return ledgerEvent(row, "dividend", { ticker, amount });
    }
    if (code === "INT" || code === "SLIP") {
      if (amount === null) return unparsed();
      interest = tidy(interest + amount);
      return ledgerEvent(row, "interest", { amount });
    }
    if (FEES.has(code)) {
      if (amount === null) return unparsed();
      fees = tidy(fees - amount);
      return ledgerEvent(row, "fee", { amount });
    }

    if (CASH_FLOW.has(code)) {
      if (ticker && qty && qty.value > 0) {
        // Shares moved in or out: their cost basis is not in an activity file.
        const s = stock(ticker);
        const out = code === "ACATO" || qty.negative || qty.sFlag;
        s.shares = tidy(s.shares + (out ? -qty.value : qty.value));
        s.costUnknown = true;
        touch(s, row.date);
        dayStocks.add(ticker);
        warn.add(
          "transfer_cost_unknown",
          "Shares were transferred in or out; an activity file does not carry their cost basis, so average cost is left blank.",
          ticker,
        );
        return ledgerEvent(row, out ? "shares_transferred_out" : "shares_transferred_in", {
          ticker,
          quantity: qty.value,
        });
      }
      if (amount === null) {
        return unparsed();
      }
      netDeposits = tidy((netDeposits ?? 0) + amount);
      // A zero-dollar transfer moves nothing: used, but not an event.
      if (places(amount, 2) === 0) return USED;
      return ledgerEvent(row, amount > 0 ? "deposit" : "withdrawal", { amount });
    }

    if (code === "SPL" || code === "SPR") {
      if (!ticker || !qty || qty.value <= 0) {
        return unparsed();
      }
      // Shares change, total cost does not. No close check: a reverse split
      // can pass through zero between its "remove" and "add" rows.
      const s = stock(ticker);
      const removes = qty.negative || qty.sFlag;
      s.shares = tidy(s.shares + (removes ? -qty.value : qty.value));
      touch(s, row.date);
      dayStocks.add(ticker);
      if (code === "SPR") {
        warn.add(
          "reverse_split_review",
          "A reverse split was applied as a share change at unchanged total cost. Check the resulting share count against your broker.",
          ticker,
        );
      }
      return ledgerEvent(row, "split", {
        ticker,
        quantity: removes ? -qty.value : qty.value,
      });
    }

    if (GRANTS.has(code)) {
      if (!ticker || !qty || qty.value <= 0) {
        return unparsed();
      }
      const s = stock(ticker);
      s.shares = tidy(s.shares + qty.value);
      touch(s, row.date);
      dayStocks.add(ticker);
      return ledgerEvent(row, "share_grant", { ticker, quantity: qty.value });
    }

    if (code === "MISC") {
      warn.add(
        "misc_cash_ignored",
        "Miscellaneous cash adjustments were not assigned to any total.",
      );
      return null;
    }
    if (code === "CONV") {
      warn.add(
        "conversion_review",
        "Security conversions were not applied; check the share count of the affected holdings.",
        ticker,
      );
      return null;
    }

    unknownCodes.set(code || "(blank)", (unknownCodes.get(code || "(blank)") ?? 0) + 1);
    return null;
  };

  // Process one calendar day at a time. Oversold checks run at the END of a
  // day so that same-day rows in an ambiguous order cannot raise a false flag.
  for (let i = 0; i < rows.length; ) {
    const day = rows[i].date;
    const dayStocks = new Set<string>();
    const dayContracts = new Set<string>();
    for (; i < rows.length && rows[i].date === day; i++) {
      const applied = applyRow(rows[i], dayStocks, dayContracts);
      if (applied === null) continue;
      used += 1;
      if (applied === USED) continue;
      if (recordable(applied, latestDay)) {
        events.push(applied);
      } else {
        warn.add(
          "history_event_omitted",
          "Some rows could not be recorded as transactions (a future date, or a size too small to record). They still count toward your positions, but saved history would not include them.",
          applied.ticker,
        );
      }
    }
    for (const t of dayStocks) {
      const s = stocks.get(t)!;
      if (s.shares < -EPS) s.incomplete = true;
    }
    for (const k of dayContracts) {
      const o = contracts.get(k)!;
      if (o.stc > o.bto + EPS || o.btc > o.sto + EPS) o.incomplete = true;
    }
  }

  // ── Stocks ────────────────────────────────────────────────────────────
  const positions: ImportedPosition[] = [];
  const closedTickers: string[] = [];
  let realizedStocks = 0;
  for (const ticker of [...stocks.keys()].sort()) {
    const s = stocks.get(ticker)!;
    const reliable = !s.incomplete && !s.costUnknown;
    if (reliable) realizedStocks = tidy(realizedStocks + s.realized);

    if (s.incomplete) {
      warn.add(
        "history_incomplete",
        "More shares were sold than this file shows being bought, so the history starts mid-position. Cost, realized P&L and possibly the share count for these tickers cannot be established from it.",
        ticker,
      );
    }
    if (s.shares < -EPS) {
      warn.add(
        "short_position",
        "A net short share balance was not imported (it is either a short position or a history that starts mid-position).",
        ticker,
      );
      continue;
    }
    if (Math.abs(s.shares) < EPS) {
      closedTickers.push(ticker);
      continue;
    }

    let avgCost: number | null = null;
    if (reliable) {
      const per = s.invested / s.shares;
      if (Number.isFinite(per) && per > 0) {
        avgCost = tidy(per);
      } else {
        warn.add(
          "nonpositive_cost",
          "Sales have already returned more than was paid in, so the diluted cost is zero or negative; average cost is left blank rather than shown as a negative number.",
          ticker,
        );
      }
    }
    positions.push({
      ticker,
      shares: s.shares,
      avg_cost: avgCost,
      cost_method: reliable ? "diluted" : "unknown",
      invested: reliable ? s.invested : null,
      first_trade: s.first,
      last_trade: s.last,
      trades: s.trades,
      realized_pnl: reliable ? s.realized : null,
    });
  }

  // ── Options ───────────────────────────────────────────────────────────
  const todayIso = isoDay(today);
  const options: ImportedOption[] = [];
  let realizedOptions = 0;
  for (const o of contracts.values()) {
    if (o.incomplete) {
      warn.add(
        "option_history_incomplete",
        "More option contracts were closed than this file shows being opened; those contracts were left out.",
        o.underlying,
      );
      continue;
    }
    realizedOptions = tidy(realizedOptions + o.realized);
    if (Math.abs(o.net) < EPS) continue;
    if (o.expiry < todayIso) {
      warn.add(
        "option_expired_open",
        "Contracts past their expiry still looked open and were left out — the export probably predates the expiry being recorded.",
        o.underlying,
      );
      continue;
    }
    const contractsOpen = Math.abs(o.net);
    const premium = (o.net > 0 ? -o.cash : o.cash) / (contractsOpen * CONTRACT_MULTIPLIER);
    let avgPremium: number | null = null;
    if (o.flipped) {
      warn.add(
        "option_flip_review",
        "An option position switched between bought and sold in a single trade; its premium cannot be separated from the closing result and is left blank.",
        o.underlying,
      );
    } else if (Number.isFinite(premium) && premium > 0) {
      avgPremium = tidy(premium);
    } else {
      warn.add(
        "option_premium_unavailable",
        "The net premium of an open option leg could not be derived and is left blank.",
        o.underlying,
      );
    }
    options.push({
      underlying: o.underlying,
      option_type: o.option_type,
      strike: o.strike,
      expiry: o.expiry,
      side: o.net > 0 ? "long" : "short",
      contracts: contractsOpen,
      avg_premium: avgPremium,
      opened: o.opened,
    });
  }
  options.sort(
    (a, b) =>
      a.underlying.localeCompare(b.underlying) ||
      a.expiry.localeCompare(b.expiry) ||
      a.strike - b.strike ||
      a.option_type.localeCompare(b.option_type),
  );

  const warnings: ImportWarning[] = warn.list();
  for (const code of [...unknownCodes.keys()].sort()) {
    const count = unknownCodes.get(code)!;
    warnings.push({
      code: "unknown_trans_code",
      message: `Transaction code "${code}" is not recognised; ${count} row${count === 1 ? " was" : "s were"} skipped rather than guessed.`,
      count,
    });
  }
  if (rows.length === 0) {
    warnings.push({
      code: "no_rows",
      message: "The file has an activity header but no dated transactions.",
    });
  }

  const summary: ImportSummary = {
    net_deposits: netDeposits,
    dividends,
    interest,
    margin_interest: marginInterest,
    fees,
    realized_pnl_stocks: realizedStocks,
    realized_pnl_options: realizedOptions,
    closed_tickers: closedTickers,
    date_from: rows.length ? rows[0].date : null,
    date_to: rows.length ? rows[rows.length - 1].date : null,
    rows_total: rows.length + skippedUndated,
    rows_used: used,
    rows_skipped: rows.length + skippedUndated - used,
  };

  return {
    format: "robinhood_activity",
    broker: "Robinhood",
    positions,
    options,
    summary,
    events,
    warnings,
  };
}
