"use client";

/**
 * /scenarios — the "what could go wrong / am I paid for my risk?" view
 * (Phase-14 port of legacy 4_Portfolio). Two reads, both deterministic
 * (no LLM, no quota):
 *   1. Efficient frontier: your portfolio plotted against the best
 *      risk/return trade-offs — are you being paid for the risk you take?
 *   2. Scenario sweep: projected portfolio P&L across a −30%…+30% market
 *      move, with the defensive "in a crash you'd be here" callout.
 */

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { isNoPortfolioError } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { authHref } from "@/lib/auth-redirect";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { runKeyForActivePortfolio, useRunOncePerUser } from "@/lib/use-run-once-per-user";
import {
  useEfficientFrontier,
  useHistoricalScenarios,
  useScenarios,
} from "@/lib/queries";
import { HistoricalScenarios } from "@/components/historical-scenarios";
import {
  EfficientFrontierChart,
  MarketMoveSweep,
} from "@/components/scenario-charts";

export default function ScenariosPage() {
  const router = useRouter();
  const { user, loading: authLoading, configured } = useAuth();
  const frontier = useEfficientFrontier();
  const scenarios = useScenarios();
  const historical = useHistoricalScenarios();

  useEffect(() => {
    if (!configured) return;
    if (!authLoading && !user) {
      router.replace(authHref("/login", "/scenarios"));
    }
  }, [user, authLoading, configured, router]);

  // Run once per (user + ACTIVE portfolio) so a switch recomputes for the new
  // book; reset() first so the prior book's sweeps don't linger (no stale flash).
  const { activePortfolioId } = usePortfolioContext();
  useRunOncePerUser(runKeyForActivePortfolio(user?.id, activePortfolioId), () => {
    frontier.reset();
    scenarios.reset();
    historical.reset();
    frontier.mutate();
    scenarios.mutate();
    historical.mutate();
  });

  if (!configured || authLoading || !user) return <PageSkeleton />;

  return (
    <div className="space-y-6">
      <header className="space-y-1">
        <h1 className="text-3xl font-semibold tracking-tight">Scenarios</h1>
        <a href="/analyze?view=stress" className="text-xs font-medium text-primary hover:underline">
          Open in the Analyze workspace →
        </a>
        <p className="text-sm text-muted-foreground">
          Stress-test your portfolio before the market does. All free, no AI
          credits used.
        </p>
      </header>

      <SweepCard
        title="If the market moves…"
        description="Projected portfolio P&L across a −30% to +30% market move (uses each holding's market beta)."
        state={scenarios}
      >
        {(data) => <MarketMoveSweep data={data} />}
      </SweepCard>
      <SweepCard
        title="Are you paid for your risk?"
        description="Your portfolio (◆) vs the efficient frontier — the best return available at each level of risk. Closer to the curve = better compensated."
        state={frontier}
      >
        {(data) => <EfficientFrontierChart data={data} />}
      </SweepCard>

      <HistoricalScenarios
        data={historical.data}
        loading={historical.isPending || historical.isIdle}
      />
    </div>
  );
}

/**
 * One card wrapping the idle/loading → error → data state machine shared by
 * both scenario reads. The `children` render-prop receives the resolved data.
 */
function SweepCard<T>({
  title,
  description,
  state,
  children,
}: {
  title: string;
  description: string;
  state: {
    isIdle: boolean;
    isPending: boolean;
    isError: boolean;
    error: unknown;
    data: T | undefined;
  };
  children: (data: T) => React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        {(state.isIdle || state.isPending) && <Skeleton className="h-64 w-full" />}
        {state.isError && <Notice error={state.error as Error} />}
        {state.data && !state.isPending && children(state.data)}
      </CardContent>
    </Card>
  );
}

// ── shared ──────────────────────────────────────────────────────────

function Notice({ error }: { error: Error }) {
  const noPortfolio = isNoPortfolioError(error);
  return (
    <div className="py-4 text-sm text-muted-foreground">
      {noPortfolio ? (
        <>
          No active portfolio yet.{" "}
          <Link href="/portfolios/new" className="text-primary hover:underline">
            Create one
          </Link>{" "}
          to run scenarios.
        </>
      ) : (
        "Couldn't run this right now — try again in a moment."
      )}
    </div>
  );
}

function PageSkeleton() {
  return (
    <div className="space-y-6">
      <Skeleton className="h-8 w-48" />
      <Skeleton className="h-72 w-full" />
      <Skeleton className="h-72 w-full" />
    </div>
  );
}
