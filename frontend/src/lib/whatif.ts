/**
 * Turns what the user typed into a comparison request, and back into words.
 * No risk math here: both sides of every comparison are computed on the server.
 * Amounts are whole cents, and an empty field is never zero.
 */

import type { AccountComparison, Funding, PlanResult, UserPlan } from "@/lib/account-schemas";
import { anyCoin, everyHolding, tickerLabel } from "@/lib/crypto-assets";

type HoldingEntry = Record<string, unknown>;

const kindOf = (h: HoldingEntry | undefined) =>
  String(h?.asset_type ?? "public_security").toLowerCase();

/** Stocks and funds the user can change here. Options and cash are not rows. */
export function equityTickersFromHoldings(
  holdings: Record<string, HoldingEntry> | undefined,
): string[] {
  const out: string[] = [];
  for (const [ticker, h] of Object.entries(holdings ?? {})) {
    if (kindOf(h) === "option" || kindOf(h) === "cash") continue;
    const shares = Number(h?.shares);
    if (!Number.isFinite(shares) || shares <= 0) continue;
    out.push(ticker.toUpperCase());
  }
  return out;
}

/** What cannot be edited here, counted by kind so the page can name it. */
export function nonEquitySummary(holdings: Record<string, HoldingEntry> | undefined): {
  optionCount: number;
  cashCount: number;
  hasNonEquity: boolean;
} {
  let optionCount = 0;
  let cashCount = 0;
  for (const h of Object.values(holdings ?? {})) {
    if (kindOf(h) === "option") optionCount += 1;
    else if (kindOf(h) === "cash") cashCount += 1;
  }
  return { optionCount, cashCount, hasNonEquity: optionCount + cashCount > 0 };
}

/** Quick adjust for a typed value, to the cent. Text that is not an amount stays. */
export function scaleValue(value: string, factor: number): string {
  const typed = parseCents(value, { allowZero: false });
  return typed.ok ? String(Math.round(typed.cents * factor) / 100) : value;
}

export type ParsedAmount = { ok: true; cents: number } | { ok: false; error: string };

const MAX_CENTS = 100_000_000 * 100;

export function parseCents(text: string, opts: { allowZero: boolean }): ParsedAmount {
  const clean = text.trim().replace(/^\$\s*/, "");
  if (clean === "") return { ok: false, error: "Enter an amount." };
  const match = /^(\d+|\d{1,3}(?:,\d{3})+)?(?:\.(\d*))?$/.exec(clean);
  if (!match || (!match[1] && !match[2])) {
    return { ok: false, error: "Enter an amount in dollars, such as 1,250.50." };
  }
  const fraction = match[2] ?? "";
  if (fraction.length > 2) return { ok: false, error: "Use at most two decimals." };
  const cents =
    Number((match[1] ?? "0").replaceAll(",", "")) * 100 + Number(fraction.padEnd(2, "0") || "0");
  if (!Number.isSafeInteger(cents) || cents > MAX_CENTS) {
    return { ok: false, error: "That amount is too large to test." };
  }
  if (cents === 0 && !opts.allowZero) {
    return { ok: false, error: "Enter an amount greater than zero." };
  }
  return { ok: true, cents };
}

/** A server figure as the text a user could have typed. */
export const toAmountText = (usd: number) => String(Math.round(usd * 100) / 100);

const TICKER = /^[A-Z][A-Z0-9.-]{0,11}$/;
const normalTicker = (raw: string) => raw.trim().toUpperCase();

export type Side = "sell" | "buy";
/** `other`: the user is typing a ticker they do not hold yet. */
export type ChangeRow = { side: Side | null; ticker: string; amount: string; other: boolean };
export type OptionDraft = { rows: ChangeRow[]; funding: Funding | null };
export type MixRow = { ticker: string; value: string };

export const emptyRow = (ticker = ""): ChangeRow => ({ side: null, ticker, amount: "", other: false });
export const emptyOption = (ticker = ""): OptionDraft => ({ rows: [emptyRow(ticker)], funding: null });

/** A draft from elsewhere, marked for the tickers this account does not hold. */
export function markOthers(draft: OptionDraft, held: string[]): OptionDraft {
  return {
    ...draft,
    rows: draft.rows.map((r) => ({ ...r, other: r.ticker !== "" && !held.includes(r.ticker) })),
  };
}

export type PlanDraftResult = { ok: true; plan: UserPlan } | { ok: false; error: string };

/** The user's own trades on the same account. */
export function planFromOption(draft: OptionDraft): PlanDraftResult {
  const changes: UserPlan["changes"] = [];
  for (const row of draft.rows) {
    if (!row.side) return { ok: false, error: "Choose whether to sell or buy." };
    const ticker = normalTicker(row.ticker);
    if (!ticker) return { ok: false, error: "Choose a holding." };
    if (!TICKER.test(ticker)) return { ok: false, error: `${ticker} is not a ticker we can read.` };
    const amount = parseCents(row.amount, { allowZero: false });
    if (!amount.ok) return amount;
    if (changes.some((c) => c.ticker === ticker)) {
      return { ok: false, error: `${ticker} is listed twice. Put it on one line.` };
    }
    changes.push({ ticker, amount_usd: (row.side === "sell" ? -amount.cents : amount.cents) / 100 });
  }
  if (changes.length === 0) return { ok: false, error: "Add at least one change." };
  if (!draft.funding) return { ok: false, error: "Choose where the money goes or comes from." };
  return { ok: true, plan: { changes, funding: draft.funding } };
}

/** A practice mix: any amounts the user likes, so money may appear or vanish. */
export function planFromMix(rows: MixRow[], held: MixRow[]): PlanDraftResult {
  const before = new Map<string, number>();
  for (const row of held) {
    const value = parseCents(row.value, { allowZero: true });
    if (value.ok) before.set(row.ticker, value.cents);
  }
  const after = new Map<string, number>();
  for (const row of rows) {
    const ticker = normalTicker(row.ticker);
    if (!TICKER.test(ticker)) {
      return { ok: false, error: ticker ? `${ticker} is not a ticker we can read.` : "Fill in every ticker, or remove the empty line." };
    }
    if (after.has(ticker)) return { ok: false, error: `${ticker} is listed twice. Put it on one line.` };
    const value = parseCents(row.value, { allowZero: true });
    if (!value.ok) return { ok: false, error: `${ticker}: ${value.error}` };
    after.set(ticker, value.cents);
  }
  const changes: UserPlan["changes"] = [];
  for (const ticker of new Set([...before.keys(), ...after.keys()])) {
    const cents = (after.get(ticker) ?? 0) - (before.get(ticker) ?? 0);
    if (cents !== 0) changes.push({ ticker, amount_usd: cents / 100 });
  }
  if (changes.length === 0) return { ok: false, error: "Change at least one amount first." };
  return { ok: true, plan: { changes, funding: "external" } };
}

/** Built on example price history instead of the user's own holdings. */
export function isExampleData(result: Record<string, unknown> | null | undefined): boolean {
  return result?.analysis_mode === "synthetic_demo";
}

/**
 * The only gate for showing a difference, a verdict colour, a milestone or a
 * save button. A result built on made-up returns never passes, whatever else
 * the response claims.
 */
export function isComparable(comparison: AccountComparison, plan: PlanResult): boolean {
  return (
    plan.comparable === true &&
    (plan.kind === "same_account" || plan.kind === "no_change") &&
    !isExampleData(comparison)
  );
}

/** Where the money goes or comes from, in the user's terms. */
export function fundingWords(funding: Funding, netUsd: number): string {
  if (funding === "external") {
    return netUsd < 0 ? "The money leaves the account." : "Paid with new money from outside.";
  }
  if (Math.abs(netUsd) < 0.005) return "Your cash and loan stay the same.";
  if (funding === "margin") {
    return netUsd < 0 ? "The money repays your loan." : "Paid by borrowing more.";
  }
  return netUsd < 0 ? "The money stays in the account as cash." : "Paid from your cash.";
}

/**
 * What the compared price move covers, in words: "every stock and fund", or
 * "every stock, fund and coin" when any side holds a coin. Read from the
 * comparison itself (its priced symbols and each side's holdings), the same
 * test the server uses for its own notes.
 */
export function everyHoldingIn(
  sources: Record<string, string> | null | undefined,
  sides: readonly { positions: readonly { ticker: string }[] }[],
): string {
  return everyHolding(
    anyCoin([...Object.keys(sources ?? {}), ...sides.flatMap((s) => s.positions.map((p) => p.ticker))]),
  );
}

/** "Sell $2,000 of AAA. The money stays in the account as cash." */
export function describePlan(plan: UserPlan, money: (v: number) => string): string {
  if (plan.changes.length === 0) return "No change to your holdings.";
  const parts = plan.changes.map(
    (c) => `${c.amount_usd < 0 ? "Sell" : "Buy"} ${money(Math.abs(c.amount_usd))} of ${tickerLabel(c.ticker)}`,
  );
  const net = plan.changes.reduce((sum, c) => sum + c.amount_usd, 0);
  return `${parts.join(", ")}. ${fundingWords(plan.funding, net)}`;
}

export type SavedSeed =
  | { mode: "account"; option: OptionDraft }
  | { mode: "mix"; rows: MixRow[] };

const record = (v: unknown) => (v && typeof v === "object" ? (v as Record<string, unknown>) : {});
const typedAmount = (v: unknown) => {
  const parsed = parseCents(String(v ?? ""), { allowZero: true });
  return parsed.ok ? String(parsed.cents / 100) : "";
};

/**
 * The user's own earlier change, ready to run again. Only what the record holds:
 * a missing part stays empty for the user to fill in. Null: nothing to reuse.
 */
export function seedFromRecord(changes: Record<string, unknown>): SavedSeed | null {
  if (Array.isArray(changes.rows)) {
    const rows = changes.rows
      .map(record)
      .filter((r) => TICKER.test(normalTicker(String(r.ticker ?? ""))))
      .map((r) => ({ ticker: normalTicker(String(r.ticker)), value: typedAmount(r.market_value) }));
    return rows.length > 0 ? { mode: "mix", rows } : null;
  }
  const ticker = normalTicker(String(changes.ticker ?? ""));
  if (!TICKER.test(ticker)) return null;
  const amount = typedAmount(changes.amount_usd);
  const row = (side: Side, name: string): ChangeRow => ({ side, ticker: name, amount, other: false });
  const from = normalTicker(String(changes.from ?? ""));
  if (changes.op === "reduce") return account([row("sell", ticker)]);
  if (changes.op === "replace" && TICKER.test(from)) {
    return account([row("sell", from), row("buy", ticker)]);
  }
  if (changes.op === "add" || changes.op === "increase") return account([row("buy", ticker)]);
  return null;
}

const account = (rows: ChangeRow[]): SavedSeed => ({ mode: "account", option: { rows, funding: null } });

export function seedFromPlan(plan: UserPlan): SavedSeed {
  return {
    mode: "account",
    option: {
      rows: plan.changes.map((c) => ({
        side: c.amount_usd < 0 ? "sell" : "buy",
        ticker: c.ticker,
        amount: String(Math.abs(c.amount_usd)),
        other: false,
      })),
      funding: plan.funding,
    },
  };
}
