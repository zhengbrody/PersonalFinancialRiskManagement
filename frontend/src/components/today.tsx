"use client";

/**
 * Today, the signed-in home: what the account is worth, one plain price move to
 * check it against, and the next thing to look at.
 *
 * The account value needs only the overview, so it is drawn as soon as that
 * arrives. Everything else (score, alerts, plans, setup) loads and fails on its
 * own, with a retry where it is. A missing answer is never read as "no risk".
 */

import { useEffect, useMemo, useRef, useState } from "react";
import { AccountFacts } from "@/components/account/account-facts";
import { AccountHeadline, HeadlineSkeleton } from "@/components/account/account-headline";
import { LoadProblem } from "@/components/account/load-problem";
import { AlsoWorthALook, NextStep, type StepStatus } from "@/components/account/next-step";
import { MonitorLimit } from "@/components/account/monitor-limit";
import { PriceChoice, priceProblem } from "@/components/account/price-days";
import { ScenarioCheck, ScenarioSkeleton } from "@/components/account/scenario-check";
import { EmptyAccount, SetupSteps } from "@/components/account/setup-steps";
import { useResyncOnChange } from "@/components/account/use-resync-on-change";
import { ChartSkeleton, ValueChart } from "@/components/account/value-chart";
import { MarketRegime } from "@/components/market-regime";
import { useAccountOverview, useAccountValueHistory } from "@/lib/account-queries";
import { useScenario } from "@/lib/account-session";
import { track } from "@/lib/analytics";
import { usePortfolioContext } from "@/lib/portfolio-context";
import {
  useActiveScore,
  useCopilotInsights,
  useCopilotPreferences,
  useJourney,
  useRiskPlans,
  useScoreChanges,
} from "@/lib/queries";
import { isRiskFitConfirmed } from "@/lib/risk-fit";
import { riskMonitorEnabled, useRiskLimit } from "@/lib/risk-limit-queries";
import { scoreChangeInput } from "@/lib/score-change-input";
import { computePrimaryAction, computeSecondary, type TodayInputs } from "@/lib/today-priority";

const SCORE_DROP_PTS = 25;
const URGENT = new Set(["fix_data", "limit_notice", "review_plan", "investigate_insight", "explain_change"]);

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
        <AccountToday
          key={activePortfolioId}
          portfolioId={activePortfolioId}
          portfolioName={current?.name ?? ""}
        />
      )}
    </>
  );
}

export function CoreSkeleton() {
  return (
    <div className="space-y-4 lg:max-w-[52rem]">
      <HeadlineSkeleton />
      <ScenarioSkeleton whole />
      <ChartSkeleton />
    </div>
  );
}

function AccountToday({ portfolioId, portfolioName }: { portfolioId: string; portfolioName: string }) {
  const { shockPct, limitUsd } = useScenario(portfolioId);
  const [wantsClose, setWantsClose] = useState(false);
  const latest = useAccountOverview(portfolioId, shockPct);
  const atClose = useAccountOverview(wantsClose ? portfolioId : null, shockPct, "close");
  // Everything on the page is from one of the two, never from both.
  const overview = wantsClose && atClose.data ? atClose : latest;
  const history = useAccountValueHistory(portfolioId);
  const score = useActiveScore();
  const journey = useJourney();
  const plans = useRiskPlans(portfolioId);
  const insights = useCopilotInsights();
  const riskFit = useCopilotPreferences();
  const watched = useRiskLimit(portfolioId);
  const changeBody = useMemo(
    () => (score.data ? scoreChangeInput(score.data, "previous") : null),
    [score.data],
  );
  const changes = useScoreChanges(changeBody);
  useResyncOnChange(overview.error);

  const valuation = overview.data?.valuation.status;
  const partial = valuation === "partial" || valuation === "unavailable";
  const problem = partial || (overview.data ? priceProblem(overview.data.valuation) !== null : false);
  const alerts = insights.data?.portfolio_available ? insights.data.insights : undefined;
  const savedPlans = plans.data?.plans;
  const firstPlan = journey.data?.first_plan_at || savedPlans?.length;
  const inputs: TodayInputs = {
    // Missing, old and mixed prices are already spelled out under the value.
    dataStale: problem
      ? false
      : answer(
          score.data,
          (s) =>
            s.metrics?.confidence === "low" ||
            (s.data_confidence as { stale?: boolean } | undefined)?.stale === true,
        ),
    limitNotice: riskMonitorEnabled()
      ? answer(watched.data, (w) => w?.unread[0]?.state ?? false)
      : false,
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
    { label: "your watched limit", query: watched, known: inputs.limitNotice !== null, urgent: true },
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
      ? { state: "failed", missing: ["your account value"], retry: overview.refetch }
      : { state: "checking" };
  } else {
    const compared = changes.data?.available && changes.data.comparable !== false;
    status = { state: compared ? "quiet" : "first_record" };
  }
  // While the prices are in doubt, only a real problem earns the next line.
  const showStep = !problem || (status.state === "action" && status.urgent);
  const continuePlan = savedPlans?.find(
    (p) => (p.status === "active" || p.status === "draft") && !planDue(p),
  );

  return (
    <div className="grid gap-x-16 gap-y-8 lg:grid-cols-[minmax(0,1fr)_20rem]">
      <div className="min-w-0 space-y-2 sm:space-y-4">
        {overview.data && (
          <AccountHeadline
            overview={overview.data}
            rechecking={overview.isFetching}
            onRecheck={overview.refetch}
          >
            <PriceChoice
              valuation={overview.data.valuation}
              loading={wantsClose && atClose.isLoading}
              failed={wantsClose && !atClose.data && atClose.isError}
              onChoose={(prices) => {
                if (wantsClose && prices === "close" && atClose.isError) atClose.refetch();
                setWantsClose(prices === "close");
              }}
            />
          </AccountHeadline>
        )}
        {overview.isError && (
          <LoadProblem
            text={
              overview.data
                ? "We could not check the prices again. These figures are from your last check."
                : "We could not load your account value."
            }
            busy={overview.isFetching}
            onRetry={overview.refetch}
          />
        )}
        {!overview.data && !overview.isError && (
          <>
            <HeadlineSkeleton />
            <ScenarioSkeleton whole />
          </>
        )}
        {overview.data && (
          <ScenarioCheck
            portfolioId={portfolioId}
            overview={overview.data}
            failed={overview.scenarioFailed}
            busy={overview.isFetching}
            onRetry={overview.refetch}
            watched={watched.data}
          />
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
        <MonitorLimit
          portfolioId={portfolioId}
          portfolioName={portfolioName}
          shockPct={shockPct}
          limitUsd={limitUsd}
        />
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
