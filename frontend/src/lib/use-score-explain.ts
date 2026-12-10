import { useMemo } from "react";
import { useLastSnapshot, useRiskExplain } from "@/lib/queries";
import { explainInputFromScore } from "@/lib/risk-explain-input";
import type { ScoreResponse } from "@/lib/schemas";

/** The plain-English diagnosis of a score the page already holds. Waits for the
 * previous snapshot so the diagnosis is requested once, with the comparison. */
export function useScoreExplain(score: ScoreResponse | undefined) {
  const last = useLastSnapshot();
  const snapshot = last.data?.snapshot;
  const input = useMemo(
    () => (score && !last.isLoading ? explainInputFromScore(score, snapshot) : null),
    [score, last.isLoading, snapshot],
  );
  const explain = useRiskExplain(input);
  return {
    data: explain.data,
    isLoading: explain.isLoading || (Boolean(score) && last.isLoading),
  };
}
