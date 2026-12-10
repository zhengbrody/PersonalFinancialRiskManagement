"use client";

/**
 * Reusable What-if lab. Loads the ACTIVE book's holdings into editable sandbox
 * rows, lets the user nudge them (±10% or free edit), re-scores via the SAME
 * deterministic backend the public sandbox uses (POST /risk/score — no
 * client-side risk math), and shows a before→after <WhatIfCompare> vs the
 * baseline the caller passes. Simulation only — holdings are never mutated.
 *
 * Registers an unsaved-analysis guard with the portfolio context so switching
 * the active book while a run is unsaved prompts Save/Discard, and offers
 * "Save as risk plan" (PR2). The scoring algorithm + row-mapping are the shared
 * lib/whatif + /risk/score; this is only the focused UI.
 */

import { useEffect, useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { WhatIfCompare } from "@/components/whatif-compare";
import { SaveAsPlan } from "@/components/save-as-plan";
import { apiFetch, ApiError } from "@/lib/api";
import { track } from "@/lib/analytics";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { RISK_TOLERANCES, isRiskFitConfirmed } from "@/lib/risk-fit";
import {
  equityTickersFromHoldings,
  nonEquitySummary,
  rowsFromHoldingsAndPrices,
  scaleValue,
} from "@/lib/whatif";
import { type ScoreResponse, scoreResponseSchema } from "@/lib/schemas";
import {
  type RiskPlan,
  useCopilotPreferences,
  useMarketPrices,
  useMyPortfolios,
} from "@/lib/queries";

type HoldingRow = { ticker: string; market_value: string };

export function WhatIfLab({
  baseline,
  saveContext,
  onRunSuccess,
}: {
  baseline: ScoreResponse | null;
  /** Fired after a sandbox re-score completes — a REAL stress interaction
   *  (used by the Analyze workspace to stamp the journey milestone). */
  onRunSuccess?: () => void;
  /** When present, offer "Save as risk plan" tied to the LIVE sandbox (the save
   *  form + its portfolio_id/source always match the sandbox on screen — no
   *  frozen prior-book snapshot can be persisted). */
  saveContext?: { portfolioId: string | null; source: RiskPlan["source"] };
}) {
  const { current, registerUnsavedGuard } = usePortfolioContext();
  const [rows, setRows] = useState<HoldingRow[]>([]);
  const [sandbox, setSandbox] = useState<ScoreResponse | null>(null);
  const [showSave, setShowSave] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<ApiError | null>(null);

  const myPortfolios = useMyPortfolios();
  const preferences = useCopilotPreferences();
  const riskProfileReady =
    baseline?.risk_preference != null ||
    (!preferences.isLoading && !preferences.isError);
  // This test's tolerance only; null = whatever the real score uses.
  const [testTolerance, setTestTolerance] = useState<number | null>(null);
  const effectiveRiskPreference =
    testTolerance ??
    baseline?.risk_preference ??
    (isRiskFitConfirmed(preferences.data) ? preferences.data!.risk_tolerance! : 3);
  const activeBook = useMemo(
    () => myPortfolios.data?.portfolios.find((p) => p.id === current?.id) ?? current ?? undefined,
    [myPortfolios.data, current],
  );
  const equityTickers = useMemo(
    () => (activeBook ? equityTickersFromHoldings(activeBook.holdings) : []),
    [activeBook],
  );
  const bookPrices = useMarketPrices(equityTickers);
  const canLoad = equityTickers.length > 0 && Boolean(bookPrices.data);
  // Name what the equity sandbox leaves untouched (cash / option legs) so a
  // mixed book's before→after isn't read as a whole-portfolio restatement.
  const excluded = useMemo(() => nonEquitySummary(activeBook?.holdings), [activeBook]);

  const toleranceDiffers =
    sandbox != null && baseline != null && sandbox.risk_preference !== baseline.risk_preference;

  // Unsaved-analysis guard: a sandbox run that hasn't been saved is "dirty".
  useEffect(
    () => registerUnsavedGuard("whatif-lab", () => sandbox !== null),
    [registerUnsavedGuard, sandbox],
  );
  // A portfolio switch invalidates the sandbox (it belonged to the prior book).
  useEffect(() => {
    setRows([]);
    setSandbox(null);
    setShowSave(false);
    setError(null);
    setTestTolerance(null);
  }, [current?.id]);

  function loadMyHoldings() {
    const loaded = rowsFromHoldingsAndPrices(activeBook?.holdings, bookPrices.data);
    if (loaded.length === 0) return;
    setRows(loaded);
    setSandbox(null);
    setShowSave(false);
    track("whatif_loaded_holdings");
  }

  function nudge(i: number, factor: number) {
    setRows((prev) => prev.map((r, idx) => (idx === i ? { ...r, market_value: scaleValue(r.market_value, factor) } : r)));
  }
  function updateRow(i: number, patch: Partial<HoldingRow>) {
    setRows((prev) => prev.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));
  }
  function removeRow(i: number) {
    setRows((prev) => prev.filter((_, idx) => idx !== i));
  }

  async function run() {
    if (!riskProfileReady) return;
    setError(null);
    setLoading(true);
    try {
      const holdings = rows
        .filter((r) => r.ticker.trim() !== "")
        .map((r) => ({
          ticker: r.ticker.trim().toUpperCase(),
          market_value: Number(r.market_value) || 0,
          asset_type: "public_security" as const,
        }));
      const data = await apiFetch<ScoreResponse>("/api/v1/risk/score", {
        method: "POST",
        body: { holdings, risk_preference: effectiveRiskPreference },
        schema: scoreResponseSchema,
      });
      setSandbox(data);
      setShowSave(false); // a new run dismisses any open save form (no stale save)
      track("whatif_run");
      onRunSuccess?.();
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "unknown", String(err)));
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" size="sm" disabled={!canLoad} onClick={loadMyHoldings}>
          Start from my holdings
        </Button>
        <Button type="button" variant="outline" size="sm" onClick={() => setRows((p) => [...p, { ticker: "", market_value: "" }])}>
          Add row
        </Button>
        <span className="text-xs text-muted-foreground">
          Simulation only · holdings unchanged
        </span>
      </div>

      {excluded.hasNonEquity && (
        <p className="text-[11px] text-muted-foreground">
          This lab re-scores only the equity sleeve of your portfolio.{" "}
          {[
            excluded.optionCount > 0
              ? `${excluded.optionCount} option position${excluded.optionCount === 1 ? "" : "s"}`
              : null,
            excluded.cashCount > 0 ? "your cash balance" : null,
          ]
            .filter(Boolean)
            .join(" and ")}{" "}
          stay unchanged — option Greeks and cash deployment are not modeled here.
        </p>
      )}

      {rows.length > 0 && (
        <div className="space-y-2">
          {rows.map((r, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <input
                aria-label="Ticker"
                value={r.ticker}
                onChange={(e) => updateRow(i, { ticker: e.target.value })}
                className="w-24 rounded border border-border bg-background px-2 py-1 text-sm uppercase"
                placeholder="TICKER"
              />
              <input
                aria-label="Market value"
                value={r.market_value}
                onChange={(e) => updateRow(i, { market_value: e.target.value })}
                inputMode="decimal"
                className="w-32 rounded border border-border bg-background px-2 py-1 text-right text-sm tabular-nums"
                placeholder="$ value"
              />
              <Button type="button" variant="ghost" size="sm" onClick={() => nudge(i, 0.9)}>
                −10%
              </Button>
              <Button type="button" variant="ghost" size="sm" onClick={() => nudge(i, 1.1)}>
                +10%
              </Button>
              <button
                type="button"
                onClick={() => removeRow(i)}
                aria-label="Remove row"
                className="text-muted-foreground hover:text-destructive"
              >
                ✕
              </button>
            </div>
          ))}
          <label className="flex flex-wrap items-center gap-2 text-sm text-muted-foreground">
            Risk tolerance for this test
            <select
              className="min-h-9 rounded border border-border bg-background px-2 py-1 text-sm text-foreground"
              value={effectiveRiskPreference}
              onChange={(e) => setTestTolerance(Number(e.target.value))}
            >
              {RISK_TOLERANCES.map((t) => (
                <option key={t.value} value={t.value}>
                  {t.label}
                </option>
              ))}
            </select>
          </label>
          <Button type="button" size="sm" disabled={loading || !riskProfileReady} onClick={run}>
            {loading
              ? "Scoring…"
              : riskProfileReady
                ? "Run what-if"
                : "Loading Risk Fit…"}
          </Button>
        </div>
      )}

      {error && (
        <p className="text-sm text-destructive">Could not score the sandbox. {error.message}</p>
      )}

      {sandbox && baseline && (
        <div className="space-y-3 rounded-lg border border-border bg-muted/20 p-3">
          <WhatIfCompare
            baseline={baseline}
            sandbox={sandbox}
            onReset={() => {
              setSandbox(null);
              setShowSave(false);
            }}
          />
          {/* Scored against a different tolerance, the difference is not only
              the holdings, so it must not be stored as the plan's impact. */}
          {toleranceDiffers && (
            <p className="text-xs text-muted-foreground">
              This test used a different risk tolerance from your real score, so part of the
              difference comes from that. Match it to save a plan.
            </p>
          )}
          {saveContext && !toleranceDiffers && !showSave && (
            <Button type="button" size="sm" onClick={() => setShowSave(true)}>
              Save as risk plan
            </Button>
          )}
          {saveContext && !toleranceDiffers && showSave && (
            <SaveAsPlan
              portfolioId={saveContext.portfolioId}
              source={saveContext.source}
              baseline={baseline}
              sandbox={sandbox}
              proposedChanges={{ rows }}
              onSaved={() => setShowSave(false)}
              onCancel={() => setShowSave(false)}
            />
          )}
        </div>
      )}
      {sandbox && !baseline && (
        <p className="text-xs text-muted-foreground">
          Score your active portfolio first to compare a what-if against it.
        </p>
      )}
    </div>
  );
}
