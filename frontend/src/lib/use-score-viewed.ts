import { useEffect, useRef } from "react";
import { track } from "@/lib/analytics";
import type { ScoreResponse } from "@/lib/schemas";

const FIRST_SCORE_KEY = "mm_first_score";

/** Funnel events for a score the user can actually see. Shared by Today and
 * the Analyze Overview, because a first-time user sees their score in Analyze
 * before they ever open Today. */
export function useScoreViewed(score: ScoreResponse | undefined): void {
  const tracked = useRef<number | null>(null);
  useEffect(() => {
    if (!score || tracked.current === score.overall_score) return;
    tracked.current = score.overall_score;
    track("score_viewed", { overall_score: Math.round(score.overall_score) });
    try {
      if (!window.localStorage.getItem(FIRST_SCORE_KEY)) {
        window.localStorage.setItem(FIRST_SCORE_KEY, "1");
        track("first_score_completed");
      }
    } catch {
      /* storage unavailable */
    }
  }, [score]);
}
