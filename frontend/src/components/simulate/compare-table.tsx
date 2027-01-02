"use client";

/**
 * Two to three account states side by side, always the same rows in the same
 * order. On a phone each label sits above its own row of figures, so nothing
 * scrolls sideways. `showDifferences` must come from isComparable (or a
 * comparable review): without it the figures stand alone, with no colour.
 */

import type { CompareSide } from "@/lib/account-schemas";
import { pct } from "@/lib/account-format";
import { moved, sameAmount, useMoney } from "@/components/simulate/parts";
import { cn } from "@/lib/utils";
import { anyCoin, tickerLabel } from "@/lib/crypto-assets";
import { everyHoldingIn } from "@/lib/whatif";

export type CompareColumn = {
  key: string;
  title: string;
  side: CompareSide;
  showDifferences: boolean;
};

type Tone = "good" | "bad" | null;
type Cell = { main: string; note?: string; tone?: Tone };

const TONE: Record<"good" | "bad", string> = { good: "text-success", bad: "text-destructive" };

export function CompareTable({
  columns,
  shockPct,
  limitUsd,
  stacked = false,
}: {
  columns: CompareColumn[];
  shockPct: number;
  limitUsd: number | null | undefined;
  /** Keep the phone layout, for a narrow panel on a wide screen. */
  stacked?: boolean;
}) {
  const money = useMoney();
  const base = columns[0].side;

  const plain = (read: (s: CompareSide) => number) => (c: CompareColumn, i: number): Cell => {
    const value = read(c.side);
    const diff = value - read(base);
    return {
      main: money.usd(value),
      note:
        i === 0 || !c.showDifferences
          ? undefined
          : sameAmount(diff, 0)
            ? "No change"
            : money.signedUsd(diff),
    };
  };
  const outcome = (read: (s: CompareSide) => number, share?: (s: CompareSide) => number) =>
    (c: CompareColumn, i: number): Cell => {
      const value = read(c.side);
      const diff = value - read(base);
      const word = value < 0 || read(base) < 0 ? "loss" : "gain";
      const bigger = word === "loss" ? diff < 0 : diff > 0;
      return {
        main: `${money.signedUsd(value)}${share ? ` (${pct(Math.abs(share(c.side)))})` : ""}`,
        note:
          i === 0 || !c.showDifferences
            ? undefined
            : sameAmount(diff, 0)
              ? "No change"
              : `${money.usd(Math.abs(diff))} ${bigger ? "bigger" : "smaller"} ${word}`,
        tone: i === 0 || !c.showDifferences || sameAmount(diff, 0) ? null : diff > 0 ? "good" : "bad",
      };
    };

  const rows: { label: string; hint?: string; cell: (c: CompareColumn, i: number) => Cell }[] = [
    {
      label: `If ${everyHoldingIn(null, columns.map((c) => c.side))} ${moved(shockPct)}`,
      hint: "Dollars, and share of net equity",
      cell: outcome((s) => s.scenario_pnl_usd, (s) => s.scenario_pct_of_net_equity),
    },
    {
      label: "Room under your limit",
      hint: limitUsd == null ? "You have not set one" : `Your limit: ${money.usd(limitUsd)}`,
      cell: (c) => {
        const left = c.side.limit_remaining_usd;
        if (limitUsd == null || left == null) return { main: "Not set" };
        if (sameAmount(left, 0)) return { main: "Exactly at it" };
        return left > 0
          ? { main: `${money.usd(left)} left` }
          : { main: `${money.usd(-left)} over`, tone: c.showDifferences ? "bad" : null };
      },
    },
    {
      label: `If they ${moved(-shockPct)} instead`,
      cell: outcome((s) => s.opposite_pnl_usd),
    },
    { label: "Cash", cell: plain((s) => s.cash) },
    { label: "Loan", cell: plain((s) => s.margin_loan) },
    { label: "Net equity", hint: "What you own after the loan", cell: plain((s) => s.net_equity) },
  ];

  const grid = cn(
    "grid gap-x-3 gap-y-1",
    columns.length === 1 && "grid-cols-1",
    columns.length === 2 && "grid-cols-2",
    columns.length === 3 && "grid-cols-3",
    !stacked && columns.length === 1 && "sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)]",
    !stacked && columns.length === 2 && "sm:grid-cols-[minmax(0,1.3fr)_repeat(2,minmax(0,1fr))]",
    !stacked && columns.length === 3 && "sm:grid-cols-[minmax(0,1.3fr)_repeat(3,minmax(0,1fr))]",
  );
  const labelCell = cn("col-span-full min-w-0", !stacked && "sm:col-span-1");

  return (
    <div role="table" aria-label="Side by side" className="divide-y divide-border">
      <div role="row" className={cn(grid, "pb-2")}>
        <span role="columnheader" className={cn(labelCell, "sr-only", !stacked && "sm:not-sr-only")}>
          <span className="sr-only">Measure</span>
        </span>
        {columns.map((c) => (
          <span role="columnheader" key={c.key} className="min-w-0 break-words text-sm font-semibold">
            {c.title}
          </span>
        ))}
      </div>
      {rows.map((row) => (
        <div role="row" key={row.label} className={cn(grid, "py-2.5")}>
          <div role="rowheader" className={labelCell}>
            <p className="text-sm text-foreground">
              {row.label}
              {row.hint && (
                <>
                  {" "}
                  <span className={cn("text-xs text-muted-foreground", !stacked && "sm:block")}>{row.hint}</span>
                </>
              )}
            </p>
          </div>
          {columns.map((c, i) => {
            const cell = row.cell(c, i);
            return (
              <div role="cell" key={c.key} className="min-w-0 break-words tabular-nums">
                <p className="text-base font-semibold">{cell.main}</p>
                {cell.note && (
                  <p className={cn("text-xs", cell.tone ? TONE[cell.tone] : "text-muted-foreground")}>
                    {cell.note}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

/** The figures most people do not need first. Values only, no verdicts. */
export function MoreNumbers({ columns, stacked = false }: { columns: CompareColumn[]; stacked?: boolean }) {
  const money = useMoney();
  // The largest-holding share is of everything held, coins included.
  const held = anyCoin(columns.flatMap((c) => c.side.positions.map((p) => p.ticker)))
    ? "your stocks, funds and coins"
    : "your stocks and funds";
  const rows: { label: string; read: (s: CompareSide) => string }[] = [
    { label: "Yearly ups and downs (volatility)", read: (s) => (s.historical ? pct(s.historical.annual_volatility) : "Not available") },
    {
      label: "A bad day: about 1 day in 20 was worse (one-day VaR)",
      read: (s) =>
        s.historical
          ? `${money.usd(s.historical.var_95_1d_usd)} (${pct(s.historical.var_95_1d_pct)})`
          : "Not available",
    },
    {
      label: `Largest holding, share of ${held}`,
      read: (s) =>
        s.largest_position && s.largest_position_weight != null
          ? `${tickerLabel(s.largest_position)} ${pct(s.largest_position_weight)}`
          : "None",
    },
    { label: "Everything you hold compared with net equity (leverage)", read: (s) => `${s.leverage.toFixed(2)}×` },
    { label: "Health score, out of 1000", read: (s) => (s.historical ? String(s.historical.health_score) : "Not available") },
  ];
  return (
    <dl className="space-y-3">
      {rows.map((row) => (
        <div key={row.label}>
          <dt className="text-xs text-muted-foreground">{row.label}</dt>
          {columns.map((c) => (
            <dd
              key={c.key}
              className={cn("flex justify-between gap-3 text-sm tabular-nums", !stacked && "sm:max-w-md")}
            >
              <span className="text-muted-foreground">{c.title}</span>
              <span className="text-right font-medium">{row.read(c.side)}</span>
            </dd>
          ))}
        </div>
      ))}
    </dl>
  );
}
