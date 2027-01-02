/**
 * Hooks for the account overview, the same-capture comparison and its saved
 * plans. Every request names the portfolio it is for and every response is
 * checked against it, so a late answer for another book is an error, never
 * numbers on screen.
 */

import { useMemo } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "@/lib/api";
import {
  type AccountComparison,
  type AccountOverview,
  type AccountPlanReview,
  type AccountValueHistory,
  type SavedAccountPlan,
  type UserPlan,
  accountComparisonSchema,
  accountOverviewSchema,
  accountPlanReviewSchema,
  accountValueHistorySchema,
  savedAccountPlanSchema,
} from "@/lib/account-schemas";
import { useAuth } from "@/lib/auth-context";

/** The plain move Today shows before the user picks their own. */
export const DEFAULT_SHOCK = -0.1;

export function forBook<T extends { portfolio_id: string }>(data: T, portfolioId: string): T {
  if (data.portfolio_id !== portfolioId) {
    throw new ApiError(
      409,
      "portfolio_changed",
      "This answer was for another portfolio. Reload to see the current one.",
    );
  }
  return data;
}

// Keys start with "risk" so a portfolio switch resets them with the rest
// (PORTFOLIO_SCOPED_RESET_KEYS); the id keeps two books from sharing an entry.
function useOverviewAt(
  portfolioId: string | null,
  shockPct: number,
  prices: "latest" | "close",
  wanted = true,
) {
  const { accessToken, user } = useAuth();
  return useQuery<AccountOverview>({
    queryKey: ["risk", "account_overview", user?.id ?? null, portfolioId, shockPct, prices],
    enabled: Boolean(accessToken && portfolioId && wanted),
    queryFn: async ({ signal }) =>
      forBook(
        await apiFetch<AccountOverview>(
          `/api/v1/account/overview?expected_portfolio_id=${portfolioId}&shock_pct=${shockPct}&prices=${prices}`,
          { authToken: accessToken!, schema: accountOverviewSchema, signal },
        ),
        portfolioId!,
      ),
    staleTime: 5 * 60 * 1000,
    // Coming back to the tab checks the prices again once they are old. This is
    // the only request that does.
    refetchOnWindowFocus: true,
    retry: false,
  });
}

/** The loaded answer with the move of this size, or null when it has no such size. */
function atSize(data: AccountOverview, shockPct: number): AccountOverview | null {
  if (!data.scenario) return { ...data, scenario: null };
  if (data.scenario.shock_pct === shockPct) return data;
  const scenario = data.scenarios?.find((s) => s.shock_pct === shockPct);
  return scenario ? { ...data, scenario } : null;
}

/**
 * The account's value and one price move, always from the same answer: the value
 * and its loss are never from two sets of prices. The usual sizes come with the
 * first answer, so choosing another one asks nothing.
 *
 * ``data.scenario`` is undefined while a size the answer did not carry is on its
 * way, and null when there is nothing a price move would change.
 *
 * ``close`` values the account as the comparison does: at the last completed
 * close, so an amount typed from it is one the comparison accepts.
 */
export function useAccountOverview(
  portfolioId: string | null,
  shockPct = DEFAULT_SHOCK,
  prices: "latest" | "close" = "latest",
) {
  const usual = useOverviewAt(portfolioId, DEFAULT_SHOCK, prices);
  const found = useMemo(() => usual.data && atSize(usual.data, shockPct), [usual.data, shockPct]);
  const other = useOverviewAt(portfolioId, shockPct, prices, found === null);
  const data: AccountOverview | undefined =
    found ?? other.data ?? (usual.data && { ...usual.data, scenario: undefined });
  return {
    data,
    error: usual.error ?? other.error,
    isError: usual.isError,
    isLoading: usual.isLoading,
    isFetching: usual.isFetching || other.isFetching,
    scenarioFailed: found === null && other.isError,
    refetch: () => void (found === null ? other : usual).refetch(),
  };
}

export function useAccountValueHistory(portfolioId: string | null) {
  const { accessToken, user } = useAuth();
  return useQuery<AccountValueHistory>({
    queryKey: ["risk", "account_value_history", user?.id ?? null, portfolioId],
    enabled: Boolean(accessToken && portfolioId),
    queryFn: async ({ signal }) =>
      forBook(
        await apiFetch<AccountValueHistory>(
          `/api/v1/account/value_history?expected_portfolio_id=${portfolioId}`,
          { authToken: accessToken!, schema: accountValueHistorySchema, signal },
        ),
        portfolioId!,
      ),
    staleTime: 10 * 60 * 1000,
    retry: false,
  });
}

export type CompareInput = {
  portfolioId: string;
  plans: UserPlan[];
  shockPct: number;
  lossLimitUsd?: number | null;
  riskPreference?: number | null;
};

export function useAccountCompare() {
  const { accessToken } = useAuth();
  return useMutation<AccountComparison, Error, CompareInput>({
    mutationFn: async (input) =>
      forBook(
        await apiFetch<AccountComparison>("/api/v1/account/compare", {
          method: "POST",
          authToken: accessToken!,
          schema: accountComparisonSchema,
          body: {
            expected_portfolio_id: input.portfolioId,
            plans: input.plans,
            shock_pct: input.shockPct,
            loss_limit_usd: input.lossLimitUsd ?? null,
            risk_preference: input.riskPreference ?? null,
          },
        }),
        input.portfolioId,
      ),
  });
}

export type SaveInput = {
  portfolioId: string;
  resultId: string;
  receipt: { record: string; signature: string; save_available: boolean };
  title?: string | null;
  watchMetric: "scenario_loss" | "largest_position" | "leverage" | "volatility";
  reviewAt?: string | null;
};

function useRefreshPlans() {
  const qc = useQueryClient();
  return () => {
    void qc.invalidateQueries({ queryKey: ["risk", "plans"] });
    void qc.invalidateQueries({ queryKey: ["journey"] });
  };
}

/** Safe to repeat: the same result saves once, and a retry returns that plan. */
export function useSaveAccountPlan() {
  const { accessToken } = useAuth();
  const refreshPlans = useRefreshPlans();
  return useMutation<SavedAccountPlan, Error, SaveInput>({
    mutationFn: (input) =>
      apiFetch<SavedAccountPlan>(`/api/v1/account/compare/${input.resultId}/save`, {
        method: "POST",
        authToken: accessToken!,
        schema: savedAccountPlanSchema,
        body: {
          expected_portfolio_id: input.portfolioId,
          receipt: input.receipt,
          confirmed: true,
          title: input.title ?? null,
          watch_metric: input.watchMetric,
          review_at: input.reviewAt ?? null,
        },
      }),
    onSuccess: refreshPlans,
  });
}

function useReadPlan(onSuccess?: () => void) {
  const { accessToken } = useAuth();
  return useMutation<SavedAccountPlan, Error, { portfolioId: string; resultId: string }>({
    mutationFn: ({ portfolioId, resultId }) =>
      apiFetch<SavedAccountPlan>(
        `/api/v1/account/plans/${resultId}?expected_portfolio_id=${portfolioId}`,
        { authToken: accessToken!, schema: savedAccountPlanSchema },
      ),
    onSuccess,
  });
}

/** A saved plan, as it was when it was saved. */
export function useOpenAccountPlan() {
  return useReadPlan();
}

/** Did an earlier save go through? 404 means it did not. */
export function useCheckAccountPlan() {
  return useReadPlan(useRefreshPlans());
}

/** The saved numbers next to the same numbers today. Runs when asked. */
export function useReviewAccountPlan() {
  const { accessToken } = useAuth();
  const refreshPlans = useRefreshPlans();
  return useMutation<AccountPlanReview, Error, { portfolioId: string; planId: string }>({
    mutationFn: ({ portfolioId, planId }) =>
      apiFetch<AccountPlanReview>(`/api/v1/account/plans/${planId}/review`, {
        method: "POST",
        authToken: accessToken!,
        schema: accountPlanReviewSchema,
        body: { expected_portfolio_id: portfolioId },
      }),
    onSuccess: (r) => {
      if (r.status === "comparable") refreshPlans();
    },
  });
}

/** Room left under the user's own limit; negative means over it. */
export function limitRemaining(
  pnlUsd: number | null | undefined,
  limitUsd: number | null | undefined,
): number | null {
  if (pnlUsd == null || limitUsd == null) return null;
  return limitUsd - Math.max(0, -pnlUsd);
}
