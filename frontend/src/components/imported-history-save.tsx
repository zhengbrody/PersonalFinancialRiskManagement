"use client";

/**
 * The step after a portfolio saves: store the transactions the user chose to
 * keep, then move on.
 *
 * The two saves are separate requests, so the second can fail after the first
 * succeeded. When it does we stay on the page and say exactly that — holdings
 * saved, history not — with a retry (safe: the server stores each event once)
 * and a way to continue without it. We never navigate away as if both worked.
 */

import { useState } from "react";
import { Button } from "@/components/ui/button";
import { ApiError } from "@/lib/api";
import { useImportLedger, type PendingHistory } from "@/lib/ledger";

type Unsaved = {
  portfolioId: string;
  history: PendingHistory;
  proceed: () => void;
  reason: "full" | "invalid" | "unavailable";
};

function reasonOf(error: unknown): Unsaved["reason"] {
  if (error instanceof ApiError) {
    if (error.code === "ledger_full") return "full";
    if (error.code === "invalid_transactions") return "invalid";
  }
  return "unavailable";
}

export function useImportedHistorySave() {
  const mutation = useImportLedger();
  const [unsaved, setUnsaved] = useState<Unsaved | null>(null);

  async function attempt(portfolioId: string, history: PendingHistory, proceed: () => void) {
    try {
      await mutation.mutateAsync({ portfolioId, history });
      setUnsaved(null);
      proceed();
    } catch (error) {
      setUnsaved({ portfolioId, history, proceed, reason: reasonOf(error) });
    }
  }

  return {
    /** Save `history` (when there is any) for the portfolio, then `proceed`. */
    saveThen(portfolioId: string, history: PendingHistory | null, proceed: () => void) {
      if (!history) return proceed();
      return attempt(portfolioId, history, proceed);
    },
    unsaved,
    saving: mutation.isPending,
    retry() {
      if (unsaved) void attempt(unsaved.portfolioId, unsaved.history, unsaved.proceed);
    },
    skip() {
      if (!unsaved) return;
      const { proceed } = unsaved;
      setUnsaved(null);
      proceed();
    },
  };
}

const DETAIL: Record<Unsaved["reason"], string> = {
  full: "This portfolio's saved history is full. Delete an earlier import from Analyze → History to make room.",
  invalid: "Some transactions in the file could not be saved as written, so none were saved.",
  unavailable: "The history could not be saved just now.",
};

export function HistoryNotSaved({
  state,
}: {
  state: ReturnType<typeof useImportedHistorySave>;
}) {
  const { unsaved, saving, retry, skip } = state;
  if (!unsaved) return null;
  // Retrying cannot help when the file itself was refused or the ledger is full.
  const retryable = unsaved.reason === "unavailable";
  return (
    <div
      role="alert"
      className="space-y-3 rounded-lg border border-warning/50 bg-warning/10 p-4 text-sm"
      data-testid="history-not-saved"
    >
      <p className="font-medium">
        Your holdings were saved. The transaction history was not saved.
      </p>
      <p className="text-muted-foreground">{DETAIL[unsaved.reason]}</p>
      <div className="flex flex-wrap gap-2">
        {retryable && (
          <Button type="button" onClick={retry} disabled={saving}>
            {saving ? "Saving…" : "Try saving the history again"}
          </Button>
        )}
        <Button type="button" variant="outline" onClick={skip} disabled={saving}>
          Continue without it
        </Button>
      </div>
    </div>
  );
}
