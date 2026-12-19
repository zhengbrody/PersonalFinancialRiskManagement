import { useMemo } from "react";
import { useLastSnapshot, useRiskExplain } from "@/lib/queries";
import { explainInputFromScore } from "@/lib/risk-explain-input";
import type { ScoreResponse } from "@/lib/schemas";

/** The plain-English diagnosis of a score the page already holds. It does not
 * wait for the previous snapshot: that only adds one line, and
 * `useRiskExplain` keeps the text on screen while the line is added. */
export function useScoreExplain(score: ScoreResponse | undefined) {
  const snapshot = useLastSnapshot().data?.snapshot;
  const input = useMemo(
    () => (score ? explainInputFromScore(score, snapshot) : null),
    [score, snapshot],
  );
  const explain = useRiskExplain(input);
  return { data: explain.data, isLoading: explain.isLoading };
}
