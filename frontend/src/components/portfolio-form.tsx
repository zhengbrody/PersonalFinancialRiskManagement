"use client";

/**
 * Shared form for portfolio create + edit. Single source of truth
 * for "what fields does a portfolio carry" and how they validate —
 * both /portfolios/new and /portfolios/[id]/edit consume this.
 *
 * Holdings are edited as a row-per-ticker table. Empty rows are
 * dropped on submit. Numbers come in as strings so the input field
 * never reports `NaN` during typing.
 */

import { useId, useMemo, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { track } from "@/lib/analytics";
import { holdingsBand } from "@/lib/analytics-events";
import { usd } from "@/lib/account-format";
import { CRYPTO_ASSETS, cryptoAsset, cryptoLabel, isCryptoPair, pairForCoin } from "@/lib/crypto-assets";
import { BrokerImport, type BrokerImportApply } from "@/components/broker-import/broker-import";
import type { PendingHistory } from "@/lib/ledger";
import { useMarketPrices } from "@/lib/queries";
import type {
  PortfolioCreateInput,
  PortfolioHoldingInput,
} from "@/lib/queries";

type Row = {
  ticker: string;
  shares: string;
  avg_cost: string;
  // Optional so callers (and tests) can build a plain equity row with just
  // {ticker, shares, avg_cost}; an absent `kind` is treated as "equity".
  // A crypto row's `ticker` is the coin's pair ("BTC-USD"), its storage key,
  // and `shares` is the number of coins.
  kind?: "equity" | "option" | "crypto";
  option_type?: "call" | "put";
  option_side?: "long" | "short"; // bought vs sold/written
  strike?: string;
  expiry?: string; // YYYY-MM-DD
  // Financing-coverage role. Auto uses the backend's conservative
  // Treasury-fund registry; this never changes the holding's market-risk data.
  liquidity_class?: "auto" | "risk_asset" | "cash_equivalent";
};

const rowKind = (r: Row): "equity" | "option" | "crypto" => r.kind ?? "equity";

/** A coin quantity is a plain decimal with at most this many places. */
export const COIN_DECIMALS = 8;

/** Why a typed coin quantity cannot be saved, or null. Blank is unfinished, not wrong. */
export function coinQuantityError(text: string): string | null {
  const t = text.trim();
  if (t === "") return null;
  if (!/^(\d+\.?\d*|\.\d+)$/.test(t)) return "Enter the number of coins, such as 0.25.";
  if ((t.split(".")[1] ?? "").length > COIN_DECIMALS) {
    return `Use at most ${COIN_DECIMALS} decimal places.`;
  }
  if (!(Number(t) > 0)) return "Enter more than zero coins.";
  return null;
}

function cryptoRowComplete(r: Row): boolean {
  return (
    rowKind(r) === "crypto" &&
    r.ticker.trim() !== "" &&
    r.shares.trim() !== "" &&
    coinQuantityError(r.shares) == null
  );
}

/** A form row that will be saved under a coin's key, or null. A stock row
 *  typed as "BTC-USD" counts: it would be saved under the same key. A bare
 *  "BTC" is the fund, not the coin. */
function coinKey(r: Row): string | null {
  const key = r.ticker.trim().toUpperCase();
  if (!key) return null;
  if (rowKind(r) === "crypto") return key;
  return rowKind(r) === "equity" && isCryptoPair(key) ? key : null;
}

/** Coin keys entered on more than one row. Saving would keep only one of them. */
export function duplicateCoinKeys(rows: Row[]): Set<string> {
  const seen = new Set<string>();
  const twice = new Set<string>();
  for (const r of rows) {
    const key = coinKey(r);
    if (key == null) continue;
    if (seen.has(key)) twice.add(key);
    seen.add(key);
  }
  return twice;
}

/** A number as a plain decimal (never "1e-8"), with at most `places` decimals. */
function decimalText(n: number, places: number): string {
  return n.toLocaleString("en-US", { useGrouping: false, maximumFractionDigits: places });
}

/**
 * Build an OCC-style option contract symbol — the synthetic key an option
 * holding is stored under (e.g. AAPL 2026-01-16 call 150 → "AAPL260116C00150000").
 * Matches yfinance's `contractSymbol`, so the Greeks/pricing layer (PR2) can
 * look the contract up directly in the option chain.
 */
export function occSymbol(
  underlying: string,
  expiry: string,
  optionType: "call" | "put",
  strike: number,
): string {
  const u = underlying.trim().toUpperCase();
  const [y, m, d] = expiry.split("-");
  const yymmdd = `${y.slice(2)}${m}${d}`;
  const cp = optionType === "call" ? "C" : "P";
  const strike8 = String(Math.round(strike * 1000)).padStart(8, "0");
  return `${u}${yymmdd}${cp}${strike8}`;
}

const ISO_DATE_RE = /^\d{4}-\d{2}-\d{2}$/;

/** Calendar days from today to an ISO date, or null if unparseable / past. */
function daysUntil(iso?: string): number | null {
  if (!iso || !ISO_DATE_RE.test(iso)) return null;
  const d = new Date(iso + "T00:00:00");
  if (Number.isNaN(d.getTime())) return null;
  const days = Math.ceil((d.getTime() - Date.now()) / 86_400_000);
  return days >= 0 ? days : null;
}

function optionRowComplete(r: Row): boolean {
  const strike = Number(r.strike);
  return (
    rowKind(r) === "option" &&
    r.ticker.trim() !== "" &&
    Number(r.shares) > 0 &&
    Number.isFinite(strike) &&
    strike > 0 &&
    !!r.expiry &&
    ISO_DATE_RE.test(r.expiry)
  );
}

export type PortfolioFormValues = {
  name: string;
  rows: Row[];
  margin_loan: string;
  contributed_capital: string;
  cash_balance: string;
  is_default: boolean;
};

export function rowsFromHoldings(
  holdings: Record<string, { shares: number; avg_cost?: number } & Record<string, unknown>>,
): Row[] {
  const entries = Object.entries(holdings ?? {});
  if (entries.length === 0) {
    return [{ ticker: "", shares: "", avg_cost: "", kind: "equity" }];
  }
  return entries.map(([key, h]) => {
    const rawShares = Number(h.shares ?? 0);
    const base = {
      shares: String(Number.isFinite(rawShares) ? Math.abs(rawShares) : ""),
      avg_cost: h.avg_cost == null ? "" : String(h.avg_cost),
    };
    const assetType = String(h.asset_type ?? "").toLowerCase();
    // A coin is known by its pair key whatever its stored type says; a coin
    // the app does not support keeps its stored key, so editing other rows
    // never drops it.
    if (assetType === "crypto" || (assetType !== "option" && isCryptoPair(key))) {
      const cost = Number(h.avg_cost);
      return {
        kind: "crypto" as const,
        ticker: key.toUpperCase(),
        shares: Number.isFinite(rawShares) ? decimalText(Math.abs(rawShares), COIN_DECIMALS) : "",
        avg_cost: h.avg_cost == null || !Number.isFinite(cost) ? "" : decimalText(cost, 12),
      };
    }
    if (assetType === "option") {
      // Show the UNDERLYING in the ticker field; the contract key (`key`) is
      // re-derived on submit from underlying + expiry + type + strike.
      return {
        ...base,
        kind: "option" as const,
        ticker: String(h.underlying ?? "").toUpperCase(),
        option_type: (h.option_type === "put" ? "put" : "call") as "call" | "put",
        option_side: (["short", "sell", "sold", "write", "written", "s"].includes(
          String(h.option_side ?? "").trim().toLowerCase(),
        ) ||
        (![
          "long",
          "buy",
          "bought",
          "purchase",
          "purchased",
          "l",
        ].includes(String(h.option_side ?? "").trim().toLowerCase()) &&
          rawShares < 0)
          ? "short"
          : "long") as "long" | "short",
        strike: h.strike == null ? "" : String(h.strike),
        expiry: h.expiry == null ? "" : String(h.expiry),
      };
    }
    const storedLiquidity = String(h.liquidity_class ?? "auto");
    return {
      ...base,
      kind: "equity" as const,
      ticker: key.toUpperCase(),
      liquidity_class:
        storedLiquidity === "risk_asset" || storedLiquidity === "cash_equivalent"
          ? storedLiquidity
          : ("auto" as const),
    };
  });
}

export function valuesToCreateInput(
  values: PortfolioFormValues,
): PortfolioCreateInput {
  const holdings: Record<string, PortfolioHoldingInput> = {};
  for (const r of values.rows) {
    const shares = Number(r.shares);
    if (!Number.isFinite(shares) || shares <= 0) continue;
    const avg = Number(r.avg_cost);

    if (rowKind(r) === "crypto") {
      if (!cryptoRowComplete(r)) continue; // no coin chosen, or a quantity that is not one
      const out: PortfolioHoldingInput = { shares, asset_type: "crypto" }; // number of coins
      if (Number.isFinite(avg) && avg > 0) out.avg_cost = avg; // USD per coin
      holdings[r.ticker.trim().toUpperCase()] = out;
      continue;
    }

    if (rowKind(r) === "option") {
      if (!optionRowComplete(r)) continue; // drop half-specified contracts
      const underlying = r.ticker.trim().toUpperCase();
      const strike = Number(r.strike);
      const optionType = r.option_type === "put" ? "put" : "call";
      const key = occSymbol(underlying, r.expiry!, optionType, strike);
      const out: PortfolioHoldingInput = {
        shares, // number of contracts (positive magnitude)
        asset_type: "option",
        option_type: optionType,
        option_side: r.option_side === "short" ? "short" : "long",
        underlying,
        strike,
        expiry: r.expiry,
        contract_multiplier: 100,
      };
      if (Number.isFinite(avg) && avg > 0) out.avg_cost = avg; // premium / share
      holdings[key] = out;
      continue;
    }

    const tk = r.ticker.trim().toUpperCase();
    if (!tk) continue;
    const out: PortfolioHoldingInput = { shares };
    if (Number.isFinite(avg) && avg > 0) out.avg_cost = avg;
    if (r.liquidity_class === "risk_asset" || r.liquidity_class === "cash_equivalent") {
      out.liquidity_class = r.liquidity_class;
    }
    holdings[tk] = out;
  }
  return {
    name: values.name.trim(),
    holdings,
    margin_loan: numOrZero(values.margin_loan),
    contributed_capital: numOrZero(values.contributed_capital),
    cash_balance: numOrZero(values.cash_balance),
    is_default: values.is_default,
  };
}

function numOrZero(s: string): number {
  const n = Number(s);
  return Number.isFinite(n) ? n : 0;
}

export function PortfolioForm({
  initial,
  submitLabel,
  busy,
  errorMessage,
  onSubmit,
  onCancel,
  emphasizeCsv = false,
  guided = false,
}: {
  initial: PortfolioFormValues;
  submitLabel: string;
  busy: boolean;
  errorMessage?: string | null;
  /** `history` is the import's transactions, present only when the user opted in. */
  onSubmit: (values: PortfolioFormValues, history: PendingHistory | null) => void;
  onCancel?: () => void;
  /** New-user creation: lead with two clear choices, import a file or type. */
  emphasizeCsv?: boolean;
  /** A user's first portfolio: fold everything a first score does not need. */
  guided?: boolean;
}) {
  const [values, setValues] = useState<PortfolioFormValues>(initial);
  // Transactions the user chose to save with the last import. Held here, sent
  // by the page only after the portfolio itself has saved.
  const [history, setHistory] = useState<PendingHistory | null>(null);
  // An import cannot state cash or margin, so those fields open for review.
  const [accountOpen, setAccountOpen] = useState(false);
  const firstHoldingRef = useRef<HTMLInputElement>(null);
  // Live prices for the entered tickers → show implied market value / P&L per
  // row, so a wrong avg cost (e.g. a current price imported as cost) is obvious
  // at entry time. Public endpoint, keyed only on the ticker set.
  const prices = useMarketPrices(values.rows.map((r) => r.ticker));
  const priceMap = useMemo(() => {
    const m: Record<string, number> = {};
    for (const p of prices.data?.prices ?? []) m[p.ticker.toUpperCase()] = p.price;
    return m;
  }, [prices.data]);
  const priceOf = (ticker: string): number | undefined =>
    priceMap[ticker.trim().toUpperCase()];

  // The import wizard hands back the FULL new row list (its merge/replace
  // choice already applied). Cash and margin loan are deliberately untouched —
  // a broker file cannot state either. Nothing is saved here.
  function onImportApplied(applied: BrokerImportApply) {
    setValues((prev) => ({
      ...prev,
      rows: applied.rows,
      contributed_capital: applied.contributedCapital ?? prev.contributed_capital,
    }));
    // The latest import decides: importing again without the tick clears it.
    setHistory(applied.history);
    setAccountOpen(true);
    track("csv_imported", { holdings_band: holdingsBand(applied.added) });
  }

  function updateRow(i: number, patch: Partial<Row>) {
    setValues((prev) => ({
      ...prev,
      rows: prev.rows.map((r, idx) => (idx === i ? { ...r, ...patch } : r)),
    }));
  }
  function addRow() {
    setValues((prev) => ({
      ...prev,
      rows: [...prev.rows, { ticker: "", shares: "", avg_cost: "", kind: "equity" }],
    }));
  }
  function addOptionRow() {
    setValues((prev) => ({
      ...prev,
      rows: [
        ...prev.rows,
        { ticker: "", shares: "", avg_cost: "", kind: "option", option_type: "call", option_side: "long", strike: "", expiry: "" },
      ],
    }));
  }
  function addCoinRow() {
    setValues((prev) => ({
      ...prev,
      rows: [...prev.rows, { ticker: "", shares: "", avg_cost: "", kind: "crypto" }],
    }));
  }
  function removeRow(i: number) {
    setValues((prev) => ({
      ...prev,
      rows: prev.rows.filter((_, idx) => idx !== i),
    }));
  }

  // Disable submit until the form has enough to send: a name and at
  // least one well-formed row. Avoids a 422 round-trip on obvious-
  // empty submissions.
  // A coin on two rows, or a coin quantity that is not a number of coins,
  // would be saved wrong or dropped, so either one stops the form.
  const duplicates = duplicateCoinKeys(values.rows);
  const badCoinQuantity = values.rows.some(
    (r) => rowKind(r) === "crypto" && coinQuantityError(r.shares) != null,
  );
  const canSubmit =
    !busy &&
    values.name.trim().length > 0 &&
    duplicates.size === 0 &&
    !badCoinQuantity &&
    values.rows.some((r) =>
      rowKind(r) === "option"
        ? optionRowComplete(r)
        : rowKind(r) === "crypto"
          ? cryptoRowComplete(r)
          : r.ticker.trim() !== "" && Number(r.shares) > 0,
    );

  const accountFields = (
    <>
      <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <CapitalInput
          label="Net contributed capital"
          value={values.contributed_capital}
          onChange={(v) =>
            setValues((prev) => ({ ...prev, contributed_capital: v }))
          }
        />
        <CapitalInput
          label="Settled cash (not buying power)"
          value={values.cash_balance}
          onChange={(v) =>
            setValues((prev) => ({ ...prev, cash_balance: v }))
          }
        />
        <CapitalInput
          label="Margin loan"
          value={values.margin_loan}
          onChange={(v) => setValues((prev) => ({ ...prev, margin_loan: v }))}
        />
      </div>
      <p className="text-xs text-muted-foreground">
        Net contributed capital = settled deposits and contribution-like credits minus settled
        withdrawals. Do not include margin borrowing. This drives lifetime account P&amp;L; it is
        not a YTD starting balance. Cash means the settled cash balance only—broker buying power
        often includes margin capacity and must not be entered as cash.
      </p>
    </>
  );

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        if (!canSubmit) return;
        onSubmit(values, history);
      }}
      className="space-y-6"
    >
      {/* ── name ───────────────────────────────────────────── */}
      <div className="space-y-2">
        <label htmlFor="name" className="text-sm text-muted-foreground">
          Portfolio name
        </label>
        <Input
          id="name"
          required
          maxLength={80}
          value={values.name}
          onChange={(e) =>
            setValues((prev) => ({ ...prev, name: e.target.value }))
          }
          placeholder="My core portfolio"
        />
      </div>

      {/* ── holdings ───────────────────────────────────────── */}
      <div className="space-y-2">
        <BrokerImport
          emphasize={emphasizeCsv}
          existingRows={values.rows}
          submitLabel={submitLabel}
          onApply={onImportApplied}
          onTypeInstead={
            emphasizeCsv
              ? () => {
                  // The row has to exist before it can take focus.
                  if (values.rows.length === 0) flushSync(addRow);
                  firstHoldingRef.current?.focus();
                }
              : undefined
          }
        />
        {history && (
          <div
            className="flex flex-wrap items-center justify-between gap-2 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs"
            data-testid="pending-history"
          >
            <p>
              {history.events.length.toLocaleString("en-US")} transactions from your import will be
              saved to your account when you press “{submitLabel}”.
            </p>
            <Button type="button" variant="outline" size="sm" onClick={() => setHistory(null)}>
              Don&apos;t save them
            </Button>
          </div>
        )}
        <div className="flex flex-wrap items-center justify-between gap-2">
          <label className="text-sm text-muted-foreground">Holdings</label>
          <div className="flex flex-wrap items-center gap-2">
            <Button type="button" variant="outline" size="sm" onClick={addRow}>
              + add ticker
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={addOptionRow}>
              + add option
            </Button>
            <Button type="button" variant="outline" size="sm" onClick={addCoinRow}>
              + add crypto
            </Button>
          </div>
        </div>
        <div className="space-y-2">
          {values.rows.map((row, i) => (
            <HoldingRow
              key={i}
              index={i}
              inputRef={i === 0 ? firstHoldingRef : undefined}
              // The financing role only explains a margin loan.
              showFinancingRole={!guided || Number(values.margin_loan) > 0}
              row={row}
              duplicate={coinKey(row) != null && duplicates.has(coinKey(row)!)}
              price={priceOf(row.ticker)}
              onChange={(patch) => updateRow(i, patch)}
              onRemove={() => removeRow(i)}
            />
          ))}
        </div>
      </div>

      {/* ── capital + flags ────────────────────────────────── */}
      {guided ? (
        <details className="rounded-md border border-border px-3" open={accountOpen}>
          <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium">
            Cash and borrowing{" "}
            <span className="font-normal text-muted-foreground">
              if you owe your broker money (margin), add it or your risk will look too low
            </span>
          </summary>
          <div className="space-y-3 pb-3">{accountFields}</div>
        </details>
      ) : (
        accountFields
      )}
      {/* A first portfolio is always the active one, so there is nothing to choose. */}
      {!guided && (
        <label className="flex min-h-11 items-center gap-2 text-sm">
          <input
            type="checkbox"
            checked={values.is_default}
            onChange={(e) =>
              setValues((prev) => ({ ...prev, is_default: e.target.checked }))
            }
          />
          Make this my active portfolio (the one every page analyzes)
        </label>
      )}

      {guided && !busy && !canSubmit && (
        <p className="text-sm text-muted-foreground">
          {values.name.trim() === ""
            ? "Give your portfolio a name to continue."
            : "Add at least one ticker and its number of shares to continue."}
        </p>
      )}

      {/* ── error + actions ────────────────────────────────── */}
      {errorMessage && (
        <p className="text-sm text-destructive" role="alert">
          {errorMessage}
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="submit" disabled={!canSubmit} className="w-full sm:w-auto">
          {busy ? "Saving…" : submitLabel}
        </Button>
        {onCancel && (
          <Button
            type="button"
            variant="outline"
            onClick={onCancel}
            className="w-full sm:w-auto"
          >
            Cancel
          </Button>
        )}
      </div>
    </form>
  );
}

/**
 * One holdings row — an equity (ticker · shares · avg cost) or an option
 * contract (underlying · contracts · premium + a detail line for
 * call/put · strike · expiry). The kind is toggled per row; an option row
 * suppresses the equity implied-P&L hint (the underlying spot isn't the
 * contract's value) and instead shows a one-line contract summary.
 */
function HoldingRow({
  index,
  inputRef,
  showFinancingRole,
  row,
  duplicate,
  price,
  onChange,
  onRemove,
}: {
  index: number;
  inputRef?: React.Ref<HTMLInputElement>;
  showFinancingRole: boolean;
  row: Row;
  /** The same coin is on another row too. */
  duplicate: boolean;
  price: number | undefined;
  onChange: (patch: Partial<Row>) => void;
  onRemove: () => void;
}) {
  const isOption = rowKind(row) === "option";
  const i = index;
  if (rowKind(row) === "crypto") {
    return (
      <CoinRow
        index={i}
        row={row}
        duplicate={duplicate}
        price={price}
        onKind={(kind) => onChange(switchKind(row, kind))}
        onChange={onChange}
        onRemove={onRemove}
      />
    );
  }
  return (
    <div className="space-y-0.5 rounded-md border border-transparent">
      <div className="flex flex-wrap items-center gap-2 sm:grid sm:grid-cols-[auto_1fr_1fr_1fr_auto]">
        <select
          aria-label={`Kind ${i + 1}`}
          className="h-9 rounded-md border border-input bg-background px-2 text-xs font-medium uppercase tracking-wide"
          value={rowKind(row)}
          onChange={(e) => onChange(switchKind(row, e.target.value as Kind))}
        >
          <KindOptions />
        </select>
        <Input
          ref={inputRef}
          aria-label={isOption ? `Underlying ${i + 1}` : `Ticker ${i + 1}`}
          placeholder={isOption ? "AAPL" : "SPY"}
          className="min-w-[5rem] flex-1 font-mono"
          value={row.ticker}
          onChange={(e) => onChange({ ticker: e.target.value })}
        />
        <Input
          aria-label={isOption ? `Contracts ${i + 1}` : `Shares ${i + 1}`}
          type="number"
          step="any"
          placeholder={isOption ? "contracts" : "shares"}
          className="min-w-[5rem] flex-1 font-mono"
          value={row.shares}
          onChange={(e) => onChange({ shares: e.target.value })}
        />
        <Input
          aria-label={isOption ? `Premium ${i + 1}` : `Avg cost ${i + 1}`}
          type="number"
          step="any"
          placeholder={isOption ? "premium" : "avg cost"}
          className="min-w-[5rem] flex-1 font-mono"
          value={row.avg_cost}
          onChange={(e) => onChange({ avg_cost: e.target.value })}
        />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`Remove row ${i + 1}`}
          onClick={onRemove}
        >
          ×
        </Button>
      </div>

      {isOption ? (
        <div className="flex flex-wrap items-center gap-2 pl-1 sm:grid sm:grid-cols-[auto_auto_1fr_1fr_auto]">
          <select
            aria-label={`Side ${i + 1}`}
            className="h-9 rounded-md border border-input bg-background px-2 text-xs font-medium uppercase tracking-wide"
            value={row.option_side ?? "long"}
            onChange={(e) => onChange({ option_side: e.target.value === "short" ? "short" : "long" })}
          >
            <option value="long">Buy</option>
            <option value="short">Sell</option>
          </select>
          <select
            aria-label={`Option type ${i + 1}`}
            className="h-9 rounded-md border border-input bg-background px-2 text-xs font-medium uppercase tracking-wide"
            value={row.option_type ?? "call"}
            onChange={(e) => onChange({ option_type: e.target.value === "put" ? "put" : "call" })}
          >
            <option value="call">Call</option>
            <option value="put">Put</option>
          </select>
          <Input
            aria-label={`Strike ${i + 1}`}
            type="number"
            step="any"
            placeholder="strike"
            className="min-w-[5rem] flex-1 font-mono"
            value={row.strike ?? ""}
            onChange={(e) => onChange({ strike: e.target.value })}
          />
          <Input
            aria-label={`Expiry ${i + 1}`}
            type="date"
            className="min-w-[8rem] flex-1 font-mono"
            value={row.expiry ?? ""}
            onChange={(e) => onChange({ expiry: e.target.value })}
          />
          <span className="text-[11px] text-muted-foreground">
            {price ? `underlying $${price.toFixed(2)}` : "premium per share × 100"}
            {(() => {
              const d = daysUntil(row.expiry);
              return d != null && d <= 30 ? (
                <span className="ml-2 font-medium text-amber-600 dark:text-amber-400">
                  ⚠ expires in {d}d
                </span>
              ) : null;
            })()}
          </span>
        </div>
      ) : (
        <>
          {showFinancingRole && (
            <div className="flex flex-wrap items-center gap-2 px-1 pt-1 text-[11px] text-muted-foreground">
              <label htmlFor={`liquidity-class-${i}`}>Financing role</label>
              <select
                id={`liquidity-class-${i}`}
                aria-label={`Financing role ${i + 1}`}
                className="h-7 rounded-md border border-input bg-background px-2 text-xs"
                value={row.liquidity_class ?? "auto"}
                onChange={(e) =>
                  onChange({
                    liquidity_class:
                      e.target.value === "risk_asset" || e.target.value === "cash_equivalent"
                        ? e.target.value
                        : "auto",
                  })
                }
              >
                <option value="auto">Auto</option>
                <option value="risk_asset">Risk asset</option>
                <option value="cash_equivalent">Cash equivalent</option>
              </select>
              <span>Used only for margin-offset explanation; score still uses market history.</span>
            </div>
          )}
          <ImpliedPnl row={row} price={price} />
        </>
      )}
    </div>
  );
}

type Kind = "equity" | "option" | "crypto";

function KindOptions() {
  return (
    <>
      <option value="equity">Stock</option>
      <option value="option">Option</option>
      <option value="crypto">Crypto</option>
    </>
  );
}

/**
 * The fields a row needs after its kind changes. A coin's pair is never kept
 * as a stock ticker ("BTC" as a stock is the fund, not the coin); a stock typed
 * as a coin symbol ("BTC") becomes that coin when the row is switched to Crypto.
 */
function switchKind(row: Row, kind: Kind): Partial<Row> {
  const fromCoin = rowKind(row) === "crypto";
  if (kind === "crypto") {
    const typed = row.ticker.trim().toUpperCase();
    return { kind: "crypto", ticker: isCryptoPair(typed) ? typed : (pairForCoin(typed) ?? "") };
  }
  if (kind === "option") {
    return {
      kind: "option",
      ...(fromCoin ? { ticker: "" } : {}),
      option_type: row.option_type ?? "call",
      option_side: row.option_side ?? "long",
      strike: row.strike ?? "",
      expiry: row.expiry ?? "",
    };
  }
  return fromCoin ? { kind: "equity", ticker: "" } : { kind: "equity" };
}

const SUPPORTED_COINS = CRYPTO_ASSETS.map((a) => a.coin).join(", ");

/** One coin: which coin, how many (up to 8 decimals), and the optional cost per coin. */
function CoinRow({
  index: i,
  row,
  duplicate,
  price,
  onKind,
  onChange,
  onRemove,
}: {
  index: number;
  row: Row;
  duplicate: boolean;
  price: number | undefined;
  onKind: (kind: Kind) => void;
  onChange: (patch: Partial<Row>) => void;
  onRemove: () => void;
}) {
  const quantityErrorId = useId();
  const duplicateId = useId();
  const key = row.ticker.trim().toUpperCase();
  const coin = cryptoAsset(key);
  // A stored coin the app does not support keeps its own entry, so the
  // picker shows what is saved instead of silently showing "Choose a coin".
  const unsupported = key !== "" && coin == null;
  const quantityError = coinQuantityError(row.shares);
  return (
    <div className="space-y-0.5 rounded-md border border-transparent">
      <div className="flex flex-wrap items-center gap-2 sm:grid sm:grid-cols-[auto_1fr_1fr_1fr_auto]">
        <select
          aria-label={`Kind ${i + 1}`}
          className="h-9 rounded-md border border-input bg-background px-2 text-xs font-medium uppercase tracking-wide"
          value="crypto"
          onChange={(e) => onKind(e.target.value as Kind)}
        >
          <KindOptions />
        </select>
        <select
          aria-label={`Coin ${i + 1}`}
          aria-invalid={duplicate || undefined}
          aria-describedby={duplicate ? duplicateId : undefined}
          className="ui-control min-h-11 min-w-[9rem] flex-1 rounded-md border border-input bg-card px-2 text-sm text-foreground"
          value={key}
          onChange={(e) => onChange({ ticker: e.target.value })}
        >
          <option value="">Choose a coin</option>
          {unsupported && <option value={key}>{key} (not supported yet)</option>}
          {CRYPTO_ASSETS.map((a) => (
            <option key={a.pair} value={a.pair}>
              {cryptoLabel(a)}
            </option>
          ))}
        </select>
        <Input
          aria-label={`Coins ${i + 1}`}
          aria-invalid={quantityError != null || undefined}
          aria-describedby={quantityError ? quantityErrorId : undefined}
          inputMode="decimal"
          autoComplete="off"
          placeholder="coins"
          className="min-w-[5rem] flex-1 font-mono"
          value={row.shares}
          onChange={(e) => onChange({ shares: e.target.value })}
        />
        <Input
          aria-label={`Avg cost per coin ${i + 1}`}
          type="number"
          step="any"
          min="0"
          placeholder="avg cost per coin"
          className="min-w-[5rem] flex-1 font-mono"
          value={row.avg_cost}
          onChange={(e) => onChange({ avg_cost: e.target.value })}
        />
        <Button
          type="button"
          variant="ghost"
          size="sm"
          aria-label={`Remove row ${i + 1}`}
          onClick={onRemove}
        >
          ×
        </Button>
      </div>
      {quantityError && (
        <p id={quantityErrorId} className="pl-1 text-[11px] text-destructive">
          {quantityError}
        </p>
      )}
      {duplicate && (
        <p id={duplicateId} className="pl-1 text-[11px] text-destructive">
          {coin ? cryptoLabel(coin) : key} is on more than one row. Put the total on one row.
        </p>
      )}
      {unsupported && (
        <p className="pl-1 text-[11px] text-warning">
          This coin isn&apos;t supported yet, so it has no price. Supported: {SUPPORTED_COINS}.
        </p>
      )}
      {!quantityError && <ImpliedPnl row={row} price={price} />}
    </div>
  );
}

function CapitalInput({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (v: string) => void;
}) {
  const inputId = useId();
  return (
    <div className="space-y-1">
      <label htmlFor={inputId} className="text-[10px] uppercase tracking-wide text-muted-foreground">
        {label}
      </label>
      <Input
        id={inputId}
        type="number"
        step="any"
        min="0"
        className="font-mono"
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </div>
  );
}

/**
 * Implied market value + unrealized P&L for one row, from the live price. Shown
 * the moment a ticker+shares (and optional avg cost) are entered, so a wrong
 * cost basis is visible immediately. Amber when the implied P&L is large
 * (|≥40%|) — a gentle "double-check the avg cost" nudge — but the figure is
 * always shown so even a small-but-wrong loss (the SGOV case) is caught.
 */
function ImpliedPnl({ row, price }: { row: Row; price: number | undefined }) {
  const shares = Number(row.shares);
  if (!price || !Number.isFinite(shares) || shares <= 0) return null;

  const mv = shares * price;
  const avg = Number(row.avg_cost);
  const hasAvg = Number.isFinite(avg) && avg > 0;
  const pnl = hasAvg ? shares * (price - avg) : null;
  const pct = hasAvg && avg > 0 ? (price - avg) / avg : null;
  const big = pct != null && Math.abs(pct) >= 0.4;

  return (
    <p
      className={`pl-1 text-[11px] ${
        big ? "text-amber-600 dark:text-amber-400" : "text-muted-foreground"
      }`}
    >
      ≈ {usd(mv)} at {usd(price, { price: true })}
      {pnl != null && (
        <>
          {" · "}
          P&amp;L {pnl >= 0 ? "+" : "−"}
          {usd(Math.abs(pnl))}
          {pct != null && ` (${(pct * 100).toFixed(1)}%)`}
        </>
      )}
      {big && " — double-check the avg cost"}
    </p>
  );
}
