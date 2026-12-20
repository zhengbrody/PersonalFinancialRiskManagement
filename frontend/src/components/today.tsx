"use client";

/**
 * Today, the signed-in home: what the account is worth, one plain price move to
 * check it against, and the next thing to look at.
 *
 * The account value needs only the overview, so it is drawn as soon as that
 * arrives. Everything else (score, alerts, plans, setup) loads and fails on its
 * own, with a retry where it is. A missing answer is never read as "no risk".
 */

import { useEffect, useMemo, useRef } from "react";
import Link from "next/link";
import { AccountHeadline, HeadlineSkeleton } from "@/components/account/account-headline";
import { LoadProblem } from "@/components/account/load-problem";
import { ActionRow, NextStep, type StepStatus } from "@/components/account/next-step";
import { ScenarioCheck, ScenarioSkeleton } from "@/components/account/scenario-check";
import { useResyncOnChange } from "@/components/account/use-resync-on-change";
import { ChartSkeleton, ValueChart } from "@/components/account/value-chart";
import { MarketRegime } from "@/components/market-regime";
import { useAccountOverview, useAccountValueHistory } from "@/lib/account-queries";
import { useAmounts } from "@/lib/account-session";
import { analysisErrorGuidance } from "@/lib/analysis-error-guidance";
import { track } from "@/lib/analytics";
import { usePortfolioContext } from "@/lib/portfolio-context";
import {
  type ScoreChangeReport,
  useActiveScore,
  useCopilotInsights,
  useCopilotPreferences,
  useJourney,
  useRiskPlans,
  useScoreChanges,
} from "@/lib/queries";
import { isRiskFitConfirmed } from "@/lib/risk-fit";
import { scoreChangeInput } from "@/lib/score-change-input";
import {
  computePrimaryAction,
  computeSecondary,
  journeySteps,
  startAction,
  type TodayAction,
  type TodayInputs,
} from "@/lib/today-priority";

const SCORE_DROP_PTS = 25;
const URGENT = new Set(["fix_data", "review_plan", "investigate_insight", "explain_change"]);

function planDue(p: { review_at?: string | null; status: string }): boolean {
  if (!p.review_at || p.status === "resolved" || p.status === "archived") return false;
  const t = new Date(p.review_at).getTime();
  return Number.isFinite(t) && t <= Date.now();
}

/** A loaded answer, or null while it is unknown. */
function answer<T, R>(data: T | undefined, read: (data: T) => R): R | null {
  return data === undefined ? null : read(data);
}

export function Today() {
  const { current, hasPortfolios, activePortfolioId, isLoading, loadFailed, reload } =
    usePortfolioContext();
  const hasHoldings = Object.keys(current?.holdings ?? {}).length > 0;

  return (
    <>
      <h1 className="sr-only">Today</h1>
      {loadFailed ? (
        <LoadProblem text="We could not load your portfolios." onRetry={reload} />
      ) : isLoading ? (
        <CoreSkeleton />
      ) : !hasPortfolios || !hasHoldings || !activePortfolioId ? (
        <EmptyAccount portfolioId={activePortfolioId} />
      ) : (
        // A new book starts from scratch: nothing typed or picked carries over.
        <AccountToday key={activePortfolioId} portfolioId={activePortfolioId} />
      )}
    </>
  );
}

export function CoreSkeleton() {
  return (
    <div className="space-y-4 lg:max-w-[52rem]">
      <HeadlineSkeleton />
      <ChartSkeleton />
      <ScenarioSkeleton />
    </div>
  );
}

function AccountToday({ portfolioId }: { portfolioId: string }) {
  const overview = useAccountOverview(portfolioId);
  const history = useAccountValueHistory(portfolioId);
  const score = useActiveScore();
  const journey = useJourney();
  const plans = useRiskPlans(portfolioId);
  const insights = useCopilotInsights();
  const riskFit = useCopilotPreferences();
  const changeBody = useMemo(
    () => (score.data ? scoreChangeInput(score.data, "previous") : null),
    [score.data],
  );
  const changes = useScoreChanges(changeBody);
  useResyncOnChange(overview.error);

  const valuation = overview.data?.valuation.status;
  const partial = valuation === "partial" || valuation === "unavailable";
  const alerts = insights.data?.portfolio_available ? insights.data.insights : undefined;
  const savedPlans = plans.data?.plans;
  const firstPlan = journey.data?.first_plan_at || savedPlans?.length;
  const inputs: TodayInputs = {
    // Missing prices are already spelled out, with the fix, under the value.
    dataStale: partial
      ? false
      : answer(
          score.data,
          (s) =>
            s.metrics?.confidence === "low" ||
            (s.data_confidence as { stale?: boolean } | undefined)?.stale === true,
        ),
    dueReviewCount: answer(savedPlans, (p) => p.filter(planDue).length),
    highRisk: answer(alerts, (a) => a.find((i) => i.severity === "high")?.what_changed ?? false),
    scoreDropped: answer(
      changes.data,
      (c) =>
        c.available && c.comparable !== false && c.score_delta != null &&
        c.score_delta <= -SCORE_DROP_PTS,
    ),
    hasRiskFit: answer(riskFit.data, isRiskFitConfirmed),
    // Opening Today loads the score but does not count as having looked at it.
    hasScore: answer(journey.data, (j) => Boolean(j.first_score_at)),
    hasDriverView: answer(journey.data, (j) => Boolean(j.first_driver_viewed_at)),
    hasStressTest: answer(journey.data, (j) => Boolean(j.first_stress_test_at)),
    hasPlan: firstPlan ? true : journey.data && savedPlans ? false : null,
  };
  const primary = computePrimaryAction(inputs);
  const secondary = computeSecondary(inputs, primary?.kind ?? null);

  const tracked = useRef<string | null>(null);
  const kind = primary?.kind;
  useEffect(() => {
    if (kind && tracked.current !== kind) {
      tracked.current = kind;
      track("today_primary_action", { kind });
    }
  }, [kind]);

  const needed = [
    { label: "your Health Score", query: score, known: score.data !== undefined },
    { label: "your saved plans", query: plans, known: savedPlans !== undefined, urgent: true },
    { label: "portfolio alerts", query: insights, known: alerts !== undefined, urgent: true },
    { label: "what changed", query: changes, known: changes.data !== undefined || !score.data, urgent: true },
    { label: "your setup", query: journey, known: journey.data !== undefined },
    { label: "Risk Fit", query: riskFit, known: riskFit.data !== undefined },
  ].filter((n) => !n.known);
  const checkAgain = (checks: typeof needed) => ({
    missing: checks.map((n) => n.label),
    retry: () => checks.forEach((n) => void n.query.refetch()),
  });
  // Another urgent item may be hiding behind a check that failed.
  const unchecked = needed.filter((n) => n.urgent && n.query.isError);

  let status: StepStatus;
  if (primary && primary.kind !== "review_changes") {
    status = {
      state: "action",
      action: primary,
      urgent: URGENT.has(primary.kind),
      unchecked: unchecked.length > 0 ? checkAgain(unchecked) : undefined,
    };
  } else if (!primary && needed.some((n) => n.query.isLoading)) {
    status = { state: "checking" };
  } else if (!primary) {
    status = { state: "failed", ...checkAgain(needed) };
  } else if (!overview.data) {
    // Without the account value there is nothing to call unchanged.
    status = overview.isError
      ? { state: "failed", missing: ["your account value"], retry: () => void overview.refetch() }
      : { state: "checking" };
  } else {
    const compared = changes.data?.available && changes.data.comparable !== false;
    status = { state: compared ? "quiet" : "first_record" };
  }
  // With prices missing, only a real problem earns the next line.
  const showStep = !partial || (status.state === "action" && status.urgent);
  const continuePlan = savedPlans?.find(
    (p) => (p.status === "active" || p.status === "draft") && !planDue(p),
  );

  return (
    <div className="grid gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0 space-y-4">
        {overview.data ? (
          <AccountHeadline
            overview={overview.data}
            rechecking={overview.isFetching}
            onRecheck={() => void overview.refetch()}
          />
        ) : overview.isError ? (
          <LoadProblem
            text="We could not load your account value."
            busy={overview.isFetching}
            onRetry={() => void overview.refetch()}
          />
        ) : (
          <HeadlineSkeleton />
        )}

        {showStep && <NextStep status={status} />}

        {history.data ? (
          <ValueChart history={history.data} />
        ) : history.isError ? (
          <LoadProblem
            text="We could not load your account history."
            busy={history.isFetching}
            onRetry={() => void history.refetch()}
          />
        ) : (
          <ChartSkeleton />
        )}

        {!overview.isError &&
          (overview.data ? <ScenarioCheck portfolioId={portfolioId} /> : <ScenarioSkeleton />)}
      </div>

      <aside aria-label="Account details" className="min-w-0 space-y-6">
        <AccountFacts
          overview={overview.data}
          score={score}
          partial={partial}
          changes={primary?.kind === "explain_change" ? undefined : changes.data}
          riskFitSet={inputs.hasRiskFit}
        />
        <AlsoWorthALook actions={secondary} continueTitle={continuePlan?.title} />
        {journey.data && riskFit.data && (
          <SetupSteps
            done={{
              hasPortfolio: true,
              hasRiskFit: inputs.hasRiskFit === true,
              hasScore: inputs.hasScore === true,
              hasDriverView: inputs.hasDriverView === true,
              hasStressTest: inputs.hasStressTest === true,
              hasPlan: inputs.hasPlan === true,
              hasPlanReviewed: Boolean(journey.data.first_plan_reviewed_at),
            }}
          />
        )}
      </aside>

      <details className="border-t border-border lg:col-span-2">
        <summary className="min-h-11 cursor-pointer py-3 text-[0.9375rem] font-medium">
          Market context{" "}
          <span className="font-normal text-muted-foreground">VIX, sentiment and rates</span>
        </summary>
        <div className="pb-2 pt-3">
          <MarketRegime />
        </div>
      </details>
    </div>
  );
}

function AccountFacts({
  overview,
  score,
  partial,
  changes,
  riskFitSet,
}: {
  overview: ReturnType<typeof useAccountOverview>["data"];
  score: ReturnType<typeof useActiveScore>;
  partial: boolean;
  changes: ScoreChangeReport | undefined;
  riskFitSet: boolean | null;
}) {
  const { usd } = useAmounts();
  const weak =
    score.data?.metrics?.confidence === "low" ||
    (score.data?.data_confidence as { stale?: boolean } | undefined)?.stale === true;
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
                    {partial && (
                      <span className="block text-[0.8125rem] font-normal text-muted-foreground">
                        known part only
                      </span>
                    )}
                  </>
                )
              }
            />
            {!weak && !partial && <ScoreMove report={changes} />}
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
      {points > 0 ? "Up" : "Down"} {Math.abs(points)} points since your last visit
      {cause ? `, most from ${cause.label}` : ""}.{" "}
      <Link href="/analyze?view=history" className="font-medium text-primary hover:underline">
        See what changed
      </Link>
    </p>
  );
}

function AlsoWorthALook({
  actions,
  continueTitle,
}: {
  actions: TodayAction[];
  continueTitle: string | undefined;
}) {
  const amounts = useAmounts();
  if (actions.length === 0 && !continueTitle) return null;
  return (
    <section aria-labelledby="also-look">
      <h2 id="also-look" className="text-[0.9375rem] font-medium">
        Also worth a look
      </h2>
      <div className="mt-1 divide-y divide-border">
        {actions.map((a) => (
          <ActionRow key={a.kind} action={a} />
        ))}
        {continueTitle && (
          <ActionRow
            action={{
              kind: "review_plan",
              title: amounts.text(continueTitle),
              description: "Continue this saved plan.",
              href: "/analyze?view=plan",
            }}
          />
        )}
      </div>
    </section>
  );
}

function SetupSteps({ done }: { done: Parameters<typeof journeySteps>[0] }) {
  const { steps, nextIndex, allDone } = journeySteps(done);
  if (allDone) return null;
  return (
    <details className="border-t border-border">
      <summary className="min-h-11 cursor-pointer py-3 text-[0.9375rem] font-medium">
        Getting started{" "}
        <span className="font-normal text-muted-foreground">
          {steps.filter((s) => s.done).length} of {steps.length} done
        </span>
      </summary>
      <ol aria-label="Getting started progress" className="divide-y divide-border text-sm">
        {steps.map((s, i) => (
          <li key={s.key} className="flex min-h-11 items-center justify-between gap-3">
            {i === nextIndex ? (
              <Link
                href={s.href}
                className="flex min-h-11 items-center font-medium text-primary hover:underline"
              >
                {s.label}
              </Link>
            ) : (
              <span className="text-muted-foreground">{s.label}</span>
            )}
            <span className="shrink-0 text-muted-foreground">
              {s.done ? "Done" : i === nextIndex ? "Next" : "To do"}
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}

function EmptyAccount({ portfolioId }: { portfolioId: string | null }) {
  const action = startAction(portfolioId);
  const { kind } = action;
  useEffect(() => track("today_primary_action", { kind }), [kind]);
  return (
    <section aria-labelledby="empty-title" className="max-w-xl py-4 sm:py-10">
      <h2 id="empty-title" className="text-2xl font-semibold tracking-tight sm:text-3xl">
        {action.title}
      </h2>
      <p className="mt-3 text-base text-muted-foreground">{action.description}</p>
      <Link href={action.href} className="workspace-primary mt-6 w-full sm:w-auto">
        {kind === "create_portfolio" ? "Create a portfolio" : "Add holdings"}
      </Link>
      <p className="mt-4 text-sm text-muted-foreground">
        Just looking?{" "}
        <Link
          href="/demo-risk-check"
          className="inline-flex min-h-11 items-center font-medium text-primary hover:underline"
        >
          Open an example with made-up holdings
        </Link>
      </p>
    </section>
  );
}
