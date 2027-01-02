"use client";

/** What the account is worth, what one plain move would do to it, and what
 *  drives that. The first thing on the Analyze overview. */

import Link from "next/link";
import { KnownParts } from "@/components/simulate/known-parts";
import { KeepCurrent, TEST_A_CHANGE_ID } from "@/components/simulate/test-a-change";
import { useMoney } from "@/components/simulate/parts";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { pct } from "@/lib/account-format";
import { useAccountOverview } from "@/lib/account-queries";
import { useScenario } from "@/lib/account-session";
import { holdingName, priceTime } from "@/components/account/names";
import { PriceDays, priceProblem, valueLabel } from "@/components/account/price-days";

export function AccountSummary({ portfolioId }: { portfolioId: string | null }) {
  const money = useMoney();
  const scenario = useScenario(portfolioId);
  const overview = useAccountOverview(portfolioId, scenario.shockPct);
  const data = overview.data;
  if (!data) {
    if (!overview.isError) return <Skeleton className="h-40 w-full" />;
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-border bg-card p-5">
        <p className="text-sm">We could not load your account summary.</p>
        <Button type="button" variant="outline" className="h-11" onClick={overview.refetch}>
          Load it again
        </Button>
      </div>
    );
  }
  if (data.valuation.status !== "complete") {
    return <KnownParts overview={data} gaps={data.valuation.gaps} />;
  }
  const worst = data.scenario?.contributions[0];
  const total = data.scenario?.pnl_usd ?? 0;
  return (
    <section aria-label="Account summary" className="space-y-4 rounded-2xl border border-border bg-card p-5 sm:p-6">
      <div>
        <p className="text-sm text-muted-foreground">{valueLabel(data.valuation)}</p>
        <p className="break-words text-4xl font-semibold tracking-tight tabular-nums">
          {money.usd(data.valuation.net_equity)}
        </p>
        {priceProblem(data.valuation) ? (
          <PriceDays overview={data} className="mt-1" />
        ) : (
          <p className="text-sm text-muted-foreground">{priceTime(data.valuation)}</p>
        )}
      </div>
      <KeepCurrent overview={data} limitUsd={scenario.limitUsd} />
      {worst && worst.pnl_usd !== 0 && (
        <p className="text-sm">
          <span className="font-medium">Main driver:</span> {holdingName(worst.ticker)}, {money.signedUsd(worst.pnl_usd)} of it
          {total !== 0 && ` (${pct(worst.pnl_usd / total, 0)})`}.
        </p>
      )}
      <Link
        href={`/analyze?view=stress#${TEST_A_CHANGE_ID}`}
        className="inline-flex min-h-11 items-center rounded-full bg-primary px-5 text-sm font-medium text-primary-foreground"
      >
        Test a change
      </Link>
    </section>
  );
}
