/**
 * The loss limit a user asked us to check after each market close. Mirrors
 * backend/app/schemas/risk_limits.py. Every answer is the whole status, so the
 * page never combines two. Money is USD; ``null`` means unknown, never zero.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ApiError, apiFetch } from "@/lib/api";
import { forBook } from "@/lib/account-queries";
import { useAuth } from "@/lib/auth-context";
import { z } from "@/lib/zod";

/** Build-time gate; pair with backend MINDMARKET_RISK_MONITOR_ENABLED. Default off. */
export function riskMonitorEnabled() {
  return process.env.NEXT_PUBLIC_RISK_MONITOR_ENABLED === "true";
}

const ruleSchema = z.looseObject({
  status: z.enum(["active", "paused"]),
  version: z.number(),
  shock_pct: z.number(),
  max_loss_usd: z.number(),
  currency: z.literal("USD"),
  scope: z.literal("whole_account"),
  frequency: z.literal("each_close"),
  consented_at: z.string(),
  updated_at: z.string(),
});

const checkSchema = z.looseObject({
  id: z.string(),
  state: z.enum(["ok", "at_limit", "over", "unknown"]),
  change: z.enum([
    "first_check", "no_change", "reached_limit", "went_over", "still_over", "over_again",
    "back_under", "not_enough_data", "limit_edited", "method_changed",
  ]), // prettier-ignore
  /** The close it was valued at; for ``unknown``, the close that was looked for. */
  session: z.string(),
  loss_usd: z.number().nullish(),
  limit_usd: z.number(),
  /** limit - loss. Negative: over the limit. */
  remaining_usd: z.number().nullish(),
  shock_pct: z.number(),
  is_notice: z.boolean(),
  /** The portfolio was saved since the result this one is compared with. */
  account_saved: z.boolean().nullish(),
  message: z.string().nullish(),
  checked_at: z.string(),
});

export const riskLimitStatusSchema = z.looseObject({
  portfolio_id: z.string(),
  limit: ruleSchema.nullish(),
  /** True only while checks really happen. */
  watching: z.boolean(),
  not_watching: z
    .enum(["off", "no_limit", "paused", "job_not_reporting", "not_checked_recently"])
    .nullish(),
  message: z.string().nullish(),
  last_check: checkSchema.nullish(),
  account_saved_since: z.boolean(),
  history: z.array(checkSchema),
  unread: z.array(checkSchema),
});

export type LimitCheck = z.infer<typeof checkSchema>;
export type RiskLimitStatus = z.infer<typeof riskLimitStatusSchema>;

const key = (userId: string | undefined, portfolioId: string) =>
  ["risk", "limits", userId ?? null, portfolioId] as const;
const path = (portfolioId: string) => `/api/v1/risk/limits/${portfolioId}`;

/** ``null`` when this server does not watch limits and holds none to show:
 *  nothing to offer, and nothing that could have gone wrong. */
export function useRiskLimit(portfolioId: string) {
  const { accessToken, user } = useAuth();
  return useQuery<RiskLimitStatus | null>({
    queryKey: key(user?.id, portfolioId),
    enabled: Boolean(accessToken && riskMonitorEnabled()),
    queryFn: async ({ signal }) => {
      try {
        const status = forBook(
          await apiFetch<RiskLimitStatus>(path(portfolioId), {
            authToken: accessToken!, schema: riskLimitStatusSchema, signal,
          }), // prettier-ignore
          portfolioId,
        );
        return !status.limit && status.not_watching === "off" ? null : status;
      } catch (error) {
        if (error instanceof ApiError && error.code === "not_provisioned") return null;
        throw error;
      }
    },
    staleTime: 5 * 60 * 1000,
    retry: false,
  });
}

export type LimitChange =
  /** ``version`` is the one being changed, 0 when there is none yet. */
  | { do: "save"; version: number; shockPct: number; maxLossUsd: number }
  | { do: "pause" | "resume" | "delete" }
  | { do: "read"; checkId: string };

function request(portfolioId: string, change: LimitChange) {
  const url = path(portfolioId);
  switch (change.do) {
    case "save":
      return {
        url,
        method: "PUT" as const,
        body: {
          confirmed: true,
          version: change.version,
          shock_pct: change.shockPct,
          max_loss_usd: change.maxLossUsd,
          currency: "USD",
          scope: "whole_account",
          frequency: "each_close",
        },
      };
    case "delete":
      return { url, method: "DELETE" as const };
    case "read":
      return { url: `${url}/notices/${change.checkId}/read`, method: "POST" as const };
    default:
      return { url: `${url}/${change.do}`, method: "POST" as const };
  }
}

/** A lost answer can follow a change that was stored, so any failure reads the
 *  status again instead of assuming nothing happened. */
export function useChangeRiskLimit(portfolioId: string) {
  const { accessToken, user } = useAuth();
  const qc = useQueryClient();
  return useMutation<RiskLimitStatus, Error, LimitChange>({
    mutationFn: async (change) => {
      const { url, ...options } = request(portfolioId, change);
      return forBook(
        await apiFetch<RiskLimitStatus>(url, {
          ...options, authToken: accessToken!, schema: riskLimitStatusSchema,
        }), // prettier-ignore
        portfolioId,
      );
    },
    onSuccess: (status) => qc.setQueryData(key(user?.id, portfolioId), status),
    onError: () => qc.invalidateQueries({ queryKey: key(user?.id, portfolioId) }),
  });
}
