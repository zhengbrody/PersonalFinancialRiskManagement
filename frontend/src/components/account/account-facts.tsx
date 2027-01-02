"use client";

/** Cash, loan and the account's own scores, next to its value. */

import Link from "next/link";
import { analysisErrorGuidance } from "@/lib/analysis-error-guidance";
import type { AccountOverview } from "@/lib/account-schemas";
import { useAmounts } from "@/lib/account-session";
import type { ScoreChangeReport, useActiveScore } from "@/lib/queries";
import { LoadProblem } from "./load-problem";

export function AccountFacts({
  overview,
  score,
  partial,
  changes,
  riskFitSet,
}: {
  overview: AccountOverview | undefined;
  score: ReturnType<typeof useActiveScore>;
  partial: boolean;
  changes: ScoreChangeReport | undefined;
  riskFitSet: boolean | null;
}) {
  const { usd } = useAmounts();
  const weak = score.data?.metrics?.confidence === "low";
  const old = (score.data?.data_confidence as { stale?: boolean } | undefined)?.stale === true;
  const note = partial ? "known part only" : old ? "uses an old price" : null;
  return (
    <section aria-labelledby="account-facts">
      <h2 id="account-facts" className="text-[0.9375rem] font-medium">
        Your account
      </h2>
      <div className="mt-1 divide-y divide-border text-[0.9375rem]">
        {overview && (
          <>
            <Fact label="Cash" value={usd(overview.valuation.cash)} />
            <Fact label="Loan" value={usd(overview.valuation.margin_loan)} />
          </>
        )}
        {score.isError ? (
          <LoadProblem
            text={`Health Score: ${analysisErrorGuidance(score.error).headline}.`}
            busy={score.isFetching}
            onRetry={() => void score.refetch()}
          />
        ) : (
          <div>
            <Fact
              label="Health Score"
              href="/analyze?view=overview"
              value={
                !score.data ? (
                  "Loading…"
                ) : weak ? (
                  "Not enough data"
                ) : (
                  <>
                    <span data-testid="dashboard-active-score">
                      {Math.round(score.data.overall_score)}
                    </span>
                    <span className="text-muted-foreground"> of 1,000</span>
                    {note && (
                      <span className="block text-[0.8125rem] font-normal text-muted-foreground">
                        {note}
                      </span>
                    )}
                  </>
                )
              }
            />
            {!weak && !note && <ScoreMove report={changes} />}
          </div>
        )}
        <Fact
          label="Risk Fit"
          href="/analyze?view=overview#risk-fit"
          value={riskFitSet === null ? "Open" : riskFitSet ? "Set" : "Not set yet"}
        />
      </div>
    </section>
  );
}

function Fact({ label, value, href }: { label: string; value: React.ReactNode; href?: string }) {
  const row = (
    <>
      <span className="text-muted-foreground">{label}</span>
      <span className="text-right font-medium">{value}</span>
    </>
  );
  const layout = "flex min-h-11 items-center justify-between gap-4";
  return href ? (
    <Link href={href} className={`${layout} hover:underline`}>
      {row}
    </Link>
  ) : (
    <div className={layout}>{row}</div>
  );
}

/** The score's own move, in points. Not a return and not a price change. */
function ScoreMove({ report }: { report: ScoreChangeReport | undefined }) {
  if (!report?.available || report.comparable === false || report.score_delta == null) return null;
  const points = Math.round(report.score_delta);
  if (points === 0) return null;
  const cause = points > 0 ? report.top_positive_contributor : report.top_negative_contributor;
  return (
    <p className="pb-3 text-[0.8125rem] text-muted-foreground">
      {points > 0 ? "Up" : "Down"} {Math.abs(points)} {Math.abs(points) === 1 ? "point" : "points"} since your last visit
      {cause ? `, most from ${cause.label}` : ""}.{" "}
      <Link href="/analyze?view=history" className="font-medium text-primary hover:underline">
        See what changed
      </Link>
    </p>
  );
}
