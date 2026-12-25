"use client";

/** An opened plan: the figures as signed when it was saved, and next to them the
 *  account today when the user asks and the server can work it out the same way. */

import Link from "next/link";
import { CompareTable } from "@/components/simulate/compare-table";
import { moved, sameAmount, useMoney } from "@/components/simulate/parts";
import { Button } from "@/components/ui/button";
import { day } from "@/lib/account-format";
import type { AccountPlanReview, SavedAccountPlan } from "@/lib/account-schemas";
import { describePlan, everyHoldingIn } from "@/lib/whatif";

export function PlanReview({
  saved,
  review,
  comparing,
  onCompare,
  onRunAgain,
}: {
  saved: SavedAccountPlan;
  review?: AccountPlanReview;
  comparing: boolean;
  onCompare: () => void;
  onRunAgain: () => void;
}) {
  const money = useMoney();
  const now = review?.status === "comparable" ? review.now : null;
  const expected = saved.plan.side.scenario_pnl_usd;
  return (
    <div className="space-y-4 border-t border-border pt-4 text-sm">
      <div className="space-y-1">
        <p>
          <span className="font-medium">What you tested:</span> {describePlan(saved.plan.plan, money.usd)}
        </p>
        <p className="text-muted-foreground">
          If {everyHoldingIn(saved.snapshot.sources, [saved.baseline, saved.plan.side])}{" "}
          {moved(saved.shock_pct)}, you expected{" "}
          {sameAmount(expected, saved.baseline.scenario_pnl_usd)
            ? `no change: ${money.signedUsd(expected)} either way.`
            : `${money.signedUsd(expected)} with the change instead of ${money.signedUsd(saved.baseline.scenario_pnl_usd)}.`}
        </p>
      </div>

      {review?.status === "version_changed" && (
        <p role="status">
          We now work these figures out in a different way, so today cannot be compared with that day. These
          are the figures you saved. Run it again for today&apos;s.
        </p>
      )}
      {review?.status === "account_incomplete" && (
        <p role="status">
          Some holdings have no usable value today, so we cannot compare. These are the figures you saved.{" "}
          {money.text(review.status_detail ?? "")}{" "}
          <Link href="/portfolios" className="font-medium text-primary underline">
            Fix this in Holdings
          </Link>
        </p>
      )}
      {now && review?.status_detail && <p className="font-medium">{money.text(review.status_detail)}</p>}

      <CompareTable
        columns={[
          { key: "then", title: `Saved ${day(saved.confirmed_at)}`, side: saved.baseline, showDifferences: false },
          ...(now ? [{ key: "now", title: "Your account now", side: now, showDifferences: true }] : []),
        ]}
        shockPct={saved.shock_pct}
        limitUsd={saved.loss_limit_usd}
      />
      <p className="text-muted-foreground">
        {now && review?.now_price_as_of === saved.snapshot.price_as_of
          ? `Both sides use prices from ${day(saved.snapshot.price_as_of)}`
          : `Prices from ${day(saved.snapshot.price_as_of)}${now ? ` and ${day(review?.now_price_as_of)}` : ""}`}
        . Fees, tax and loan interest are not included.
      </p>

      {now && review?.net_equity_change && (
        <section aria-label="What moved net equity" className="space-y-1">
          <h4 className="font-medium">
            What moved net equity ({money.signedUsd(now.net_equity - saved.baseline.net_equity)})
          </h4>
          <dl className="divide-y divide-border">
            {(
              [
                ["Prices moved", review.net_equity_change.price_effect_usd],
                ["You changed what you hold", review.net_equity_change.holdings_effect_usd],
                ["Your cash and loan changed", review.net_equity_change.cash_and_loan_effect_usd],
                ["Not explained", review.net_equity_change.unexplained_usd],
              ] as const
            ).map(([label, value]) => (
              <div key={label} className="flex justify-between gap-3 py-2">
                <dt className="text-muted-foreground">{label}</dt>
                <dd className="font-medium tabular-nums">{value == null ? "Not known" : money.signedUsd(value)}</dd>
              </div>
            ))}
          </dl>
        </section>
      )}

      {review != null && review.stale_assumptions.length > 0 && (
        <section aria-label="What no longer matches" className="space-y-1">
          <h4 className="font-medium">What no longer matches</h4>
          <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
            {review.stale_assumptions.map((text) => (
              <li key={text}>{money.text(text)}</li>
            ))}
          </ul>
        </section>
      )}

      {review && (
        <p className="text-muted-foreground">
          {review.execution_evidence === "ledger_matches_direction" &&
            "Your imported trades include some in the same direction after you saved this. "}
          Holdings changes do not prove this plan was carried out.
        </p>
      )}
      <div className="flex flex-wrap gap-2">
        <Button type="button" className="h-11" disabled={comparing} onClick={onCompare}>
          {comparing ? "Checking…" : review ? "Check again" : "Compare with today"}
        </Button>
        <Button type="button" variant="outline" className="h-11" onClick={onRunAgain}>
          Run it again
        </Button>
      </div>
    </div>
  );
}
