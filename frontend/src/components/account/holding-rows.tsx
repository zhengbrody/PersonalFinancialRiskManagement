"use client";

/**
 * The active book, one row per holding: name, amount, share of the account, and
 * either its last price change or its part in the chosen price move. A row
 * opens to show where the price came from and what the holding does to the
 * account.
 */

import { useId, useState } from "react";
import Link from "next/link";
import { Badge } from "@/components/ui/badge";
import { WorkspaceIcon } from "@/components/ui/workspace-icon";
import { day, pct, quantity, signedPct, usd as plainUsd } from "@/lib/account-format";
import type { AccountOverview } from "@/lib/account-schemas";
import { useAmounts } from "@/lib/account-session";
import { cn } from "@/lib/utils";
import { gapText, isCryptoPosition, moveSubject, positionName } from "./names";
import { moveText, TEST_A_CHANGE } from "./scenario-check";

type Position = AccountOverview["positions"][number];
type Column = "change" | "scenario";

const SOURCES: Record<string, string> = {
  massive: "Massive",
  yfinance: "Yahoo Finance",
  fmp: "FMP",
  manual: "Entered by you",
};

/** Largest first; holdings without a value last, in a stable order. */
function bySize(a: Position, b: Position): number {
  return (
    (b.market_value ?? -Infinity) - (a.market_value ?? -Infinity) || a.ticker.localeCompare(b.ticker)
  );
}

export function HoldingRows({
  overview,
  scenario,
  scenarioFailed,
}: {
  overview: AccountOverview;
  /** The same account under the chosen move, or undefined while it loads. */
  scenario: AccountOverview | undefined;
  scenarioFailed: boolean;
}) {
  const [column, setColumn] = useState<Column>("change");
  const { usd } = useAmounts();
  const v = overview.valuation;
  const move = scenario?.scenario;
  const inScenario = new Map(scenario?.positions.map((p) => [p.ticker, p.scenario_pnl_usd]));
  const positions = [...overview.positions].sort(bySize);
  const subject = moveSubject(overview.positions);
  const cashShare =
    v.status === "complete" && v.gross_assets ? pct(v.cash / v.gross_assets) : null;

  return (
    <section aria-labelledby="holdings-title">
      <div className="flex flex-wrap items-center justify-between gap-x-4">
        <h2 id="holdings-title" className="text-lg font-semibold">
          What you hold
        </h2>
        <div role="group" aria-label="Show for each holding" className="-mr-2 flex">
          {(
            [
              ["change", "Price change"],
              ["scenario", move ? `If ${subject.short} ${moveText(move.shock_pct)}` : "Price move"],
            ] as const
          ).map(([key, label]) => (
            <button
              key={key}
              type="button"
              aria-pressed={column === key}
              onClick={() => setColumn(key)}
              className={cn(
                "min-h-11 rounded-full px-3 text-sm font-medium",
                column === key ? "bg-accent" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {label}
            </button>
          ))}
        </div>
      </div>
      <ul className="mt-2 divide-y divide-border border-y border-border">
        {positions.map((p) => (
          <HoldingRow
            key={p.ticker}
            position={p}
            column={column}
            effect={inScenario.get(p.ticker)}
            move={move}
            subject={subject.short}
            loading={!scenario && !scenarioFailed}
          />
        ))}
        <li className="flex min-h-14 items-center justify-between gap-4 py-2 pr-7">
          <span>
            <span className="block text-[0.9375rem] font-medium">Cash</span>
            {cashShare && (
              <span className="block text-[0.8125rem] text-muted-foreground">
                {cashShare} of assets
              </span>
            )}
          </span>
          <span className="text-[0.9375rem] font-medium">{usd(v.cash)}</span>
        </li>
        {v.margin_loan > 0 && (
          <li className="flex min-h-14 items-center justify-between gap-4 py-2 pr-7">
            <span className="text-[0.9375rem] font-medium">Loan</span>
            <span className="text-[0.9375rem] font-medium">{usd(-v.margin_loan)}</span>
          </li>
        )}
      </ul>
    </section>
  );
}

function HoldingRow({
  position: p,
  column,
  effect,
  move,
  subject,
  loading,
}: {
  position: Position;
  column: Column;
  effect: number | null | undefined;
  move: AccountOverview["scenario"];
  /** "stocks", or "stocks and coins" when coins are in the move. */
  subject: string;
  loading: boolean;
}) {
  const [open, setOpen] = useState(false);
  const detailsId = useId();
  const { hidden, usd, signedUsd } = useAmounts();
  const name = positionName(p);
  const isCoin = isCryptoPosition(p);
  const amount = column === "change" ? p.price_change_usd : effect;

  let second: string;
  if (column === "scenario") {
    second = effect != null ? signedUsd(effect) : loading ? "Loading…" : "Not known";
  } else if (p.price_change_usd == null) {
    second = "No change shown";
  } else {
    const share = p.price_change_pct == null ? null : signedPct(p.price_change_pct, 2);
    second = hidden ? (share ?? "Hidden") : `${signedUsd(p.price_change_usd)}${share ? ` (${share})` : ""}`;
  }
  const share = move && effect != null && move.pnl_usd !== 0 ? effect / move.pnl_usd : null;

  return (
    <li>
      <button
        type="button"
        aria-expanded={open}
        aria-controls={detailsId}
        onClick={() => setOpen((v) => !v)}
        className="flex min-h-14 w-full items-center gap-3 py-2 text-left hover:bg-accent/50"
      >
        <span className="min-w-0 flex-1">
          <span className="block break-words text-[0.9375rem] font-medium">
            {name}
            {isCoin && (
              <>
                {" "}
                <Badge className="ml-1 align-middle">Crypto</Badge>
              </>
            )}
          </span>
          <span className={cn("block text-[0.8125rem]", p.gap ? "text-warning" : "text-muted-foreground")}>
            {p.gap ? gapText(p.gap) : p.weight != null ? `${pct(p.weight)} of assets` : "Share not known"}
          </span>
        </span>
        <span className="shrink-0 text-right">
          <span className="block text-[0.9375rem] font-medium">
            {p.market_value == null ? "Not known" : usd(p.market_value)}
          </span>
          <span
            className={cn(
              "block text-[0.8125rem]",
              amount == null || amount === 0
                ? "text-muted-foreground"
                : amount > 0
                  ? "text-success"
                  : "text-destructive",
            )}
          >
            {second}
          </span>
        </span>
        <WorkspaceIcon
          name="chevron"
          className={cn("h-4 w-4 shrink-0 text-muted-foreground", open && "rotate-180")}
        />
      </button>
      <div id={detailsId} hidden={!open} className="pb-4">
        <dl className="grid gap-x-8 text-sm sm:grid-cols-2">
          <Detail
            label="Quantity and price"
            value={
              p.quantity == null
                ? "Not known"
                : `${hidden ? "Hidden" : quantity(p.quantity, { crypto: isCoin })} at ${plainUsd(p.price, { price: true })}`
            }
          />
          <Detail label="Price from" value={p.source ? (SOURCES[p.source] ?? p.source) : "Not known"} />
          <Detail label="Price date" value={p.price_as_of ? day(p.price_as_of) : "Not known"} />
          <Detail
            label={move ? `If all your ${subject} ${moveText(move.shock_pct)}` : "In a price move"}
            value={
              effect == null
                ? p.kind === "option"
                  ? "Options are not in this test"
                  : "Not known"
                : `${signedUsd(effect)}${share != null ? `, ${pct(share, 0)} of the total` : ""}`
            }
          />
        </dl>
        <div className="mt-2 flex flex-wrap gap-x-6">
          <Link
            href={TEST_A_CHANGE}
            className="inline-flex min-h-11 items-center text-[0.9375rem] font-semibold text-primary hover:underline"
          >
            Test a change
          </Link>
          <Link
            href="/analyze?view=drivers"
            className="inline-flex min-h-11 items-center text-[0.9375rem] font-medium text-primary hover:underline"
          >
            See what drives risk
          </Link>
          {/* Research is company research; a coin has none. */}
          {p.kind === "equity" && !isCoin && (
            <Link
              href={`/research?ticker=${encodeURIComponent(p.ticker)}`}
              className="inline-flex min-h-11 items-center text-[0.9375rem] font-medium text-primary hover:underline"
            >
              Price history and facts
            </Link>
          )}
        </div>
      </div>
    </li>
  );
}

function Detail({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-4 border-b border-border py-2 sm:block">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words text-right font-medium sm:text-left">{value}</dd>
    </div>
  );
}
