/**
 * Saved transaction history (the backend "ledger", migration 0021).
 *
 * Saving is opt-in per import and gated at build time; with the gate off no
 * request here is ever made. Every figure these hooks return is a plain sum of
 * saved events computed by the server — nothing is derived in the browser.
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { z } from "zod";
import { apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import type { LedgerEvent } from "@/lib/broker-import";

/** Build-time gate. Turn on only after migration 0021 is applied. Default off. */
export function isTransactionHistoryEnabled(): boolean {
  return process.env.NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED === "true";
}

/** The server accepts at most this many events in one import. */
export const MAX_LEDGER_EVENTS = 10_000;

/** What an import offers to save, decided at the review step. */
export type PendingHistory = {
  source: "robinhood_activity";
  events: LedgerEvent[];
};

const importResultSchema = z.looseObject({
  batch_id: z.string().nullable(),
  rows_received: z.number(),
  rows_stored: z.number(),
  rows_duplicate: z.number(),
});
export type LedgerImportResult = z.infer<typeof importResultSchema>;

const batchSchema = z.looseObject({
  id: z.string(),
  source: z.string(),
  date_from: z.string(),
  date_to: z.string(),
  rows_received: z.number(),
  rows_stored: z.number(),
  created_at: z.string(),
});
// A plain object (not loose): the card indexes it by column, so its keys must
// be exactly these.
const yearSchema = z.object({
  year: z.number(),
  deposits: z.number(),
  withdrawals: z.number(),
  net_contributions: z.number(),
  dividends: z.number(),
  interest: z.number(),
  margin_interest: z.number(),
  fees: z.number(),
  events: z.number(),
});
const overviewSchema = z.looseObject({
  batches: z.array(batchSchema),
  years: z.array(yearSchema),
  events: z.number(),
  first_on: z.string().nullable(),
  last_on: z.string().nullable(),
});
export type LedgerBatch = z.infer<typeof batchSchema>;
export type LedgerYear = z.infer<typeof yearSchema>;
export type LedgerOverview = z.infer<typeof overviewSchema>;

const path = (portfolioId: string) => `/api/v1/portfolios/${portfolioId}/transactions`;
const overviewKey = (userId: string | null, portfolioId: string | null) =>
  ["ledger", userId, portfolioId] as const;

/** Drop nulls: the API reads an absent field as "not stated". */
function wire(event: LedgerEvent): Record<string, string | number> {
  return Object.fromEntries(
    Object.entries(event).filter(([, value]) => value !== null),
  ) as Record<string, string | number>;
}

export function useLedgerOverview(portfolioId: string | null | undefined) {
  const { accessToken, user } = useAuth();
  return useQuery<LedgerOverview>({
    queryKey: overviewKey(user?.id ?? null, portfolioId ?? null),
    enabled: isTransactionHistoryEnabled() && !!accessToken && !!portfolioId,
    retry: false,
    queryFn: () =>
      apiFetch<LedgerOverview>(path(portfolioId!), {
        authToken: accessToken ?? undefined,
        schema: overviewSchema,
      }),
  });
}

/**
 * Save an import's events. Safe to repeat: the server stores each event once,
 * so retrying after an unknown outcome (a dropped connection) cannot duplicate.
 */
export function useImportLedger() {
  const { accessToken } = useAuth();
  const queryClient = useQueryClient();
  return useMutation<LedgerImportResult, Error, { portfolioId: string; history: PendingHistory }>({
    mutationFn: ({ portfolioId, history }) =>
      apiFetch<LedgerImportResult>(`${path(portfolioId)}/import`, {
        method: "POST",
        body: { source: history.source, events: history.events.map(wire) },
        authToken: accessToken ?? undefined,
        schema: importResultSchema,
      }),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["ledger"] }),
  });
}

export function useDeleteLedgerBatch() {
  const { accessToken } = useAuth();
  const queryClient = useQueryClient();
  return useMutation<unknown, Error, { portfolioId: string; batchId: string }>({
    mutationFn: ({ portfolioId, batchId }) =>
      apiFetch(`${path(portfolioId)}/batches/${batchId}`, {
        method: "DELETE",
        authToken: accessToken ?? undefined,
      }),
    // Refetch whether it succeeded or not: after a failure the list must show
    // what is actually still saved, not what we hoped to remove.
    onSettled: () => queryClient.invalidateQueries({ queryKey: ["ledger"] }),
  });
}
