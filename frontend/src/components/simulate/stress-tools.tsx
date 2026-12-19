"use client";

/** The heavier stress tools. Nothing runs until the user opens one, and an
 *  opened tool stays mounted so going back to it does not compute again. */

import { useState } from "react";
import dynamic from "next/dynamic";
import { RiskErrorPanel } from "@/components/risk-report";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { track } from "@/lib/analytics";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { useEfficientFrontier, useHistoricalScenarios, useScenarios } from "@/lib/queries";
import { useRunOncePerUser } from "@/lib/use-run-once-per-user";

const loading = () => <Skeleton className="h-64 w-full" />;
const FactorStressLab = dynamic(() => import("@/components/factor-stress-lab").then((m) => m.FactorStressLab), { loading });
const CrisisReplayPanel = dynamic(() => import("@/components/crisis-replay").then((m) => m.CrisisReplayPanel), { loading });
const StressValidationPanel = dynamic(() => import("@/components/stress-validation").then((m) => m.StressValidationPanel), { loading });
const HistoricalScenarios = dynamic(() => import("@/components/historical-scenarios").then((m) => m.HistoricalScenarios), { loading });
const MarketMoveSweep = dynamic(() => import("@/components/scenario-charts").then((m) => m.MarketMoveSweep), { loading });
const EfficientFrontierChart = dynamic(() => import("@/components/scenario-charts").then((m) => m.EfficientFrontierChart), { loading });

const STRESS_TOOLS = [
  {
    value: "sweep",
    label: "If the market index moves",
    hint: "From −30% to +30%, using how each holding has followed the market. Not the same as every holding moving together.",
    Panel: SweepPanel,
  },
  {
    value: "history",
    label: "Past crises on your holdings",
    hint: "What today's holdings did in earlier market falls.",
    Panel: HistoryPanel,
  },
  {
    value: "factors",
    label: "Factor stress lab",
    hint: "Shock seven market factors, or write your own scenario.",
    Panel: FactorStressLab,
  },
  {
    value: "replay",
    label: "Crisis replay by holding",
    hint: "Each holding's path through past crises, and where its data came from.",
    Panel: CrisisReplayPanel,
  },
  {
    value: "frontier",
    label: "Your mix and the efficient frontier",
    hint: "Your stocks and funds against the best past return at each level of risk.",
    Panel: FrontierPanel,
  },
  {
    value: "accuracy",
    label: "How accurate the stress model has been",
    hint: "Past stress estimates checked against what actually happened.",
    Panel: StressValidationPanel,
  },
] as const;
type StressTool = (typeof STRESS_TOOLS)[number]["value"];

export function StressTools() {
  const { activePortfolioId } = usePortfolioContext();
  // Opened tools belong to the book they were opened for. Deriving this at
  // render time (rather than clearing it in an effect) means that after a
  // portfolio switch no tool is ever mounted for the new book until the user
  // picks one: no background recompute, and no custom scenario or holding
  // filter typed for one book carried into another.
  const [picked, setPicked] = useState<{
    book: string | null;
    tool: StressTool | null;
    opened: Set<StressTool>;
  }>(() => ({ book: activePortfolioId, tool: null, opened: new Set() }));
  const current =
    picked.book === activePortfolioId
      ? picked
      : { book: activePortfolioId, tool: null, opened: new Set<StressTool>() };
  const { tool, opened } = current;
  function choose(next: StressTool) {
    if (next === tool) return;
    setPicked({
      book: activePortfolioId,
      tool: next,
      opened: opened.has(next) ? opened : new Set(opened).add(next),
    });
    track("analyze_stress_tool_opened", { tool: next });
  }
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Deeper stress tools</CardTitle>
        <CardDescription>For a closer look. Each runs only when you open it.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-2 sm:grid-cols-2 lg:grid-cols-3" role="group" aria-label="Stress tools">
          {STRESS_TOOLS.map((t) => (
            <button
              key={t.value}
              type="button"
              aria-pressed={tool === t.value}
              onClick={() => choose(t.value)}
              className={`min-h-11 rounded-xl border px-3 py-2 text-left text-sm transition-colors ${
                tool === t.value ? "border-primary bg-primary/5" : "border-border hover:bg-muted"
              }`}
            >
              <span className="block font-medium text-foreground">{t.label}</span>
              <span className="block text-xs text-muted-foreground">{t.hint}</span>
            </button>
          ))}
        </div>
        {STRESS_TOOLS.filter((t) => opened.has(t.value)).map(({ value, Panel }) => (
          <div key={`${activePortfolioId}:${value}`} hidden={tool !== value}>
            <Panel />
          </div>
        ))}
      </CardContent>
    </Card>
  );
}

type Read<T> = {
  data: T | undefined;
  isError: boolean;
  error: Error | null;
  reset: () => void;
  mutate: () => void;
};

/** Runs once when the tool is opened; a failure can be tried again. */
function OnOpen<T>({ read, children }: { read: Read<T>; children: (data: T) => React.ReactNode }) {
  useRunOncePerUser("opened", () => read.mutate());
  if (read.isError) {
    return (
      <div className="space-y-3">
        <RiskErrorPanel error={read.error as Error} />
        <Button
          type="button"
          variant="outline"
          className="h-11"
          onClick={() => {
            read.reset();
            read.mutate();
          }}
        >
          Try again
        </Button>
      </div>
    );
  }
  return read.data ? <>{children(read.data)}</> : <Skeleton className="h-64 w-full" />;
}

function SweepPanel() {
  const read = useScenarios();
  return <OnOpen read={{ ...read, mutate: () => read.mutate() }}>{(data) => <MarketMoveSweep data={data} />}</OnOpen>;
}

function HistoryPanel() {
  const read = useHistoricalScenarios();
  return (
    <OnOpen read={{ ...read, mutate: () => read.mutate(undefined) }}>
      {(data) =>
        data.scenarios.length > 0 ? (
          <HistoricalScenarios data={data} loading={false} />
        ) : (
          <p className="text-sm text-muted-foreground">
            There is not enough price history for these holdings to replay a past crisis.
          </p>
        )
      }
    </OnOpen>
  );
}

function FrontierPanel() {
  const read = useEfficientFrontier();
  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">
        Your current stock and fund mix (◆) against the best historical return these holdings offered at each
        level of risk. Cash and the loan are left out, so the point is not your account&apos;s performance.
      </p>
      <OnOpen read={{ ...read, mutate: () => read.mutate() }}>{(data) => <EfficientFrontierChart data={data} />}</OnOpen>
    </div>
  );
}
