"use client";

/**
 * One plain question: if every stock moved by the same amount, what would it do
 * to this account, and is that within the loss the user said they could accept?
 * The limit is theirs alone. Without one there is no verdict and no colour.
 */

import { type FormEvent, useId, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { DetailSection } from "@/components/ui/detail-section";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { pct } from "@/lib/account-format";
import { limitRemaining } from "@/lib/account-queries";
import type { AccountOverview } from "@/lib/account-schemas";
import { useAmounts, useScenario } from "@/lib/account-session";
import type { RiskLimitStatus } from "@/lib/risk-limit-queries";
import { cn } from "@/lib/utils";
import { LoadProblem } from "./load-problem";
import { moveSubject } from "./names";
import { shortfall, splitScenario } from "./scenario-split";

export const TEST_A_CHANGE = "/analyze?view=stress#test-a-change";
/** The card for it, further down Today. */
export const WATCHED_LIMIT = "#watched-limit";
export const FALLS = [-0.05, -0.1, -0.15, -0.2, -0.3, -0.4, -0.5];

/** "fell 10%" */
export function moveText(shockPct: number): string {
  const size = Number(Math.abs(shockPct * 100).toFixed(1));
  return `${shockPct < 0 ? "fell" : "rose"} ${size}%`;
}

export function ScenarioCheck({
  portfolioId,
  overview,
  failed,
  busy,
  onRetry,
  watched,
}: {
  portfolioId: string;
  /** With the move of the chosen size in it. */
  overview: AccountOverview;
  failed: boolean;
  busy: boolean;
  onRetry: () => void;
  /** Undefined or null: watching a limit is not offered, or not known yet. */
  watched?: RiskLimitStatus | null;
}) {
  const { shockPct, limitUsd: typed, setShock, setLimit } = useScenario(portfolioId);
  // The limit they have watched is theirs too, for the move it was set for.
  const kept = typed == null && watched?.limit?.shock_pct === shockPct ? watched.limit.max_loss_usd : null;
  const limitUsd = typed ?? kept;
  const { hidden, usd, signedUsd } = useAmounts();
  const titleId = useId();
  const { scenario, valuation } = overview;
  const problem = scenario ? shortfall(scenario) : null;
  const split = scenario ? splitScenario(scenario) : null;
  const subject = moveSubject(overview.positions);
  // A size chosen elsewhere is kept, not silently changed to a listed one.
  const sizes = FALLS.includes(shockPct) ? FALLS : [shockPct, ...FALLS];
  // With prices missing, fixing them is the main action instead. A change is
  // tested on one shared close, so it needs one.
  const canTest = valuation.status === "complete" && valuation.common_close?.session !== null;

  return (
    <section aria-labelledby={titleId} className="border-t border-border pt-2">
      <div className="flex flex-wrap items-center gap-x-2">
        <h2 id={titleId} className="text-lg font-semibold">
          If all your {subject.short} <span className="sr-only">{moveText(shockPct)}</span>
        </h2>
        <select
          aria-label="Size of the move"
          value={shockPct}
          onChange={(e) => setShock(Number(e.target.value))}
          className="min-h-11 rounded-md border border-input bg-background px-2 text-lg font-semibold text-foreground"
        >
          {sizes.map((size) => (
            <option key={size} value={size}>
              {moveText(size)}
            </option>
          ))}
        </select>
      </div>

      {scenario === undefined &&
        (failed ? (
          <LoadProblem text="We could not work this out just now." busy={busy} onRetry={onRetry} />
        ) : (
          <ScenarioSkeleton />
        ))}
      {scenario === null && (
        <p className="mt-2 text-[0.9375rem] text-muted-foreground">
          There are no priced stocks or funds to test in this portfolio.
        </p>
      )}

      {scenario && (
        <>
          <p className="mt-1 flex flex-wrap items-baseline gap-x-3">
            <span data-testid="scenario-pnl" className="text-3xl font-semibold tracking-tight">
              {signedUsd(scenario.pnl_usd)}
            </span>
            <span className="text-[0.9375rem] text-muted-foreground">
              {scenario.excluded.length > 0
                ? "known part only"
                : scenario.pct_of_net_equity != null &&
                  `${pct(Math.abs(scenario.pct_of_net_equity))} of net equity`}
            </span>
          </p>
          <p className="mt-1 text-[0.8125rem] text-muted-foreground">
            {problem ?? "Covers your whole account."} A what-if, not a forecast.
          </p>
          {shockPct < 0 &&
            limitUsd != null &&
            (problem ? (
              <p className="mt-1 text-[0.9375rem]">Not checked against your limit of {usd(limitUsd)}.</p>
            ) : (
              <LimitStatus remaining={limitRemaining(scenario.pnl_usd, limitUsd)!} limitUsd={limitUsd} />
            ))}
          {shockPct < 0 && !problem && kept == null && (
            <LossLimit limitUsd={typed} hidden={hidden} usd={usd} onChange={setLimit} />
          )}
          {shockPct < 0 && !problem && (kept != null || (typed != null && watched && !watched.limit)) && (
            <a
              href={WATCHED_LIMIT}
              className="inline-flex min-h-11 items-center text-[0.9375rem] font-medium text-primary hover:underline"
            >
              {kept != null ? "This is the limit you have watched" : "Have it checked after each close"}
            </a>
          )}
          {canTest && (
            <Link href={TEST_A_CHANGE} className="workspace-primary mt-3 w-full sm:w-auto">
              Test a change
            </Link>
          )}
          {split && (
            <div className="mt-3 border-b border-border">
              <DetailSection
                title="Why"
                fact={`${split.rows[0].label} is the largest part, ${signedUsd(split.rows[0].usd)}`}
              >
                <dl className="divide-y divide-border text-[0.9375rem]">
                  {split.rows.map((r) => (
                    <div key={r.label} className="flex justify-between gap-4 py-2">
                      <dt className="min-w-0 break-words">{r.label}</dt>
                      <dd className="shrink-0">{signedUsd(r.usd)}</dd>
                    </div>
                  ))}
                  <div className="flex justify-between gap-4 py-2 font-medium">
                    <dt>Total</dt>
                    <dd>{signedUsd(split.total)}</dd>
                  </div>
                </dl>
              </DetailSection>
            </div>
          )}
        </>
      )}
    </section>
  );
}

/** With `whole`, in place of the full section and as tall as it is before the
 *  user has set a limit, so nothing below it moves. */
export function ScenarioSkeleton({ whole = false }: { whole?: boolean }) {
  return (
    <div
      aria-busy="true"
      aria-label="Working out the result"
      className={cn("pt-2", whole && "min-h-[25.5rem] min-[360px]:min-h-[21.5625rem]")}
    >
      {whole && <Skeleton className="mb-3 h-9 w-64 max-w-full" />}
      <Skeleton className="h-8 w-40" />
      <Skeleton className="mt-2 h-4 w-64 max-w-full" />
      <Skeleton className="mt-4 h-20 w-full max-w-sm" />
      <Skeleton className="mt-4 h-12 w-full rounded-full sm:w-44" />
    </div>
  );
}

/** Words first; red only when the user's own number is passed. */
function LimitStatus({ remaining, limitUsd }: { remaining: number; limitUsd: number }) {
  const { hidden, usd } = useAmounts();
  const gap = Math.abs(remaining);
  const at = gap < 0.005;
  const over = !at && remaining < 0;
  const amount = usd(gap, { cents: gap < 1 });
  const words = at
    ? "Exactly at"
    : hidden
      ? over ? "Over" : "Under"
      : `${amount} ${over ? "over" : "left under"}`;
  return (
    <p role="status" data-testid="limit-status" className="mt-2 text-[0.9375rem]">
      <span className={cn("font-medium", over && "text-destructive")}>
        {words} your limit
      </span>
      {!hidden && <span className="text-muted-foreground"> of {usd(limitUsd)}</span>}
    </p>
  );
}

function LossLimit({
  limitUsd,
  hidden,
  usd,
  onChange,
}: {
  limitUsd: number | null;
  hidden: boolean;
  usd: (v: number) => string;
  onChange: (limit: number | null) => void;
}) {
  const id = useId();
  const [text, setText] = useState("");
  const [editing, setEditing] = useState(false);
  const [invalid, setInvalid] = useState(false);
  // Each step replaces the control that was used, so focus moves with it.
  const [used, setUsed] = useState(false);

  if (limitUsd != null && !editing) {
    return (
      <div className="mt-1 flex flex-wrap items-center justify-between gap-x-4">
        <p className="text-[0.9375rem]">Your loss limit: {usd(limitUsd)}</p>
        <div className="-mx-3 flex">
          <Button
            type="button"
            variant="ghost"
            className="min-h-11 px-3"
            aria-label="Change your loss limit"
            autoFocus={used}
            onClick={() => {
              setText(hidden ? "" : String(limitUsd));
              setEditing(true);
              setUsed(true);
            }}
          >
            Change
          </Button>
          <Button
            type="button"
            variant="ghost"
            className="min-h-11 px-3"
            aria-label="Remove your loss limit"
            onClick={() => {
              setUsed(true);
              onChange(null);
            }}
          >
            Remove
          </Button>
        </div>
      </div>
    );
  }

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const value = Number(text.replace(/[$,\s]/g, ""));
    if (!Number.isFinite(value) || value <= 0) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    setEditing(false);
    setText("");
    setUsed(true);
    onChange(value);
  };
  return (
    <form onSubmit={submit} className="mt-3">
      <label htmlFor={id} className="text-[0.9375rem] font-medium">
        The most you could accept losing in this move
      </label>
      <div className="mt-1 flex max-w-sm gap-2">
        <Input
          id={id}
          autoFocus={used}
          // Typed digits are an amount too.
          type={hidden ? "password" : "text"}
          inputMode="decimal"
          autoComplete="off"
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder="Amount in dollars"
          aria-invalid={invalid}
          aria-describedby={`${id}-help`}
          className="min-h-11 text-base"
        />
        <Button type="submit" variant="outline" className="min-h-11">
          Set limit
        </Button>
      </div>
      <p
        id={`${id}-help`}
        role={invalid ? "alert" : undefined}
        className={cn("mt-1 text-sm", invalid ? "text-destructive" : "text-muted-foreground")}
      >
        {invalid
          ? "Enter an amount above zero."
          : "Optional, and yours to pick. Kept for this visit only."}
      </p>
    </form>
  );
}
