"use client";

/**
 * Save one comparison as a plan to look at again. The server checks its own
 * signed receipt; the page sends no numbers. When an answer is lost the page
 * says it does not know, and offers a check and a retry that cannot save twice.
 */

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ChoiceGroup, moved, useMoney } from "@/components/simulate/parts";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { day } from "@/lib/account-format";
import { type SaveInput, useCheckAccountPlan, useSaveAccountPlan } from "@/lib/account-queries";
import type { AccountComparison, PlanResult } from "@/lib/account-schemas";
import { track } from "@/lib/analytics";
import { ApiError } from "@/lib/api";
import { COMPARISON_SETTLED_CODES, classifySaveFailure } from "@/lib/copilot-save-outcome";
import { describePlan } from "@/lib/whatif";

const WATCH = [
  { value: "scenario_loss", label: "The loss in this case" },
  { value: "largest_position", label: "Largest holding" },
  { value: "leverage", label: "Borrowing" },
  { value: "volatility", label: "Ups and downs" },
] as const;

type Outcome =
  | { kind: "saved" }
  | { kind: "unknown" }
  | { kind: "not_saved" }
  | { kind: "run_again" }
  | { kind: "refused"; message: string };

const RUN_AGAIN_CODES = new Set([
  "comparison_expired",
  "comparison_stale",
  "comparison_version_changed",
  "portfolio_changed",
]);
// The server refuses with these before it writes anything. Any other code
// could follow a save that went through, so it counts as "we do not know".
const SETTLED_CODES = [
  ...COMPARISON_SETTLED_CODES,
  "comparison_version_changed",
  "account_save_unavailable",
  "not_comparable",
  "invalid_review_date",
];

function saveOutcome(error: unknown): Outcome {
  const failure = classifySaveFailure(error, {
    settled: SETTLED_CODES,
    retrieve: false,
    uncertainSave: "",
    uncertainRead: "",
    vanished: "",
  });
  if (!failure.definite) return { kind: "unknown" };
  return error instanceof ApiError && RUN_AGAIN_CODES.has(error.code)
    ? { kind: "run_again" }
    : { kind: "refused", message: failure.message };
}

/** Nine in the morning, the user's time, on the day they picked. */
function reviewInstant(date: string): string | null {
  const at = new Date(`${date}T09:00:00`);
  return date && !Number.isNaN(at.getTime()) ? at.toISOString() : null;
}

function tomorrow(): string {
  const d = new Date();
  d.setDate(d.getDate() + 1);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

export function SavePlan({
  comparison,
  plan,
  outdated,
  onSaved,
}: {
  comparison: AccountComparison;
  plan: PlanResult;
  outdated: boolean;
  onSaved: () => void;
}) {
  const money = useMoney();
  const save = useSaveAccountPlan();
  const check = useCheckAccountPlan();
  const [open, setOpen] = useState(false);
  const [title, setTitle] = useState("");
  const [watch, setWatch] = useState<SaveInput["watchMetric"]>("scenario_loss");
  const [reviewOn, setReviewOn] = useState("");
  const [outcome, setOutcome] = useState<Outcome | null>(null);
  const statusRef = useRef<HTMLDivElement>(null);
  const formRef = useRef<HTMLHeadingElement>(null);
  const busy = save.isPending || check.isPending;

  // The button that was pressed goes away, so focus follows what happened.
  useEffect(() => {
    if (outcome) statusRef.current?.focus();
  }, [outcome]);
  useEffect(() => {
    if (open) formRef.current?.focus();
  }, [open]);

  const receipt = plan.receipt;
  if (!comparison.save_available || !receipt?.save_available) {
    return (
      <p className="text-sm text-muted-foreground">
        Saving is not available right now. Your result stays here while this page is open.
      </p>
    );
  }

  function saved() {
    setOutcome({ kind: "saved" });
    setOpen(false);
    track("risk_plan_saved", {});
    track("journey_step_completed", { step: "plan" });
    onSaved();
  }
  function submit() {
    save.mutate(
      {
        portfolioId: comparison.portfolio_id,
        resultId: plan.result_id,
        receipt: receipt!,
        title: title.trim() || null,
        watchMetric: watch,
        reviewAt: reviewInstant(reviewOn),
      },
      {
        onSuccess: saved,
        onError: (error) => {
          setOutcome(saveOutcome(error));
          setOpen(false);
        },
      },
    );
  }
  function checkSaved() {
    check.mutate(
      { portfolioId: comparison.portfolio_id, resultId: plan.result_id },
      {
        onSuccess: saved,
        onError: (error) =>
          setOutcome({
            kind: error instanceof ApiError && error.status === 404 ? "not_saved" : "unknown",
          }),
      },
    );
  }

  const base = comparison.baseline;
  const after = plan.side;
  const canStart = !outdated && !open && (!outcome || outcome.kind === "not_saved" || outcome.kind === "refused");

  return (
    <div className="space-y-3">
      {outcome && (
        <div
          ref={statusRef}
          tabIndex={-1}
          role="status"
          className="space-y-3 rounded-xl border border-border p-4 text-sm outline-none"
        >
          {outcome.kind === "saved" && (
            <p>
              Saved. Your holdings did not change.{" "}
              <Link href="/analyze?view=plan" className="font-medium text-primary underline">
                See it in Action Plan
              </Link>
            </p>
          )}
          {outcome.kind === "unknown" && (
            <>
              <p>We do not know if this was saved. The answer did not reach us.</p>
              <div className="flex flex-wrap gap-2">
                <Button type="button" className="h-11" disabled={busy} onClick={checkSaved}>
                  {check.isPending ? "Checking…" : "Check"}
                </Button>
                {!outdated && (
                  <Button type="button" variant="outline" className="h-11" disabled={busy} onClick={submit}>
                    {save.isPending ? "Saving…" : "Try saving again"}
                  </Button>
                )}
              </div>
              {!outdated && (
                <p className="text-xs text-muted-foreground">Trying again is safe. It cannot save twice.</p>
              )}
            </>
          )}
          {outcome.kind === "not_saved" && (
            <p>It was not saved. {outdated ? "Run it again to save it." : "You can save it now."}</p>
          )}
          {outcome.kind === "run_again" && (
            <p>This was not saved: the result is too old, or your portfolio changed. Run it again, then save.</p>
          )}
          {outcome.kind === "refused" && <p>This was not saved. {outcome.message}</p>}
        </div>
      )}

      {canStart && (
        <Button type="button" variant="outline" className="h-11" onClick={() => setOpen(true)}>
          Save as a plan
        </Button>
      )}

      {open && !outdated && (
        <form
          aria-label="Save as a plan"
          className="space-y-4 rounded-xl border border-border p-4"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <h4 ref={formRef} tabIndex={-1} className="text-base font-semibold outline-none">
            Check this before you save
          </h4>
          <div className="space-y-1 text-sm">
            <p className="font-medium">What you assumed</p>
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              <li>{describePlan(plan.plan, money.usd)}</li>
              <li>
                Every stock and fund {moved(comparison.shock_pct)} at once, from prices on{" "}
                {day(comparison.snapshot.price_as_of)}.
              </li>
              <li>
                {comparison.loss_limit_usd == null
                  ? "You set no loss limit."
                  : `The most you would accept losing is ${money.usd(comparison.loss_limit_usd)}.`}
              </li>
              <li>Fees, tax and loan interest are not included.</li>
            </ul>
          </div>
          <div className="space-y-1 text-sm">
            <p className="font-medium">What you expect to change</p>
            <p className="text-muted-foreground">
              In this case: {money.signedUsd(base.scenario_pnl_usd)} now,{" "}
              {money.signedUsd(after.scenario_pnl_usd)} with the change. The other way:{" "}
              {money.signedUsd(base.opposite_pnl_usd)} now, {money.signedUsd(after.opposite_pnl_usd)} with
              the change.
            </p>
          </div>
          <ChoiceGroup legend="What to watch" options={WATCH} value={watch} onChange={setWatch} />
          <div className="grid gap-4 sm:grid-cols-2">
            <label className="block min-w-0 space-y-1 text-sm">
              <span className="font-medium">Look at it again on (optional)</span>
              <Input
                type="date"
                min={tomorrow()}
                value={reviewOn}
                onChange={(e) => setReviewOn(e.target.value)}
                className="h-11 text-base"
              />
            </label>
            <label className="block min-w-0 space-y-1 text-sm">
              <span className="font-medium">Name (optional)</span>
              <Input
                value={title}
                maxLength={120}
                onChange={(e) => setTitle(e.target.value)}
                className="h-11 text-base"
              />
            </label>
          </div>
          <p className="text-sm">This saves an analysis. It does not change your holdings.</p>
          <div className="flex flex-wrap gap-2">
            <Button type="submit" className="h-11" disabled={busy}>
              {save.isPending ? "Saving…" : "Save plan"}
            </Button>
            <Button type="button" variant="ghost" className="h-11" disabled={busy} onClick={() => setOpen(false)}>
              Cancel
            </Button>
          </div>
        </form>
      )}
    </div>
  );
}
