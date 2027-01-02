"use client";

import { useEffect, useRef, useState } from "react";
import { type CompareInput, useAccountCompare } from "@/lib/account-queries";
import type { AccountComparison } from "@/lib/account-schemas";
import { track } from "@/lib/analytics";
import { ApiError } from "@/lib/api";
import { useRecordMilestone } from "@/lib/queries";
import { isComparable } from "@/lib/whatif";

/** The server saves a result for this long after it was worked out. */
const RESULT_LASTS_MS = 15 * 60 * 1000;

/**
 * One result at a time, tied to the exact inputs it was run for. `inputKey` is
 * everything on screen that the result depends on; null means the form is not
 * ready. An answer for inputs that have since changed is dropped.
 */
export function useSimulation(inputKey: string | null) {
  const compare = useAccountCompare();
  const milestone = useRecordMilestone();
  const [result, setResult] = useState<{ key: string; data: AccountComparison } | null>(null);
  const [error, setError] = useState<{ key: string; failure: Error } | null>(null);
  const [runningKey, setRunningKey] = useState<string | null>(null);
  const latestKey = useRef(inputKey);
  latestKey.current = inputKey;
  const counted = useRef(false);
  const [expired, setExpired] = useState(false);
  useEffect(() => {
    if (!result) return;
    setExpired(false);
    const timer = setTimeout(() => setExpired(true), RESULT_LASTS_MS);
    return () => clearTimeout(timer);
  }, [result]);

  function run(input: CompareInput, key: string) {
    setError(null);
    setRunningKey(key);
    compare.mutate(input, {
      onSuccess: (data) => {
        setRunningKey(null);
        if (latestKey.current !== key) return;
        setResult({ key, data });
        const real = data.plans.some((p) => p.kind === "same_account" && isComparable(data, p));
        track("stress_test_completed", { outcome: real ? "comparable" : "not_comparable" });
        if (real && !counted.current) {
          counted.current = true;
          milestone.mutate("first_stress_test_at");
          track("journey_step_completed", { step: "stress" });
        }
      },
      onError: (failure) => {
        setRunningKey(null);
        track("stress_test_completed", { outcome: isIncomplete(failure) ? "incomplete" : "failed" });
        if (latestKey.current !== key) return;
        setResult(null);
        setError({ key, failure });
      },
    });
  }

  return {
    run,
    /** About these inputs only: it goes away once the user changes something. */
    error: error?.key === inputKey ? error.failure : null,
    result: result?.data ?? null,
    changed: result != null && result.key !== inputKey,
    expired,
    running: runningKey != null && runningKey === inputKey,
  };
}

export function isIncomplete(error: unknown): error is ApiError {
  return error instanceof ApiError && error.code === "account_incomplete";
}

/** For these the server's own sentence names what to fix, such as selling more than is held. */
const EXPLAINED = new Set([
  "invalid_amount",
  "ticker_not_held",
  "ticker_not_priced",
  "unsupported_ticker",
  "sell_exceeds_holding",
  "not_enough_cash",
  "repayment_exceeds_loan",
  "unsupported_leverage",
  "invalid_account",
]);

export function runErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return "Too many checks at once. Wait a few seconds, then try again.";
    if (error.code === "portfolio_changed") {
      return "Your portfolio changed while this was running. Check it, then run this again.";
    }
    if (error.code === "no_active_portfolio") {
      return "This portfolio has no holdings yet. Add them first, then test a change.";
    }
    if (error.code === "risk_preference_unavailable") {
      return "We could not read your risk tolerance just now. Nothing was changed. Try again.";
    }
    if (error.code === "prices_unavailable") {
      return "Prices are not available right now. Nothing was changed. Try again in a moment.";
    }
    if (EXPLAINED.has(error.code)) return error.message;
  }
  return "We could not run this just now. Nothing was saved or changed. Try again.";
}
