"use client";

/**
 * Saved risk plans. Opening one asks the server to check its own signed figures;
 * only then is it called verified and can it be compared with the account today.
 * Any other plan is shown as it was saved, with no verdict, and its change can
 * be run again. Nothing here changes holdings.
 */

import Link from "next/link";
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useAmounts } from "@/lib/account-session";
import { PlanReview } from "@/components/simulate/plan-review";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { day } from "@/lib/account-format";
import { useCheckAccountPlan, useReviewAccountPlan } from "@/lib/account-queries";
import { track } from "@/lib/analytics";
import { ApiError } from "@/lib/api";
import { type RiskPlan, useDeleteRiskPlan, useRiskPlans, useUpdateRiskPlan } from "@/lib/queries";
import { type SavedSeed, seedFromPlan, seedFromRecord } from "@/lib/whatif";

function isDue(p: RiskPlan): boolean {
  if (!p.review_at || p.status === "resolved" || p.status === "archived") return false;
  const t = new Date(p.review_at).getTime();
  return Number.isFinite(t) && t <= Date.now();
}

export function RiskPlansPanel({
  portfolioId,
  onRunAgain,
}: {
  portfolioId: string | null;
  onRunAgain: (seed: SavedSeed) => void;
}) {
  const plans = useRiskPlans(portfolioId);
  if (plans.isLoading) return <Skeleton className="h-24 w-full" />;
  if (plans.isError) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 text-sm">
        <p>We could not load your saved plans.</p>
        <Button type="button" variant="outline" className="h-11" onClick={() => void plans.refetch()}>
          Try again
        </Button>
      </div>
    );
  }
  const list = plans.data?.plans ?? [];
  if (list.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        No saved plans yet. Test a change, then save it here to look at again later.{" "}
        <Link href="/analyze?view=stress#test-a-change" className="font-medium text-primary underline">
          Test a change
        </Link>
      </p>
    );
  }
  const due = list.filter(isDue);
  return (
    <div className="space-y-3">
      {due.length > 0 && (
        <p className="rounded-xl border border-warning/50 bg-warning/10 p-3 text-sm font-medium">
          {due.length} plan{due.length === 1 ? "" : "s"} due for review
        </p>
      )}
      <ul className="divide-y divide-border">
        {[...due, ...list.filter((p) => !isDue(p))].map((p) => (
          <PlanItem key={p.id} plan={p} onRunAgain={onRunAgain} />
        ))}
      </ul>
    </div>
  );
}

/** Where the figures came from, in the server's word only. A record on file says
 *  nothing yet: its signature is checked when the plan is opened. */
function Source({ plan, checked }: { plan: RiskPlan; checked: "yes" | "failed" | "no" }) {
  if (checked === "yes") return <Badge tone="primary">Verified calculation</Badge>;
  if (checked === "failed") return <Badge>Could not be verified</Badge>;
  if (plan.provenance === "evidence_not_checked") return <Badge>Checked when opened</Badge>;
  if (plan.provenance === "unknown") return <Badge>Source could not be checked</Badge>;
  return <Badge>Source not verified</Badge>;
}

const cannotVerify = (error: unknown) =>
  error instanceof ApiError && (error.code === "account_plan_missing" || error.code === "untrusted_account_plan");

function planErrorText(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.status === 429) return "Too many checks at once. Wait a few seconds, then try again.";
    if (error.code === "portfolio_changed") return "This plan belongs to another portfolio. Switch to it first.";
    if (cannotVerify(error)) {
      return "We could not verify this plan's figures, so they are not shown. Run a new test instead.";
    }
  }
  return "That did not work just now. Nothing was changed. Try again.";
}

function PlanItem({ plan, onRunAgain }: { plan: RiskPlan; onRunAgain: (seed: SavedSeed) => void }) {
  const qc = useQueryClient();
  const open = useCheckAccountPlan();
  const review = useReviewAccountPlan();
  const update = useUpdateRiskPlan();
  const del = useDeleteRiskPlan();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const amounts = useAmounts();

  // Which endpoint opens it. Only a hint: the server decides what is verified.
  const isAccountPlan =
    plan.proposed_changes.kind === "account_compare" && plan.provenance !== "source_not_verified";
  const fromCopilot = !isAccountPlan && plan.source === "copilot" && plan.data_confidence.calculation_id === plan.id;

  const error = open.error ?? review.error;

  function runReview() {
    review.mutate(
      { portfolioId: plan.portfolio_id, planId: plan.id },
      {
        onSuccess: (r) => {
          track("risk_plan_reviewed", { outcome: r.status });
          if (r.status !== "comparable") return;
          track("journey_step_completed", { step: "review" });
          void qc.invalidateQueries({ queryKey: ["risk", "plans"] });
          void qc.invalidateQueries({ queryKey: ["journey"] });
        },
      },
    );
  }

  return (
    <li className="space-y-3 py-4 text-sm first:pt-0 last:pb-0">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <p className="break-words text-base font-medium">{amounts.text(plan.title)}</p>
          <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
            <Source plan={plan} checked={cannotVerify(error) ? "failed" : open.data ? "yes" : "no"} />
            <span>
              {[STATUS[plan.status], plan.created_at && `saved ${day(plan.created_at)}`].filter(Boolean).join(", ")}
            </span>
          </div>
          {plan.review_at && (
            <p className={isDue(plan) ? "font-medium" : "text-muted-foreground"}>
              {isDue(plan) ? "Due for review since" : "Look again on"} {day(plan.review_at)}
            </p>
          )}
        </div>
        {isAccountPlan && !open.data && (
          <Button
            type="button"
            variant="outline"
            className="h-11"
            disabled={open.isPending}
            onClick={() => open.mutate({ portfolioId: plan.portfolio_id, resultId: plan.id })}
          >
            {open.isPending ? "Opening…" : "Open"}
          </Button>
        )}
      </div>

      {error && (
        <p role="alert" className="text-destructive">
          {planErrorText(error)}
        </p>
      )}
      {open.data && !cannotVerify(error) && (
        <PlanReview
          saved={open.data}
          review={review.data}
          comparing={review.isPending}
          onCompare={runReview}
          onRunAgain={() => onRunAgain(seedFromPlan(open.data.plan.plan))}
        />
      )}
      {fromCopilot && <CopilotPlan plan={plan} />}
      {!isAccountPlan && !fromCopilot && <UnverifiedPlan plan={plan} onRunAgain={onRunAgain} />}

      <div className="flex flex-wrap gap-1">
        {plan.status !== "resolved" && (
          <Button type="button" variant="ghost" className="h-11" onClick={() => update.mutate({ id: plan.id, patch: { status: "resolved" } })}>
            Mark as done
          </Button>
        )}
        {confirmDelete ? (
          <>
            <Button type="button" variant="destructive" className="h-11" onClick={() => del.mutate(plan.id)}>
              Delete for good
            </Button>
            <Button type="button" variant="ghost" className="h-11" onClick={() => setConfirmDelete(false)}>
              Keep
            </Button>
          </>
        ) : (
          <Button type="button" variant="ghost" className="h-11" onClick={() => setConfirmDelete(true)}>
            Delete
          </Button>
        )}
      </div>
      {(update.isError || del.isError) && (
        <p role="alert" className="text-destructive">
          We could not confirm that change. Reload to see where this plan stands.
        </p>
      )}
    </li>
  );
}

const STATUS: Partial<Record<RiskPlan["status"], string>> = { resolved: "done", archived: "archived" };

/** Plans made in Copilot are read and compared there, with their own method. */
function CopilotPlan({ plan }: { plan: RiskPlan }) {
  const funding = plan.data_confidence.kind === "funding_scenarios";
  return (
    <p className="text-muted-foreground">
      Saved in Copilot.{" "}
      <Link
        href={funding ? `/copilot?funding_plan=${encodeURIComponent(plan.id)}` : "/copilot"}
        className="font-medium text-primary underline"
      >
        Open Copilot to read it
      </Link>
      {funding ? "." : " under Saved plans."} It is an analysis, not a trade.
    </p>
  );
}

const NUMBERS: [key: string, label: string, kind: "score" | "pct" | "ratio"][] = [
  ["overall_score", "Health score, out of 1000", "score"],
  ["annual_volatility", "Yearly ups and downs", "pct"],
  ["var_95_daily", "A bad day (1 in 20 was worse)", "pct"],
  ["max_drawdown", "Largest past fall", "pct"],
  ["top_holding_weight", "Largest holding", "pct"],
  ["beta_to_benchmark", "Moves with the market (beta)", "ratio"],
];

function savedNumber(blob: Record<string, unknown>, key: string, kind: (typeof NUMBERS)[number][2]): string | null {
  const v = blob[key];
  if (typeof v !== "number" || !Number.isFinite(v)) return null;
  return kind === "score" ? String(Math.round(v)) : kind === "pct" ? `${(Math.abs(v) * 100).toFixed(1)}%` : v.toFixed(2);
}

/** An older or self-reported record: readable, but it says nothing about today. */
function UnverifiedPlan({ plan, onRunAgain }: { plan: RiskPlan; onRunAgain: (seed: SavedSeed) => void }) {
  const seed = seedFromRecord(plan.proposed_changes);
  const rows = NUMBERS.flatMap(([key, label, kind]) => {
    const before = savedNumber(plan.baseline, key, kind);
    const after = savedNumber(plan.expected_impact, key, kind);
    return before || after ? [{ label, before: before ?? "Not saved", after: after ?? "Not saved" }] : [];
  });
  return (
    <details className="text-muted-foreground">
      <summary className="min-h-11 cursor-pointer py-3 font-medium text-foreground">What was saved</summary>
      <div className="space-y-3">
        <p>
          We cannot confirm where these numbers came from, so they are not compared with today. Run the change
          again to work it out from your account.
        </p>
        {plan.hypothesis && <p className="break-words">{plan.hypothesis}</p>}
        {rows.length > 0 && (
          <table className="w-full text-left tabular-nums">
            <thead>
              <tr>
                <th scope="col" className="py-1 pr-3 font-medium">As saved</th>
                <th scope="col" className="py-1 pr-3 font-medium">Before</th>
                <th scope="col" className="py-1 font-medium">After</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.label} className="border-t border-border">
                  <th scope="row" className="py-2 pr-3 font-normal">{r.label}</th>
                  <td className="py-2 pr-3">{r.before}</td>
                  <td className="py-2">{r.after}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        {seed ? (
          <Button type="button" variant="outline" className="h-11" onClick={() => onRunAgain(seed)}>
            Run this change again
          </Button>
        ) : (
          <Link href="/analyze?view=stress#test-a-change" className="inline-flex min-h-11 items-center font-medium text-primary underline">
            Test a change
          </Link>
        )}
      </div>
    </details>
  );
}
