"use client";

/**
 * Everything behind the headline score, folded away by default so the Overview
 * stays readable for a first-time user.
 */

import { OptionScoreModule } from "@/components/option-score-module";
import { ReasonCodes } from "@/components/score-change-report";
import { ScoreConcentration } from "@/components/score-concentration";
import { ScoreMetricsCard } from "@/components/score-metrics";
import { ScoreMiniScenario } from "@/components/score-mini-scenario";
import type { ScoreResponse } from "@/lib/schemas";

export function ScoreDetails({ score }: { score: ScoreResponse }) {
  return (
    <details className="rounded-2xl border border-border bg-card p-5">
      <summary className="min-h-11 cursor-pointer py-2 text-sm font-medium">
        All score details{" "}
        <span className="ml-2 font-normal text-muted-foreground">
          reasons, concentration, market drop, every figure
        </span>
      </summary>
      <div className="space-y-4 pt-4">
        <ReasonCodes score={score} />
        <OptionScoreModule impact={score.options} />
        <ScoreConcentration concentration={score.concentration} />
        <ScoreMiniScenario metrics={score.metrics} />
        <ScoreMetricsCard result={score} />
      </div>
    </details>
  );
}
