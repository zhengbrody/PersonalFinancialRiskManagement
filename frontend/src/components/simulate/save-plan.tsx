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
import { describePlan, everyHoldingIn } from "@/lib/whatif";

const WATCH = [
  { value: "scenario_loss", label: "The loss in this case" },
  { value: "largest_position", label: "Largest holding" },
  { value: "leverage", label: "Borrowing" },
  { value: "volatility", label: "Ups and downs" },
] as const;

type Outcome =
  | { kind: "saved" }
  | { kind: "unknown" }
  | { kind: "not_saved"; text: string; retry: boolean };

/**
 * The server sends these before it writes anything. Every other code, and a
 * lost connection, can follow a save that went through: we do not know.
 * `first` also means it looked for an earlier save of this result and found
 * none, so these still settle it when an earlier answer was lost.
 */
const NOT_SAVED: Record<string, { text: string; retry?: boolean; first?: boolean }> = {
  comparison_expired: { text: "These prices are too old. Run it again, then save.", first: true },
  comparison_stale: { text: "Your portfolio changed since you ran this. Run it again, then save.", first: true },
  comparison_version_changed: { text: "The way we work this out changed. Run it again, then save.", first: true },
  invalid_review_date: { text: "Choose a review date in the future.", retry: true, first: true },
  plan_snapshot_too_large: { text: "This result is too large to save. It stays here while this page is open.", first: true },
  untrusted_account_plan: { text: "We could not verify this result. Run it again, then save." },
  portfolio_changed: { text: "This result belongs to another portfolio. Switch back to it, then run it again." },
  plan_signing_unavailable: { text: "Saving is not available right now. Try again later.", retry: true },
  account_save_unavailable: { text: "Saving is not available right now. Try again later.", retry: true },
  comparison_save_unavailable: { text: "Saving is not available right now. Try again later.", retry: true },
  analysis_busy: { text: "Another calculation is running. Try again in a moment.", retry: true },
  unauthorized: { text: "Sign in again, then save.", retry: true },
};

const capitalized = (text: string) => text.charAt(0).toUpperCase() + text.slice(1);

function saveOutcome(error: unknown, wasUnknown: boolean): Outcome {
  const known = error instanceof ApiError ? NOT_SAVED[error.code] : undefined;
  if (!known || (wasUnknown && !known.first)) return { kind: "unknown" };
  return { kind: "not_saved", text: known.text, retry: known.retry ?? false };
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
  option,
  outdated,
  onSaved,
}: {
  comparison: AccountComparison;
  plan: PlanResult;
  /** Which of two options this is, such as "Option 1". */
  option?: string;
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
        {comparison.save_available && !receipt ? "This result is too large to save." : "Saving is not available right now."}{" "}
        Your result stays here while this page is open.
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
          setOutcome(saveOutcome(error, outcome?.kind === "unknown"));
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
          setOutcome(
            error instanceof ApiError && error.code === "account_plan_missing"
              ? { kind: "not_saved", text: "You can save it now.", retry: true }
              : { kind: "unknown" },
          ),
      },
    );
  }

  const base = comparison.baseline;
  const after = plan.side;
  const canStart = !outdated && !open && (!outcome || (outcome.kind === "not_saved" && outcome.retry));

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
            <p>It was not saved. {outdated ? "Run it again to save it." : outcome.text}</p>
          )}
        </div>
      )}

      {canStart && (
        <Button type="button" variant="outline" className="h-11" onClick={() => setOpen(true)}>
          {option ? `Save ${option} as a plan` : "Save as a plan"}
        </Button>
      )}

      {open && !outdated && (
        <form
          aria-label={option ? `Save ${option} as a plan` : "Save as a plan"}
          className="space-y-4 rounded-xl border border-border p-4"
          onSubmit={(e) => {
            e.preventDefault();
            submit();
          }}
        >
          <h4 ref={formRef} tabIndex={-1} className="text-base font-semibold outline-none">
            {option ? `${option}: check this before you save` : "Check this before you save"}
          </h4>
          <div className="space-y-1 text-sm">
            <p className="font-medium">What you assumed</p>
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              <li>{describePlan(plan.plan, money.usd)}</li>
              <li>
                {capitalized(everyHoldingIn(comparison.snapshot.sources, [comparison.baseline, plan.side]))}{" "}
                {moved(comparison.shock_pct)} at once, from prices on{" "}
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
            <ul className="list-disc space-y-1 pl-5 text-muted-foreground">
              {(
                [
                  [comparison.shock_pct, base.scenario_pnl_usd, after.scenario_pnl_usd],
                  [-comparison.shock_pct, base.opposite_pnl_usd, after.opposite_pnl_usd],
                ] as const
              ).map(([move, now, then]) => (
                <li key={move}>
                  If they {moved(move)}: <span className="whitespace-nowrap">{money.signedUsd(now)} now</span>,{" "}
                  <span className="whitespace-nowrap">{money.signedUsd(then)}</span> with the change.
                </li>
              ))}
            </ul>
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
