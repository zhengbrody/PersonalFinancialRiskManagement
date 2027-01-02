"use client";

/**
 * Copilot preferences (Risk Fit) — view, explicitly CONFIRM, update, and
 * completely clear. <RiskFitForm> is the form itself, also shown inline on the
 * Analyze Overview; <CopilotPreferencesCard> adds the status and the clear
 * control on /copilot. Nothing is ever saved without the user pressing Confirm (the PUT is
 * the confirmation act); preferences shape which risks the Copilot emphasises
 * and never override data confidence. Hidden entirely while the feature is
 * unavailable (503 = table not provisioned). No preference VALUES are sent to
 * analytics.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { track } from "@/lib/analytics";
import { RISK_TOLERANCES } from "@/lib/risk-fit";
import {
  type CopilotPreferences as Prefs,
  useClearCopilotPreferences,
  useCopilotPreferences,
  useSaveCopilotPreferences,
} from "@/lib/queries";

const HORIZONS = [
  { value: "", label: "Not set" },
  { value: "short", label: "Short (under ~2 years)" },
  { value: "medium", label: "Medium (~2–7 years)" },
  { value: "long", label: "Long (7+ years)" },
];
const LIQUIDITY = [
  { value: "", label: "Not set" },
  { value: "low", label: "Low — I rarely need to withdraw" },
  { value: "medium", label: "Medium" },
  { value: "high", label: "High — I may need cash soon" },
];

type FormState = {
  risk_tolerance: string;
  investment_horizon: string;
  liquidity_need: string;
  concentration_limit: string; // percent, "25" = 25%
  margin_limit: string;
};

function formFrom(p: Prefs | undefined): FormState {
  return {
    risk_tolerance: p?.risk_tolerance != null ? String(p.risk_tolerance) : "",
    investment_horizon: p?.investment_horizon ?? "",
    liquidity_need: p?.liquidity_need ?? "",
    concentration_limit:
      p?.concentration_limit != null ? String(Math.round(p.concentration_limit * 100)) : "",
    margin_limit: p?.margin_limit != null ? String(p.margin_limit) : "",
  };
}

const hasOptional = (p: Prefs | undefined): boolean =>
  [p?.investment_horizon, p?.liquidity_need, p?.concentration_limit, p?.margin_limit].some(
    (v) => v != null,
  );

/** The form. Pressing Confirm is the only thing that saves. */
export function RiskFitForm({
  prefs,
  onSaved,
  actions,
}: {
  prefs: Prefs | undefined;
  onSaved?: () => void;
  /** Extra controls shown next to Confirm. */
  actions?: React.ReactNode;
}) {
  const save = useSaveCopilotPreferences();
  const [form, setForm] = useState<FormState>(formFrom(prefs));

  useEffect(() => {
    if (prefs) setForm(formFrom(prefs));
  }, [prefs]);

  const set = (k: keyof FormState) => (v: string) => setForm((f) => ({ ...f, [k]: v }));

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    // The Confirm button is disabled while saving, but pressing Enter in a
    // number input still fires onSubmit — guard so a save can't double-fire.
    if (save.isPending || !form.risk_tolerance) return;
    const body = {
      risk_tolerance: Number(form.risk_tolerance),
      investment_horizon: form.investment_horizon || null,
      liquidity_need: form.liquidity_need || null,
      concentration_limit: form.concentration_limit
        ? Number(form.concentration_limit) / 100
        : null,
      margin_limit: form.margin_limit ? Number(form.margin_limit) : null,
    };
    try {
      await save.mutateAsync(body);
    } catch {
      return; // shown below, from save.isError
    }
    track("copilot_prefs_confirmed", {}); // Privacy: NO preference values.
    onSaved?.();
  }

  return (
    <form onSubmit={submit} className="space-y-3">
      <label className="block space-y-1 text-xs">
        <span className="font-medium">How much risk are you comfortable with?</span>
        <select
          className="min-h-10 w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
          value={form.risk_tolerance}
          onChange={(e) => set("risk_tolerance")(e.target.value)}
          aria-label="Risk tolerance"
          required
        >
          <option value="">Choose one</option>
          {RISK_TOLERANCES.map((t) => (
            <option key={t.value} value={t.value}>
              {t.label}
            </option>
          ))}
        </select>
      </label>

      {/* Open when something is already stored, so nothing saved is hidden. */}
      <details open={hasOptional(prefs)}>
        <summary className="min-h-10 cursor-pointer py-2 text-xs font-medium text-muted-foreground">
          More preferences (optional)
        </summary>
        <div className="grid grid-cols-1 gap-3 pt-1 sm:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium">Investment horizon</span>
            <select
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              value={form.investment_horizon}
              onChange={(e) => set("investment_horizon")(e.target.value)}
              aria-label="Investment horizon"
            >
              {HORIZONS.map((h) => (
                <option key={h.value} value={h.value}>
                  {h.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium">Liquidity need</span>
            <select
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              value={form.liquidity_need}
              onChange={(e) => set("liquidity_need")(e.target.value)}
              aria-label="Liquidity need"
            >
              {LIQUIDITY.map((h) => (
                <option key={h.value} value={h.value}>
                  {h.label}
                </option>
              ))}
            </select>
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium">Single-name limit (% of book)</span>
            <input
              type="number"
              min={0}
              max={100}
              step={1}
              inputMode="numeric"
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              value={form.concentration_limit}
              onChange={(e) => set("concentration_limit")(e.target.value)}
              aria-label="Single-name concentration limit percent"
              placeholder="e.g. 25"
            />
          </label>
          <label className="space-y-1 text-xs">
            <span className="font-medium">Margin-leverage limit (×)</span>
            <input
              type="number"
              min={1}
              max={10}
              step={0.1}
              inputMode="decimal"
              className="w-full rounded-md border border-border bg-background px-2 py-1.5 text-sm"
              value={form.margin_limit}
              onChange={(e) => set("margin_limit")(e.target.value)}
              aria-label="Margin leverage limit"
              placeholder="e.g. 1.5"
            />
          </label>
        </div>
      </details>

      {save.isError && (
        <p className="text-xs text-destructive" role="alert">
          Could not save — check the values and try again.
        </p>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <Button
          type="submit"
          size="sm"
          className="h-auto min-h-9 whitespace-normal"
          disabled={save.isPending || !form.risk_tolerance}
        >
          {save.isPending ? "Saving…" : "Confirm preferences"}
        </Button>
        {actions}
      </div>
    </form>
  );
}

export function CopilotPreferencesCard() {
  const prefs = useCopilotPreferences();
  const clear = useClearCopilotPreferences();
  const [confirmClear, setConfirmClear] = useState(false);
  const [showScoreCta, setShowScoreCta] = useState(false);

  // Feature not provisioned / temporarily unavailable → hide entirely (same
  // contract as the weekly-digest card).
  if (prefs.isError) return null;

  function doClear() {
    clear.mutate(undefined, {
      onSuccess: () => {
        setConfirmClear(false);
        setShowScoreCta(false);
        track("copilot_prefs_cleared", {});
      },
    });
  }

  const clearControl =
    prefs.data?.confirmed &&
    (confirmClear ? (
        <>
          <Button
            type="button"
            size="sm"
            variant="destructive"
            onClick={doClear}
            disabled={clear.isPending}
          >
            {clear.isPending ? "Clearing…" : "Yes, erase completely"}
          </Button>
          <Button
            type="button"
            size="sm"
            variant="outline"
            onClick={() => setConfirmClear(false)}
          >
            Keep them
          </Button>
        </>
      ) : (
        <Button
          type="button"
          size="sm"
          variant="outline"
          onClick={() => setConfirmClear(true)}
        >
          Clear all preferences
        </Button>
      ));

  return (
    <Card id="risk-fit" className="scroll-mt-24">
      <CardHeader>
        <CardTitle className="text-base">Risk Fit</CardTitle>
      </CardHeader>
      <CardContent className="space-y-3">
        <p className="text-xs text-muted-foreground">
          Choose how much risk you are comfortable with, so your Health Score
          and simulations are measured against it. Everything else is optional.
          Nothing is inferred from your chats or holdings, and preferences
          never change holdings, observed market data or confidence gates.
        </p>

        {prefs.isLoading ? (
          <div className="space-y-2">
            <Skeleton className="h-8 w-full" />
            <Skeleton className="h-8 w-2/3" />
          </div>
        ) : (
          <>
            {prefs.data?.confirmed && (
              <p className="text-xs text-emerald-600 dark:text-emerald-400" role="status">
                Confirmed{prefs.data.confirmed_at ? ` · ${prefs.data.confirmed_at.slice(0, 10)}` : ""}
              </p>
            )}
            {showScoreCta && (
              <div className="rounded-md border border-emerald-500/30 bg-emerald-500/5 p-3" role="status">
                <p className="text-sm font-medium">Risk Fit confirmed.</p>
                <p className="mt-1 text-xs text-muted-foreground">
                  Review the recalculated score against your chosen target.
                </p>
                <Link
                  href="/analyze?view=overview"
                  className="mt-2 inline-flex text-sm font-medium text-primary hover:underline"
                >
                  Review updated Health Score →
                </Link>
              </div>
            )}
            <RiskFitForm
              prefs={prefs.data}
              onSaved={() => setShowScoreCta(true)}
              actions={clearControl}
            />
          </>
        )}
      </CardContent>
    </Card>
  );
}
