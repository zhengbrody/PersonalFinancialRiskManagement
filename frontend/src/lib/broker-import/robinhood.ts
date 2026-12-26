/**
 * Robinhood account-activity CSV → positions, open option legs and a summary.
 *
 * Cost basis is the "diluted cost" method: per ticker
 *   invested = Σ buy amounts − Σ sell amounts,  shares = Σ bought − Σ sold,
 *   avg_cost = invested / shares,
 * using the actual cash Amount of each trade (never price × quantity), so
 * dollar-based fractional buys reconcile to the cent. When shares return to
 * zero the round-trip is closed and the cost resets.
 *
 * An option's premium is what was paid (or received) for the contracts STILL
 * open, oldest closed first: maximum loss and break-even are worked out from
 * it, so the result of contracts already closed must not leak into it. Same
 * rule as the saved history's realized gains (ledger_performance.py), which is
 * also the only place gains are stated.
 *
 * What an activity file can NOT establish — and this module never claims —
 * is the current cash balance or margin loan: history may be partial, and
 * money spent on crypto leaves the account without a row here. `net_deposits`
 * is only a candidate for "net contributed capital".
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
/**
 * Cash moving between the account and the outside world. That includes the
 * owner's other Robinhood products: card cash back (XENT_CC) and the event
 * contracts account (FUTSWP) are not results of investing here.
 */
const CASH_FLOW = new Set([
  "ACH", "RTP", "DCF", "XENT", "XENT_CC", "ITRF", "FUTSWP", "ACATI", "ACATO",
]);
const MARGIN_INTEREST = new Set(["MINT"]);
/** Dividends, payments in lieu of them on lent shares, and fund gain payouts. */
const DIVIDENDS = new Set(["CDIV", "MDIV", "SCAP"]);
/** GMPC is the credit that offsets the GOLD fee. */
const FEES = new Set(["GOLD", "GMPC", "DTAX", "AFEE", "DFEE"]);
/** Shares granted at zero cost. */
const GRANTS = new Set(["REC", "GIFT"]);
/** Old shares out, new shares in: two rows on one day. */
const EXCHANGES = new Set(["SPR", "SXCH"]);
/** Share changes whose terms the file does not give in a form we can apply. */
const NOT_APPLIED = new Set(["CONV", "MRGS"]);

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
  trades: number;
  first: string | null;
  last: string | null;
  /** More was sold than this file ever shows being bought. */
  incomplete: boolean;
  /** The file does not say what these shares cost (a transfer, a conversion). */
  costUnknown: boolean;
};

/** Contracts opened on one day and the premium they moved. */
type Lot = { day: string; contracts: number; premium: number };

type OptionState = {
  underlying: string;
  option_type: "call" | "put";
  strike: number;
  expiry: string;
  /** Contracts still open on each side, oldest first. */
  long: Lot[];
  short: Lot[];
  /** More was closed than this file ever shows being opened. */
  incomplete: boolean;
};

const contractsIn = (lots: Lot[]): number =>
  tidy(lots.reduce((sum, lot) => sum + lot.contracts, 0));
/** Signed contracts: long > 0, short < 0. */
const netContracts = (o: OptionState): number => tidy(contractsIn(o.long) - contractsIn(o.short));

function openContracts(lots: Lot[], day: string, contracts: number, premium: number): void {
  const last = lots[lots.length - 1];
  if (last?.day !== day) {
    lots.push({ day, contracts, premium });
    return;
  }
  last.contracts = tidy(last.contracts + contracts);
  last.premium = tidy(last.premium + premium);
}

/** Take contracts from the oldest lots. False when there were not enough. */
function closeContracts(lots: Lot[], contracts: number): boolean {
  let left = contracts;
  while (left > EPS && lots.length > 0) {
    const lot = lots[0];
    const taken = Math.min(left, lot.contracts);
    lot.premium = tidy(lot.premium * (1 - taken / lot.contracts));
    lot.contracts = tidy(lot.contracts - taken);
    left = tidy(left - taken);
    if (lot.contracts < EPS) lots.shift();
  }
  return left <= EPS;
}

/** Rows of one day carry no time, so they are read in the order that can have
 * happened: a split takes effect before the day's trades, and a contract must
 * be open before it can close or expire. Same order as ledger_performance.py. */
function dayPhase(code: string): number {
  if (code === "SPL" || EXCHANGES.has(code)) return 0;
  if (OPTION_EVENT.has(code)) return 3;
  return code === "STC" || code === "BTC" ? 2 : 1;
}

/** Shares a row removes are written with a trailing `S` or a minus. */
const removesShares = (q: { negative: boolean; sFlag: boolean }): boolean => q.negative || q.sFlag;

/** Per exchange (code and ticker) on one day: shares taken out and put in. */
function exchangesOf(day: Row[]): Map<string, { out: number; in: number }> {
  const totals = new Map<string, { out: number; in: number }>();
  for (const row of day) {
    const qty = parseQuantity(row.quantity);
    if (!EXCHANGES.has(row.code) || !qty) continue;
    const key = `${row.code} ${row.instrument}`;
    const total = totals.get(key) ?? { out: 0, in: 0 };
    total[removesShares(qty) ? "out" : "in"] += qty.value;
    totals.set(key, total);
  }
  return totals;
}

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
  const unread = { rows: 0, in: 0, out: 0, codes: new Set<string>() };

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
  let bonuses = 0;
  let fees = 0;
  /** Tickers whose share count a reverse split or exchange changed. */
  const resized = new Set<string>();

  const stock = (ticker: string): StockState => {
    let s = stocks.get(ticker);
    if (!s) {
      s = {
        shares: 0,
        invested: 0,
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
  /** A position that returns to zero is closed: a re-entry starts a new cost. */
  const closeIfFlat = (s: StockState) => {
    if (Math.abs(s.shares) < EPS) {
      s.invested = 0;
      s.shares = 0;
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

  /**
   * A share change we cannot apply: the count and cost may both be wrong. The
   * saved history has to know, or it would work out a gain as if nothing had
   * happened to the holding.
   */
  const notApplied = (row: Row, ticker: string | null): LedgerEvent => {
    if (ticker) stock(ticker).costUnknown = true;
    warn.add(
      "conversion_review",
      "A merger, conversion or other change to these holdings could not be applied. Check their share counts against your broker.",
      ticker,
    );
    return ledgerEvent(row, "unapplied_change", { ticker, amount: parseMoney(row.amount) });
  };

  const applyRow = (
    row: Row,
    dayStocks: Set<string>,
    exchanges: Map<string, { out: number; in: number }>,
  ): Applied => {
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
        o = { ...spec, long: [], short: [], incomplete: false };
        contracts.set(key, o);
      }

      if (OPTION_TRADE.has(code)) {
        if (!qty || qty.value <= 0) {
          return unparsed();
        }
        const cash = tradeCash(row, qty.value, CONTRACT_MULTIPLIER);
        if (cash === null) {
          return unparsed();
        }
        if (code === "BTO") openContracts(o.long, row.date, qty.value, cash);
        else if (code === "STO") openContracts(o.short, row.date, qty.value, cash);
        else if (!closeContracts(code === "STC" ? o.long : o.short, qty.value)) o.incomplete = true;
        return ledgerEvent(row, OPTION_KIND[code], {
          ticker: spec.underlying,
          quantity: qty.value,
          amount: amount === null ? null : code === "BTO" || code === "BTC" ? -cash : cash,
          contract,
        });
      }

      // Expiry / assignment / exercise remove contracts without a premium. Only
      // a sold contract is assigned and only a bought one is exercised.
      const sold = code === "OASGN" || (code === "OEXP" && o.short.length > 0);
      const lots = sold ? o.short : o.long;
      if (lots.length === 0) {
        warn.add(
          "option_event_unmatched",
          "An option expiry, assignment or exercise had no matching open contract in this file (it was probably opened before the export starts).",
          spec.underlying,
        );
        return null;
      }
      if (!closeContracts(lots, qty && qty.value > 0 ? qty.value : contractsIn(lots))) o.incomplete = true;
      return ledgerEvent(row, OPTION_KIND[code], {
        ticker: spec.underlying,
        // Only the count the row states. What was closed can be inferred from what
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

    if (DIVIDENDS.has(code)) {
      if (amount === null) return unparsed();
      dividends = tidy(dividends + amount);
      return ledgerEvent(row, "dividend", { ticker, amount });
    }
    if (code === "INT" || code === "SLIP") {
      if (amount === null) return unparsed();
      interest = tidy(interest + amount);
      return ledgerEvent(row, "interest", { amount });
    }
    if (code === "GDBP" || (code === "MISC" && /\bbonus\b/i.test(row.description))) {
      if (amount === null) return unparsed();
      bonuses = tidy(bonuses + amount);
      return ledgerEvent(row, "bonus", { amount });
    }

    const movesShares = ticker && qty && qty.value > 0;
    // "Instant bank transfer - withdrawal fee" is a cost, not money taken out.
    if (FEES.has(code) || (CASH_FLOW.has(code) && !movesShares && /\b(withdrawal|transfer) fees?$/i.test(row.description))) {
      if (amount === null) return unparsed();
      fees = tidy(fees - amount);
      return ledgerEvent(row, "fee", { amount });
    }

    if (CASH_FLOW.has(code) || (GRANTS.has(code) && movesShares && removesShares(qty))) {
      if (movesShares) {
        // Shares moved in or out (or given away): their cost basis is not in
        // an activity file.
        const s = stock(ticker);
        const out = code === "ACATO" || removesShares(qty);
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
      // A cancelled or returned transfer undoes an earlier one. It keeps that
      // one's kind with the sign turned: money that never arrived was not
      // taken out, and must not count as put in.
      const undone = /\b(cancel|revers|returned)/i.test(row.description);
      return ledgerEvent(row, (amount > 0) !== undone ? "deposit" : "withdrawal", { amount });
    }

    if (code === "SPL" || EXCHANGES.has(code)) {
      if (!ticker || !qty || qty.value <= 0) {
        return unparsed();
      }
      if (code !== "SPL") {
        const { out, in: added } = exchanges.get(`${code} ${row.instrument}`)!;
        // Half an exchange says nothing about what the holding became.
        if (out === 0 || added === 0) return notApplied(row, ticker);
        // One for one: a new CUSIP for the same shares.
        if (Math.abs(out - added) < EPS) return USED;
        resized.add(ticker);
      }
      // Shares change, total cost does not. No close check: a reverse split
      // can pass through zero between its "remove" and "add" rows.
      const s = stock(ticker);
      const removes = removesShares(qty);
      s.shares = tidy(s.shares + (removes ? -qty.value : qty.value));
      touch(s, row.date);
      dayStocks.add(ticker);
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
    if (NOT_APPLIED.has(code)) return notApplied(row, ticker);

    unread.rows += 1;
    unread[(amount ?? 0) < 0 ? "out" : "in"] += Math.abs(amount ?? 0);
    unread.codes.add(code || "(blank)");
    // Whatever it is, it changed a holding.
    return movesShares ? notApplied(row, ticker) : null;
  };

  // Process one calendar day at a time. Oversold checks run at the END of a
  // day so that same-day rows in an ambiguous order cannot raise a false flag.
  for (let i = 0; i < rows.length; ) {
    const day: Row[] = [];
    const { date } = rows[i];
    for (; i < rows.length && rows[i].date === date; i++) day.push(rows[i]);
    const dayStocks = new Set<string>();
    const exchanges = exchangesOf(day);
    day.sort((a, b) => dayPhase(a.code) - dayPhase(b.code)); // stable
    for (const row of day) {
      const applied = applyRow(row, dayStocks, exchanges);
      if (applied === null) continue;
      if (applied === USED || applied.kind !== "unapplied_change") used += 1;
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
  }

  // ── Stocks ────────────────────────────────────────────────────────────
  const positions: ImportedPosition[] = [];
  const closedTickers: string[] = [];
  for (const ticker of [...stocks.keys()].sort()) {
    const s = stocks.get(ticker)!;
    const reliable = !s.incomplete && !s.costUnknown;

    if (s.incomplete) {
      warn.add(
        "history_incomplete",
        "More shares were sold than this file shows being bought, so the history starts mid-position. The cost and possibly the share count of these tickers cannot be established from it.",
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
      // Named only by a change we could not apply: never seen open here.
      if (s.first) closedTickers.push(ticker);
      continue;
    }

    if (resized.has(ticker)) {
      warn.add(
        "reverse_split_review",
        "A reverse split was applied as a share change at unchanged total cost. Check the resulting share count against your broker.",
        ticker,
      );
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
    });
  }

  // ── Options ───────────────────────────────────────────────────────────
  const todayIso = isoDay(today);
  const options: ImportedOption[] = [];
  for (const o of contracts.values()) {
    if (o.incomplete) {
      warn.add(
        "option_history_incomplete",
        "More option contracts were closed than this file shows being opened; those contracts were left out.",
        o.underlying,
      );
      continue;
    }
    const net = netContracts(o);
    if (Math.abs(net) < EPS) continue;
    if (o.expiry < todayIso) {
      warn.add(
        "option_expired_open",
        "Contracts past their expiry still looked open and were left out — the export probably predates the expiry being recorded.",
        o.underlying,
      );
      continue;
    }
    const contractsOpen = Math.abs(net);
    const lots = net > 0 ? o.long : o.short;
    const premium =
      lots.reduce((sum, lot) => sum + lot.premium, 0) / (contractsOpen * CONTRACT_MULTIPLIER);
    let avgPremium: number | null = null;
    if (o.long.length > 0 && o.short.length > 0) {
      // Bought and sold open contracts of one kind offset each other, and the
      // premium of what is left cannot be told from the result of what is not.
      warn.add(
        "option_flip_review",
        "An option position switched between bought and sold; its premium cannot be separated from the closing result and is left blank.",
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
      side: net > 0 ? "long" : "short",
      contracts: contractsOpen,
      avg_premium: avgPremium,
      opened: lots[0].day,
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
  if (unread.rows > 0) {
    const usd = (v: number) => v.toLocaleString("en-US", { style: "currency", currency: "USD" });
    warnings.push({
      code: "unknown_trans_code",
      message:
        `Left out: ${unread.rows} row${unread.rows === 1 ? "" : "s"} of a type we can't read yet ` +
        `(${[...unread.codes].sort().join(", ")}). They moved ${usd(unread.in)} into your account ` +
        `and ${usd(unread.out)} out of it.`,
      count: unread.rows,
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
    bonuses,
    fees,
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
