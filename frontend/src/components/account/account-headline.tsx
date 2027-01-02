"use client";

/**
 * The account's value, first on the page. A complete valuation shows net
 * equity; a partial one shows only what is known, names the gaps and offers the
 * fix. It never calls a partial figure net equity.
 */

import type { ReactNode } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { WorkspaceIcon } from "@/components/ui/workspace-icon";
import { day, signedPct } from "@/lib/account-format";
import type { AccountOverview } from "@/lib/account-schemas";
import { useAmounts } from "@/lib/account-session";
import { cn } from "@/lib/utils";
import { gapText, holdingName, priceTime } from "./names";
import { offSession, PriceDays, priceProblem, valueLabel } from "./price-days";

function AmountsToggle() {
  const { hidden, toggle } = useAmounts();
  return (
    <button
      type="button"
      onClick={toggle}
      aria-pressed={hidden}
      aria-label="Hide amounts"
      title={hidden ? "Show amounts" : "Hide amounts"}
      className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-muted-foreground hover:bg-accent hover:text-foreground"
    >
      <WorkspaceIcon name={hidden ? "eye-off" : "eye"} />
    </button>
  );
}

/** The same height as a complete valuation, so nothing jumps when it arrives. */
export function HeadlineSkeleton() {
  return (
    <div aria-busy="true" aria-label="Loading your account value" className="min-h-[8.25rem]">
      <p className="text-sm text-muted-foreground">Net equity</p>
      <Skeleton className="mt-2 h-9 w-48" />
      <Skeleton className="mt-3 h-4 w-32" />
      <Skeleton className="mt-2 h-4 w-64 max-w-full" />
    </div>
  );
}

export function AccountHeadline({
  overview,
  onRecheck,
  rechecking,
  children,
}: {
  overview: AccountOverview;
  onRecheck: () => void;
  rechecking: boolean;
  /** The choice of prices, next to what it is about. */
  children?: ReactNode;
}) {
  const { usd } = useAmounts();
  const v = overview.valuation;
  const complete = v.status === "complete" && v.net_equity != null;

  return (
    <section aria-label="Account value">
      <h2 className="text-sm text-muted-foreground">{valueLabel(v)}</h2>
      <div className="flex min-h-11 items-center gap-1">
        {v.status === "unavailable" ? (
          <p className="text-xl font-medium">We could not value this account</p>
        ) : (
          <p
            data-testid="today-net-equity"
            className="min-w-0 break-words text-money font-semibold tracking-tight"
          >
            {usd(complete ? v.net_equity : v.known_value)}
          </p>
        )}
        <AmountsToggle />
      </div>
      {complete && <PriceChange change={overview.price_change} />}
      {v.status === "partial" && (
        <p className="mt-1 text-sm text-muted-foreground">
          {v.valued_count} of {v.holdings_count} holdings have a price, so this is not your net
          equity. It includes your cash
          {v.margin_loan > 0 ? " and does not take off your loan" : ""}.
        </p>
      )}
      <PriceDays overview={overview} className="mt-1" />
      {children}
      {v.status !== "unavailable" && <HowCalculated overview={overview} />}
      {!complete && <Gaps overview={overview} onRecheck={onRecheck} rechecking={rechecking} />}
    </section>
  );
}

/** Shown only when the server could verify it. */
function PriceChange({ change }: { change: AccountOverview["price_change"] }) {
  const { hidden, signedUsd } = useAmounts();
  if (change.amount_usd == null) return null;
  const up = change.amount_usd > 0;
  const down = change.amount_usd < 0;
  const pct = change.pct == null ? null : signedPct(change.pct, 2);
  return (
    <p className="text-sm text-muted-foreground">
      <span className={cn("text-base font-medium text-foreground", up && "text-success", down && "text-destructive")}>
        {up && <span aria-hidden="true">▲ </span>}
        {down && <span aria-hidden="true">▼ </span>}
        {hidden ? (pct ?? "Hidden") : `${signedUsd(change.amount_usd)}${pct ? ` (${pct})` : ""}`}
      </span>{" "}
      since {change.from_date ? `the ${day(change.from_date)} close` : "the previous close"}
      {change.covered_count < change.total_count && (
        <span className="whitespace-nowrap">{` · ${change.covered_count} of ${change.total_count} holdings`}</span>
      )}
    </p>
  );
}

/** Ordinary explanations, closed. Anything wrong with the figures is said
 *  outside, where it cannot be missed. */
function HowCalculated({ overview }: { overview: AccountOverview }) {
  const { valuation: v, price_change: change } = overview;
  // With mixed or old prices the first note says so, and PriceDays already has.
  const problem = priceProblem(v);
  const notes = problem ? overview.notes.slice(1) : overview.notes;
  const others = offSession(v);
  const from = problem ? null : priceTime(v);
  const lines = [
    change.amount_usd != null && change.from_date && change.to_date
      ? `The price change is from the ${day(change.from_date)} close to ${day(change.to_date)}.`
      : null,
    others.length > 0 ? `Priced on another day: ${others.join(", ")}.` : null,
    ...notes,
  ].filter((line) => line !== null);
  if (lines.length === 0) return <p className="text-[0.8125rem] text-muted-foreground">{from}</p>;
  return (
    <details className="text-[0.8125rem] text-muted-foreground">
      <summary className="flex min-h-11 w-fit cursor-pointer items-center">
        <span>
          {from && `${from} · `}
          <span className="font-medium text-primary">How this is calculated</span>
        </span>
      </summary>
      <ul aria-label="About these figures" className="space-y-1 pb-3">
        {lines.map((line) => (
          <li key={line}>{line}</li>
        ))}
      </ul>
    </details>
  );
}

function Gaps({
  overview,
  onRecheck,
  rechecking,
}: {
  overview: AccountOverview;
  onRecheck: () => void;
  rechecking: boolean;
}) {
  const gaps = overview.valuation.gaps;
  return (
    <div className="mt-4 border-t border-border pt-4">
      {gaps.length > 0 && (
        <>
          <h3 className="text-[0.9375rem] font-medium">What is missing</h3>
          <ul className="mt-1 divide-y divide-border">
            {gaps.map((g) => (
              <li key={g.ticker} className="py-2 text-sm">
                <span className="font-medium">{holdingName(g.ticker)}</span>{" "}
                <span className="text-warning">{gapText(g.reason, g.last_price_date)}</span>
                <span className="block text-muted-foreground">{g.fix}</span>
              </li>
            ))}
          </ul>
        </>
      )}
      <div className="mt-3 flex flex-wrap gap-2">
        <Link href={`/portfolios/${overview.portfolio_id}/edit`} className="workspace-primary">
          Fix in Holdings
        </Link>
        <Button
          type="button"
          variant="ghost"
          className="min-h-11"
          disabled={rechecking}
          onClick={onRecheck}
        >
          {rechecking ? "Checking…" : "Check prices again"}
        </Button>
      </div>
    </div>
  );
}
