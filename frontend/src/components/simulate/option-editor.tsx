"use client";

import { ChoiceGroup } from "@/components/simulate/parts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import type { Funding } from "@/lib/account-schemas";
import { type ChangeRow, type MixRow, type OptionDraft, type Side, emptyRow, scaleValue } from "@/lib/whatif";
import { tickerLabel } from "@/lib/crypto-assets";

const SELECT =
  "h-11 w-full min-w-0 rounded-md border border-input bg-card px-3 text-base text-foreground";
const OTHER = "(other)"; // not a possible ticker
const SIDES: { value: Side; label: string }[] = [
  { value: "sell", label: "Sell" },
  { value: "buy", label: "Buy" },
];

export type Holding = { ticker: string; value: string | null };

/** One option the user builds. Nothing is filled in for them. */
export function OptionEditor({
  draft,
  holdings,
  hasLoan,
  onChange,
  onRemove,
  title,
}: {
  draft: OptionDraft;
  holdings: Holding[];
  /** False only when the account is known to have no loan. */
  hasLoan: boolean;
  onChange: (draft: OptionDraft) => void;
  onRemove?: () => void;
  title: string;
}) {
  const setRow = (i: number, patch: Partial<ChangeRow>) =>
    onChange({ ...draft, rows: draft.rows.map((r, j) => (j === i ? { ...r, ...patch } : r)) });
  return (
    <section aria-label={title} className="space-y-4 rounded-xl border border-border p-4">
      <div className="flex min-h-11 items-center justify-between gap-2">
        <h4 className="text-base font-semibold">{title}</h4>
        {onRemove && (
          <Button type="button" variant="ghost" className="h-11" onClick={onRemove}>
            Remove
          </Button>
        )}
      </div>
      {draft.rows.map((row, i) => (
        <RowEditor
          key={i}
          row={row}
          holdings={holdings}
          onChange={(patch) => setRow(i, patch)}
          onRemove={
            draft.rows.length > 1
              ? () => onChange({ ...draft, rows: draft.rows.filter((_, j) => j !== i) })
              : undefined
          }
        />
      ))}
      <Button
        type="button"
        variant="ghost"
        size="wrap"
        className="px-0 text-left text-primary"
        onClick={() => onChange({ ...draft, rows: [...draft.rows, emptyRow()] })}
      >
        + Change another holding too
      </Button>
      <ChoiceGroup
        legend={fundingQuestion(draft.rows)}
        options={fundingChoices(draft.rows, hasLoan)}
        value={draft.funding}
        onChange={(funding) => onChange({ ...draft, funding })}
      />
      {draft.funding === "external" && (
        <p className="text-sm text-muted-foreground">
          The account would then hold a different amount of money, so you see both sides with no better or worse.
        </p>
      )}
    </section>
  );
}

function fundingQuestion(rows: ChangeRow[]): string {
  const sides = new Set(rows.map((r) => r.side));
  if (sides.size === 1 && sides.has("sell")) return "Where does the money go?";
  if (sides.size === 1 && sides.has("buy")) return "Where does the money come from?";
  return "Where does the difference go or come from?";
}

export function fundingChoices(rows: ChangeRow[], hasLoan: boolean): { value: Funding; label: string }[] {
  const sides = new Set(rows.map((r) => r.side));
  const only = sides.size === 1 ? rows[0].side : null;
  const loan =
    only === "sell" ? (hasLoan ? "Repay the loan" : null) : only === "buy" ? "Borrow more" : "Loan";
  return [
    { value: "cash", label: only === "sell" ? "Keep it as cash" : only === "buy" ? "Use my cash" : "Cash" },
    ...(loan ? [{ value: "margin" as const, label: loan }] : []),
    {
      value: "external",
      label: only === "sell" ? "Take it out" : only === "buy" ? "Add new money" : "Outside money",
    },
  ];
}

/** "AAA ($10,000)"; a coin reads "Bitcoin (BTC), $11", not "Bitcoin (BTC) ($11)". */
function holdingOption(ticker: string, value: string): string {
  const label = tickerLabel(ticker);
  return label === ticker ? `${ticker} (${value})` : `${label}, ${value}`;
}

function RowEditor({
  row,
  holdings,
  onChange,
  onRemove,
}: {
  row: ChangeRow;
  holdings: Holding[];
  onChange: (patch: Partial<ChangeRow>) => void;
  onRemove?: () => void;
}) {
  return (
    <div className="space-y-3 border-b border-border pb-4">
      <ChoiceGroup
        legend="I would"
        options={SIDES}
        value={row.side}
        onChange={(side) =>
          // Only a holding can be sold.
          onChange(side === "sell" && row.other ? { side, ticker: "", other: false } : { side })
        }
      />
      <div className="grid gap-3 sm:grid-cols-2">
        <label className="block min-w-0 space-y-1 text-sm">
          <span className="font-medium">Holding</span>
          <select
            className={SELECT}
            value={row.other ? OTHER : row.ticker}
            onChange={(e) =>
              onChange(
                e.target.value === OTHER
                  ? { ticker: "", other: true }
                  : { ticker: e.target.value, other: false },
              )
            }
          >
            <option value="">Choose…</option>
            {holdings.map((h) => (
              <option key={h.ticker} value={h.ticker}>
                {h.value ? holdingOption(h.ticker, h.value) : tickerLabel(h.ticker)}
              </option>
            ))}
            {row.side !== "sell" && <option value={OTHER}>Another ticker…</option>}
          </select>
        </label>
        <label className="block min-w-0 space-y-1 text-sm">
          <span className="font-medium">Amount in dollars</span>
          <Input
            inputMode="decimal"
            autoComplete="off"
            value={row.amount}
            onChange={(e) => onChange({ amount: e.target.value })}
            className="h-11 text-base tabular-nums"
          />
        </label>
        {row.other && (
          <label className="block min-w-0 space-y-1 text-sm">
            <span className="font-medium">Ticker</span>
            <Input
              autoComplete="off"
              autoCapitalize="characters"
              value={row.ticker}
              onChange={(e) => onChange({ ticker: e.target.value.trim().toUpperCase() })}
              className="h-11 text-base uppercase"
            />
          </label>
        )}
      </div>
      {onRemove && (
        <Button type="button" variant="ghost" className="h-11 px-0" onClick={onRemove}>
          Remove this line
        </Button>
      )}
    </div>
  );
}

/** Free editing: the dollars the user would like in each holding. */
export function MixEditor({
  rows,
  canLoad,
  onLoad,
  onChange,
}: {
  rows: MixRow[];
  canLoad: boolean;
  onLoad: () => void;
  onChange: (rows: MixRow[]) => void;
}) {
  const setRow = (i: number, patch: Partial<MixRow>) =>
    onChange(rows.map((r, j) => (j === i ? { ...r, ...patch } : r)));
  return (
    <section aria-label="Practice mix" className="space-y-3 rounded-xl border border-border p-4">
      <p className="text-sm text-muted-foreground">
        Type any amount for any holding. The total does not have to match your account, so this is practice: you
        see both sides, with no better or worse.
      </p>
      {rows.map((row, i) => (
        <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] gap-2 sm:flex sm:items-center">
          <Input
            aria-label={`Ticker, line ${i + 1}`}
            autoCapitalize="characters"
            autoComplete="off"
            value={row.ticker}
            onChange={(e) => setRow(i, { ticker: e.target.value.toUpperCase() })}
            className="h-11 text-base uppercase sm:w-32"
          />
          <Input
            aria-label={`Dollars in ${tickerLabel(row.ticker) || `line ${i + 1}`}`}
            inputMode="decimal"
            autoComplete="off"
            value={row.value}
            onChange={(e) => setRow(i, { value: e.target.value })}
            className="h-11 text-right text-base tabular-nums sm:w-44"
          />
          <div className="col-span-2 flex justify-end gap-1">
            <Button type="button" variant="ghost" className="h-11 px-3" aria-label={`${tickerLabel(row.ticker) || "Line"} down 10%`} onClick={() => setRow(i, { value: scaleValue(row.value, 0.9) })}>
              −10%
            </Button>
            <Button type="button" variant="ghost" className="h-11 px-3" aria-label={`${tickerLabel(row.ticker) || "Line"} up 10%`} onClick={() => setRow(i, { value: scaleValue(row.value, 1.1) })}>
              +10%
            </Button>
            <Button type="button" variant="ghost" className="h-11 px-3" aria-label={`Remove ${tickerLabel(row.ticker) || `line ${i + 1}`}`} onClick={() => onChange(rows.filter((_, j) => j !== i))}>
              Remove
            </Button>
          </div>
        </div>
      ))}
      <div className="flex flex-wrap gap-2">
        <Button type="button" variant="outline" className="h-11" disabled={!canLoad} onClick={onLoad}>
          Start from my holdings
        </Button>
        <Button type="button" variant="outline" className="h-11" onClick={() => onChange([...rows, { ticker: "", value: "" }])}>
          Add a line
        </Button>
      </div>
    </section>
  );
}
