"use client";

/** What a run found: plain sentences first, then the same table every time. */

import { day } from "@/lib/account-format";
import type { AccountComparison, PlanResult } from "@/lib/account-schemas";
import { type CompareColumn, CompareTable, MoreNumbers } from "@/components/simulate/compare-table";
import { moved, sameAmount, useMoney } from "@/components/simulate/parts";
import { SavePlan } from "@/components/simulate/save-plan";
import { describePlan, isComparable, isExampleData } from "@/lib/whatif";

const BASIS: Record<AccountComparison["snapshot"]["price_basis"], string> = {
  split_adjusted_price: "Price moves only, without dividends.",
  adjusted_close: "Dividends are counted in the price history.",
  mixed: "Some price histories count dividends and some do not.",
};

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
  const name = (i: number) => (comparison.plans.length > 1 ? `Option ${i + 1}` : "With the change");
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
          <ul className="space-y-4">
            {comparison.plans.map((plan, i) => (
              <li key={plan.result_id} className="space-y-1">
                <p className="text-sm font-medium">
                  {name(i)}: <span className="font-normal">{describePlan(plan.plan, money.usd)}</span>
                </p>
                <Summary comparison={comparison} plan={plan} />
              </li>
            ))}
          </ul>
          <CompareTable
            columns={columns}
            shockPct={comparison.shock_pct}
            limitUsd={comparison.loss_limit_usd}
            stacked={stacked}
          />
        </>
      )}

      <div className="space-y-1 text-sm text-muted-foreground">
        <p>Fees and tax are not included.</p>
        {!snapshot.borrowing_rate_known && (
          <p>Your borrowing rate is unknown, so any difference in loan interest is not shown.</p>
        )}
        <p>{likeForLike(columns.slice(1))}</p>
        <p>
          Prices from {day(snapshot.price_as_of)}.
          {snapshot.observations > 0 &&
            ` Past risk is measured from ${day(snapshot.history_start)}, ${snapshot.observations} trading days.`}
          {snapshot.window_limited_by.length > 0 &&
            ` ${snapshot.window_limited_by.join(", ")} has a shorter history, so every side uses the shorter period. These figures can differ from Today.`}
        </p>
      </div>

      <details className="rounded-xl border border-border px-4">
        <summary className="min-h-11 cursor-pointer py-3 text-sm font-medium">More numbers and limits</summary>
        <div className="space-y-4 pb-4">
          <MoreNumbers columns={columns} stacked={stacked} />
          <ul className="list-disc space-y-1 pl-5 text-xs text-muted-foreground">
            <li>{BASIS[snapshot.price_basis]}</li>
            {comparison.limitations.map((text) => (
              <li key={text}>{text}</li>
            ))}
          </ul>
        </div>
      </details>

      {comparison.plans.map((plan, i) =>
        plan.kind === "same_account" && isComparable(comparison, plan) ? (
          <section key={plan.result_id} aria-label={`Save ${name(i)}`} className="space-y-2">
            {comparison.plans.length > 1 && <h4 className="text-sm font-medium">{name(i)}</h4>}
            <SavePlan
              comparison={comparison}
              plan={plan}
              outdated={outdated}
              onSaved={() => onSaved(plan.result_id)}
            />
          </section>
        ) : null,
      )}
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

function Summary({ comparison, plan }: { comparison: AccountComparison; plan: PlanResult }) {
  const money = useMoney();
  if (!isComparable(comparison, plan)) {
    return (
      <p className="text-sm">
        This cannot be compared with your account, so no difference is shown.
        {plan.not_comparable_reason ? ` ${plan.not_comparable_reason}` : ""}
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
  const lead = `If every stock and fund ${moved(comparison.shock_pct)},`;
  return (
    <p className="text-sm leading-relaxed">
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
