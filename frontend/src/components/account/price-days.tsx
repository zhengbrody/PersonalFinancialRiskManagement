"use client";

/**
 * Which days the prices behind a value are from. A price can exist and still be
 * from another day than the rest; then the total is an estimate, and nothing
 * about the whole account may be claimed from it.
 */

import { Button } from "@/components/ui/button";
import { day, pct } from "@/lib/account-format";
import type { AccountOverview } from "@/lib/account-schemas";
import { cn } from "@/lib/utils";
import { holdingName, moveSubject } from "./names";

type Valuation = AccountOverview["valuation"];
const NAMED = 3;

/** Null when the prices are fine, and when an older server does not say. */
export function priceProblem(v: Valuation): "mixed_prices" | "stale_prices" | null {
  if (v.timing?.alignment === "mixed") return "mixed_prices";
  return v.timing?.freshness === "behind" ? "stale_prices" : null;
}

/** What the amount may be called. */
export function valueLabel(v: Valuation): string {
  if (v.status === "unavailable") return "Account value";
  if (v.status === "partial" || v.net_equity == null) return "Known value";
  if (v.valued_at === "close" && v.timing?.alignment === "one_session") {
    return `Net equity at the ${day(v.timing.session)} close`;
  }
  return priceProblem(v) ? "Estimated net equity" : "Net equity";
}

/** "BBB (Dec 16)", largest first, as the server lists them. */
export function offSession(v: Valuation): string[] {
  return (v.timing?.off_session ?? []).map((h) => `${holdingName(h.ticker)} (${day(h.session)})`);
}

/** Always visible, unlike an ordinary explanation. Nothing when all is well. */
export function PriceDays({ overview, className }: { overview: AccountOverview; className?: string }) {
  const { timing } = overview.valuation;
  const problem = priceProblem(overview.valuation);
  if (!timing || !problem) return null;
  if (problem === "stale_prices") {
    const behind = timing.sessions_behind;
    return (
      <p className={cn("text-sm text-warning", className)}>
        The newest prices are from {day(timing.session)}
        {behind != null && `, ${behind} market days ago`}.
      </p>
    );
  }
  const others = offSession(overview.valuation);
  const more = others.length - NAMED;
  return (
    <div className={cn("text-sm", className)}>
      <p className="text-warning">
        Prices are from different days, {day(timing.oldest_session)} to {day(timing.newest_session)}.
      </p>
      <p className="text-muted-foreground">
        {timing.same_session_count} of {timing.priced_count} {moveSubject(overview.positions).plural}
        {timing.same_session_share != null && ` (${pct(timing.same_session_share, 0)} of their value)`} are
        from {day(timing.session)}. From another day: {others.slice(0, NAMED).join(", ")}
        {more > 0 && ` and ${more} more`}.
      </p>
    </div>
  );
}

/** One day for everything, when the latest prices are not from one day. */
export function PriceChoice({
  valuation: v,
  loading,
  failed,
  onChoose,
}: {
  valuation: Valuation;
  loading: boolean;
  failed: boolean;
  onChoose: (prices: "latest" | "close") => void;
}) {
  const close = v.common_close;
  const atClose = v.valued_at === "close";
  if (!close || (!atClose && priceProblem(v) !== "mixed_prices")) return null;
  if (!close.session) {
    return (
      <p className="mt-1 text-sm text-muted-foreground">
        No closing day in the past week covers all of them. Missing:{" "}
        {close.missing.map(holdingName).join(", ")}.
      </p>
    );
  }
  return (
    <div role="group" aria-label="Which prices to use" className="-ml-3 flex flex-wrap items-center gap-x-1">
      {(
        [
          ["latest", "Latest estimate"],
          ["close", `Common close (${day(close.session)})`],
        ] as const
      ).map(([prices, label]) => {
        const shown = (prices === "close") === atClose;
        return (
          <Button
            key={prices}
            type="button"
            variant="ghost"
            aria-pressed={shown}
            className={cn("h-auto min-h-11 whitespace-normal rounded-full px-3", shown ? "bg-accent" : "text-muted-foreground")}
            onClick={() => onChoose(prices)}
          >
            {label}
          </Button>
        );
      })}
      <span role="status" className="text-sm text-muted-foreground">
        {loading ? "Loading…" : failed ? "We could not load those prices. Try again." : ""}
      </span>
    </div>
  );
}
