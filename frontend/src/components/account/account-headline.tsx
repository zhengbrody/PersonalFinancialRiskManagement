"use client";

/**
 * The account's value, first on the page. A complete valuation shows net
 * equity; a partial one shows only what is known, names the gaps and offers the
 * fix. It never calls a partial figure net equity.
 */

import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { WorkspaceIcon } from "@/components/ui/workspace-icon";
import { day, signedPct } from "@/lib/account-format";
import type { AccountOverview } from "@/lib/account-schemas";
import { useAmounts } from "@/lib/account-session";
import { cn } from "@/lib/utils";
import { gapText, holdingName, priceTime } from "./names";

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
}: {
  overview: AccountOverview;
  onRecheck: () => void;
  rechecking: boolean;
}) {
  const { usd } = useAmounts();
  const v = overview.valuation;
  const complete = v.status === "complete" && v.net_equity != null;

  return (
    <section aria-label="Account value">
      <h2 className="text-sm text-muted-foreground">
        {complete ? "Net equity" : v.status === "unavailable" ? "Account value" : "Known value"}
      </h2>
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
      {complete ? (
        <>
          <PriceChange change={overview.price_change} />
          <p className="text-[0.8125rem] text-muted-foreground">{priceTime(v)}</p>
          <Notes notes={overview.notes} />
        </>
      ) : (
        <>
          {v.status === "partial" && (
            <p className="mt-1 text-sm text-muted-foreground">
              {v.valued_count} of {v.holdings_count} holdings have a price, so this is not your net
              equity. It includes your cash
              {v.margin_loan > 0 ? " and does not take off your loan" : ""}.{" "}
              <span className="inline-block">{priceTime(v)}</span>
            </p>
          )}
          {v.status === "partial" && <Notes notes={overview.notes} />}
          <Gaps overview={overview} onRecheck={onRecheck} rechecking={rechecking} />
        </>
      )}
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
    <>
      <p className={cn("font-medium", up && "text-success", down && "text-destructive")}>
        {up && <span aria-hidden="true">▲ </span>}
        {down && <span aria-hidden="true">▼ </span>}
        {hidden ? (pct ?? "Hidden") : `${signedUsd(change.amount_usd)}${pct ? ` (${pct})` : ""}`}
      </p>
      <p className="text-[0.8125rem] text-muted-foreground">
        Since previous close · current holdings
        {change.from_date && change.to_date && (
          <> · <span className="whitespace-nowrap">{`${day(change.from_date)} to ${day(change.to_date)}`}</span></>
        )}
        {change.covered_count < change.total_count &&
          ` · ${change.covered_count} of ${change.total_count} holdings`}
      </p>
    </>
  );
}

/** What the server says the figures leave out, or which date they use (a coin
 *  is valued on the stocks' session date, so on a weekend it is Friday's). */
function Notes({ notes }: { notes: string[] }) {
  if (notes.length === 0) return null;
  return (
    <ul aria-label="About these figures" className="mt-1 space-y-0.5">
      {notes.map((note) => (
        <li key={note} className="text-[0.8125rem] text-muted-foreground">
          {note}
        </li>
      ))}
    </ul>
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
