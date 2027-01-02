"use client";

/** What a run found: the account as it is next to the change, then in words. */

import { day } from "@/lib/account-format";
import type { AccountComparison, PlanResult } from "@/lib/account-schemas";
import { type CompareColumn, CompareTable, MoreNumbers } from "@/components/simulate/compare-table";
import { moved, sameAmount, useMoney } from "@/components/simulate/parts";
import { SavePlan } from "@/components/simulate/save-plan";
import { DetailSection } from "@/components/ui/detail-section";
import { describePlan, everyHoldingIn, isComparable, isExampleData } from "@/lib/whatif";
import { tickerLabel } from "@/lib/crypto-assets";

/** Which recent listings every side starts at, and which the rest of the account stands in for. */
function newListings({ window_limited_by, stood_in_for }: AccountComparison["snapshot"]) {
  const listed = (tickers: string[], rest: string) =>
    tickers.length > 0
      ? ` ${tickers.map(tickerLabel).join(", ")} ${tickers.length > 1 ? "were" : "was"} listed less than a year ago${rest}`
      : "";
  return (
    listed(window_limited_by.filter((t) => !stood_in_for.includes(t)), ", so every side starts there.") +
    listed(stood_in_for, ". For the days before, the rest of the account stands in.")
  );
}

export function CompareResult({
  comparison,
  outdated,
  stacked = false,
  onSaved,
}: {
  comparison: AccountComparison;
  outdated: boolean;
  stacked?: boolean;
  onSaved: (resultId: string) => void;
}) {
  const money = useMoney();
  if (isExampleData(comparison)) {
    return <p className="text-sm">This answer used example prices, not your holdings, so it is not shown.</p>;
  }
  const { snapshot } = comparison;
  const toleranceOnly = comparison.plans.every((p) => p.kind === "preference_only");
  const name = (i: number) => (comparison.plans.length > 1 ? `Option ${i + 1}` : "Your change");
  const columns: CompareColumn[] = [
    { key: "keep", title: "Keep current", side: comparison.baseline, showDifferences: false },
    ...comparison.plans.map((plan, i) => ({
      key: plan.result_id,
      title: name(i),
      side: plan.side,
      showDifferences: isComparable(comparison, plan),
    })),
  ];

  return (
    <div className="space-y-5">
      {toleranceOnly ? (
        <ToleranceResult comparison={comparison} />
      ) : (
        <>
          <ul className="text-sm">
            {comparison.plans.map((plan, i) => (
              <li key={plan.result_id}>
                <span className="font-medium">{name(i)}:</span> {describePlan(plan.plan, money.usd)}
              </li>
            ))}
          </ul>
          <CompareTable
            columns={columns}
            shockPct={comparison.shock_pct}
            limitUsd={comparison.loss_limit_usd}
            stacked={stacked}
          />
          <div className="space-y-2">
            {comparison.plans.map((plan, i) => (
              <Summary
                key={plan.result_id}
                comparison={comparison}
                plan={plan}
                option={comparison.plans.length > 1 ? name(i) : undefined}
              />
            ))}
            <p className="text-sm text-muted-foreground">
              Keeping things as they are is a fine answer too. {likeForLike(columns.slice(1))}
            </p>
          </div>
        </>
      )}

      {comparison.plans.map((plan, i) =>
        plan.kind === "same_account" && isComparable(comparison, plan) ? (
          <SavePlan
            key={plan.result_id}
            comparison={comparison}
            plan={plan}
            option={comparison.plans.length > 1 ? name(i) : undefined}
            outdated={outdated}
            onSaved={() => onSaved(plan.result_id)}
          />
        ) : null,
      )}

      <p className="text-sm text-muted-foreground">
        Prices from {day(snapshot.price_as_of)}. Fees and tax are not included.
        {!snapshot.borrowing_rate_known &&
          " Your borrowing rate is unknown, so any difference in loan interest is not shown."}
        {snapshot.observations > 0 && newListings(snapshot)}
      </p>
      <DetailSection title="More numbers and limits">
        <MoreNumbers columns={columns} stacked={stacked} />
        {snapshot.observations > 0 && (
          <p className="text-sm text-muted-foreground">
            Past risk is measured from {day(snapshot.history_start)}, {snapshot.observations} trading days.
          </p>
        )}
        <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
          {comparison.limitations.map((text) => (
            <li key={text}>{money.text(text)}</li>
          ))}
        </ul>
      </DetailSection>
    </div>
  );
}

function likeForLike(changed: CompareColumn[]): string {
  const same = changed.filter((c) => c.showDifferences);
  if (same.length === changed.length) {
    return "Every side uses the same account, the same prices and the same period.";
  }
  return same.length === 0
    ? "Figures are shown side by side only. They are not a like-for-like comparison."
    : `Only ${same.map((c) => c.title).join(" and ")} can be compared with your account like for like.`;
}

function Summary({
  comparison,
  plan,
  option,
}: {
  comparison: AccountComparison;
  plan: PlanResult;
  /** Which of two options this is about. */
  option: string | undefined;
}) {
  const money = useMoney();
  const about = option && <span className="font-medium">{option}: </span>;
  if (!isComparable(comparison, plan)) {
    return (
      <p className="text-sm">
        {about}
        This cannot be compared with your account, so no difference is shown.
        {plan.not_comparable_reason ? ` ${money.text(plan.not_comparable_reason)}` : ""}
      </p>
    );
  }
  const now = comparison.baseline.scenario_pnl_usd;
  const then = plan.side.scenario_pnl_usd;
  const otherWay = plan.side.opposite_pnl_usd - comparison.baseline.opposite_pnl_usd;
  const word = now < 0 || then < 0 ? "loss" : "gain";
  const amount = (v: number) => money.usd(Math.abs(v));
  const left = plan.side.limit_remaining_usd;
  const wasOver = (comparison.baseline.limit_remaining_usd ?? 0) < 0;
  const every = everyHoldingIn(comparison.snapshot.sources, [
    comparison.baseline,
    ...comparison.plans.map((p) => p.side),
  ]);
  const lead = `If ${every} ${moved(comparison.shock_pct)},`;
  return (
    <p className="text-sm leading-relaxed">
      {about}
      {sameAmount(now, then)
        ? `This does not change the result. ${lead} the ${word} is still ${amount(now)}.`
        : word === "loss" && then > now
          ? `${lead} you would lose ${amount(then)} instead of ${amount(now)}.`
          : word === "loss"
            ? `This makes the loss bigger, not smaller. ${lead} you would lose ${amount(then)} instead of ${amount(now)}.`
            : `${lead} you would gain ${amount(then)} instead of ${amount(now)}.`}
      {comparison.loss_limit_usd != null && left != null
        ? sameAmount(left, 0)
          ? ` That is exactly at your ${money.usd(comparison.loss_limit_usd)} limit.`
          : left > 0
            ? ` That is ${money.usd(left)} inside your ${money.usd(comparison.loss_limit_usd)} limit.`
            : ` That is ${wasOver ? "still " : ""}${money.usd(-left)} over your ${money.usd(comparison.loss_limit_usd)} limit.`
        : ""}
      {sameAmount(otherWay, 0)
        ? ""
        : ` If they ${moved(-comparison.shock_pct)} instead, you would be ${amount(otherWay)} ${otherWay < 0 ? "worse" : "better"} off than by keeping it as it is.`}
    </p>
  );
}

function ToleranceResult({ comparison }: { comparison: AccountComparison }) {
  const before = comparison.baseline.historical?.health_score;
  const after = comparison.plans[0].side.historical?.health_score;
  return (
    <div className="space-y-3">
      <p className="text-sm">
        Your holdings, cash, loan and possible losses are the same on both sides. Only the risk level your
        score is measured against changed, so this says nothing about a safer or riskier account.
      </p>
      <dl className="grid grid-cols-2 gap-3">
        {[
          ["Score now", before],
          ["Score at that tolerance", after],
        ].map(([label, value]) => (
          <div key={label}>
            <dt className="text-sm text-muted-foreground">{label}</dt>
            <dd className="text-2xl font-semibold tabular-nums">{value ?? "Not available"}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}
