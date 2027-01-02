"use client";

/**
 * A loss limit checked after each market close, for as long as the user wants.
 * It starts only when they confirm every part of it. "Watching" is the server's
 * word: it says so only while checks really happen, and a check without enough
 * data is no result, never good news.
 */

import { type FormEvent, useEffect, useId, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { DetailSection } from "@/components/ui/detail-section";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { day } from "@/lib/account-format";
import { useAmounts } from "@/lib/account-session";
import { ApiError } from "@/lib/api";
import {
  type LimitChange,
  type LimitCheck,
  riskMonitorEnabled,
  type RiskLimitStatus,
  useChangeRiskLimit,
  useRiskLimit,
} from "@/lib/risk-limit-queries";
import { cn } from "@/lib/utils";
import { parseCents, toAmountText } from "@/lib/whatif";
import { LoadProblem } from "./load-problem";
import { FALLS, moveText, WATCHED_LIMIT } from "./scenario-check";

/** What a check changed, against the last one that had a result. */
const CHANGE: Record<LimitCheck["change"], string> = {
  first_check: "First check",
  no_change: "No change",
  reached_limit: "Reached your limit",
  went_over: "Went over your limit",
  still_over: "Still over your limit",
  over_again: "Over your limit again",
  back_under: "Back under your limit",
  not_enough_data: "Could not be checked",
  limit_edited: "First check of your changed limit",
  method_changed: "First check since we changed how this is worked out",
};
const RESULT: Record<LimitCheck["state"], string> = {
  ok: "under your limit",
  at_limit: "at your limit",
  over: "over your limit",
  unknown: "no result",
};

/** A notice says how the check ended, also where nothing came before it. */
const noticeText = ({ change, state }: LimitCheck) =>
  CHANGE[change].startsWith("First check") ? `${CHANGE[change]}: ${RESULT[state]}` : CHANGE[change];

type Props = {
  portfolioId: string;
  portfolioName: string;
  /** What the user already chose on the page. Nothing is filled in for them. */
  shockPct: number;
  limitUsd: number | null;
};

export function MonitorLimit(props: Props) {
  return riskMonitorEnabled() ? <Card {...props} /> : null;
}

function Card({ portfolioId, portfolioName, shockPct, limitUsd }: Props) {
  const status = useRiskLimit(portfolioId);
  const change = useChangeRiskLimit(portfolioId);
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const titleId = useId();
  const titleRef = useRef<HTMLHeadingElement>(null);
  const data = status.data;
  const limit = data?.limit ?? null;
  if (data === null) return null; // not offered here

  // The button that was pressed goes away, so focus moves to the card's title.
  const back = () => {
    setMode("view");
    titleRef.current?.focus();
  };
  // A failure goes back too: what counts then is what is stored, not the form.
  const send = (next: LimitChange) => change.mutate(next, { onSettled: back });

  return (
    <section
      id={WATCHED_LIMIT.slice(1)}
      aria-labelledby={titleId}
      className="scroll-mt-24 space-y-3 border-t border-border pt-4"
    >
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <h2 id={titleId} ref={titleRef} tabIndex={-1} className="text-lg font-semibold outline-none">
          {limit ? "Your watched limit" : "Monitor this limit"}
        </h2>
        {limit && (
          <Badge tone={data?.watching ? "success" : "warning"} className="text-xs">
            {data?.watching ? "Watching" : limit.status === "paused" ? "Paused" : "Not watching"}
          </Badge>
        )}
      </div>

      {status.isLoading && <Skeleton className="h-16 w-full" />}
      {status.isError && (
        <LoadProblem
          text={
            data
              ? "We could not check this again. What you see is from your last visit here."
              : "We could not load your watched limit, so we do not know if it is being checked."
          }
          busy={status.isFetching}
          onRetry={() => void status.refetch()}
        />
      )}
      {change.isError && (
        <p role="alert" className="text-sm text-destructive">
          {failureText(change.error)}
        </p>
      )}

      {data && mode === "edit" && (
        <LimitForm
          portfolioName={portfolioName}
          shockPct={limit?.shock_pct ?? shockPct}
          limitUsd={limit?.max_loss_usd ?? limitUsd}
          version={limit?.version ?? 0}
          paused={limit?.status === "paused"}
          busy={change.isPending}
          onCancel={back}
          onConfirm={(rule) => send({ do: "save", ...rule })}
        />
      )}
      {data && !limit && mode !== "edit" && (
        <>
          <p className="text-[0.9375rem] text-muted-foreground">
            Have one loss limit for this portfolio checked after each market close. Results show here
            only.
          </p>
          <Button type="button" variant="outline" className="min-h-11" onClick={() => setMode("edit")}>
            Set it up
          </Button>
        </>
      )}
      {data && limit && mode !== "edit" && (
        <>
          <Watched status={data} limit={limit} busy={change.isPending} onRead={(checkId) => send({ do: "read", checkId })} />
          {mode === "delete" ? (
            <ConfirmDelete busy={change.isPending} onCancel={back} onConfirm={() => send({ do: "delete" })} />
          ) : (
            <div className="-ml-3 flex flex-wrap">
              <Action onClick={() => setMode("edit")} disabled={change.isPending}>
                Edit
              </Action>
              <Action
                onClick={() => send({ do: limit.status === "paused" ? "resume" : "pause" })}
                disabled={change.isPending}
              >
                {limit.status === "paused" ? "Resume" : "Pause"}
              </Action>
              <Action onClick={() => setMode("delete")} disabled={change.isPending}>
                Delete
              </Action>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Action(props: { onClick: () => void; disabled: boolean; children: string }) {
  return <Button type="button" variant="ghost" className="min-h-11 px-3" {...props} />;
}

function Watched({
  status,
  limit,
  busy,
  onRead,
}: {
  status: RiskLimitStatus;
  limit: NonNullable<RiskLimitStatus["limit"]>;
  busy: boolean;
  onRead: (checkId: string) => void;
}) {
  const { usd } = useAmounts();
  const last = status.last_check;
  return (
    <div className="space-y-3 text-[0.9375rem]">
      <p>
        If everything you hold {moveText(limit.shock_pct)}, at most {money(usd, limit.max_loss_usd)} lost.{" "}
        <span className="text-muted-foreground">Whole account, in US dollars, after each close.</span>
      </p>
      {!status.watching && status.message && <p className="text-warning">{status.message}</p>}

      {status.unread.length > 0 && (
        <ul aria-label="New since you last looked" className="divide-y divide-border border-y border-border">
          {status.unread.map((check) => (
            <li key={check.id} className="flex items-center justify-between gap-3 py-1">
              <span>
                <span className="font-medium">{noticeText(check)}</span>{" "}
                <span className="text-muted-foreground">at the {day(check.session)} close</span>
              </span>
              <Button
                type="button"
                variant="ghost"
                className="-mr-3 min-h-11 shrink-0 px-3 text-primary"
                aria-label={`Mark as read: ${noticeText(check)}, ${day(check.session)}`}
                disabled={busy}
                onClick={() => onRead(check.id)}
              >
                Mark as read
              </Button>
            </li>
          ))}
        </ul>
      )}

      {last ? (
        <div>
          <p>
            <span className="text-muted-foreground">Last check, {day(last.session)} close:</span>{" "}
            <Outcome check={last} />
          </p>
          {status.account_saved_since && (
            <p className="text-sm text-muted-foreground">
              You saved this portfolio after that check, so it may not match what you hold now.
            </p>
          )}
        </div>
      ) : (
        <p className="text-muted-foreground">
          Not checked yet.{limit.status === "active" && " The first check is after the next market close."}
        </p>
      )}

      {status.history.length > 1 && (
        <DetailSection title="All checks" fact={`${status.history.length}, newest first`}>
          <ul className="divide-y divide-border text-sm">
            {status.history.map((check) => (
              <li key={check.id} className="py-2">
                <span className="text-muted-foreground">{day(check.session)}:</span> <Outcome check={check} />
                {check.change !== "no_change" && check.state !== "unknown" && (
                  <span className="text-muted-foreground">
                    {" "}
                    {CHANGE[check.change]}.
                    {check.account_saved &&
                      " You saved the portfolio in between, so this may not be from prices alone."}
                  </span>
                )}
              </li>
            ))}
          </ul>
        </DetailSection>
      )}
    </div>
  );
}

const money = (usd: ReturnType<typeof useAmounts>["usd"], value: number) =>
  usd(value, { cents: Math.round(value * 100) % 100 !== 0 });

/** One check in words. Red only when the user's own number was passed. */
function Outcome({ check }: { check: LimitCheck }) {
  const { hidden, usd } = useAmounts();
  const { loss_usd: loss, remaining_usd: left } = check;
  if (check.state === "unknown" || loss == null || left == null) {
    return (
      <>
        <span className="font-medium">Could not be checked.</span> {check.message}
      </>
    );
  }
  const over = check.state === "over";
  const verdict =
    check.state === "at_limit"
      ? "Exactly at your limit"
      : hidden
        ? over ? "Over your limit" : "Under your limit"
        : `${money(usd, Math.abs(left))} ${over ? "over" : "under"} your limit`; // prettier-ignore
  return (
    <>
      <span className={cn("font-medium", over && "text-destructive")}>{verdict}.</span>{" "}
      {!hidden && `The loss would be ${money(usd, loss)}, your limit was ${money(usd, check.limit_usd)}.`}
    </>
  );
}

function LimitForm({
  portfolioName,
  shockPct,
  limitUsd,
  version,
  paused,
  busy,
  onCancel,
  onConfirm,
}: {
  portfolioName: string;
  shockPct: number;
  limitUsd: number | null;
  version: number;
  paused: boolean;
  busy: boolean;
  onCancel: () => void;
  onConfirm: (rule: { version: number; shockPct: number; maxLossUsd: number }) => void;
}) {
  const { hidden } = useAmounts();
  const id = useId();
  const moveRef = useRef<HTMLSelectElement>(null);
  const [move, setMove] = useState(shockPct < 0 ? shockPct : FALLS[1]);
  const [text, setText] = useState(limitUsd == null || hidden ? "" : toAmountText(limitUsd));
  const [error, setError] = useState<string | null>(null);
  // What the form was opened on. Another device's later change is not overwritten.
  const [openedOn] = useState(version);
  const moves = FALLS.includes(move) ? FALLS : [move, ...FALLS];
  useEffect(() => moveRef.current?.focus(), []);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    const amount = parseCents(text, { allowZero: false });
    setError(amount.ok ? null : amount.error);
    if (amount.ok) onConfirm({ version: openedOn, shockPct: move, maxLossUsd: amount.cents / 100 });
  };
  return (
    <form onSubmit={submit} aria-label="The limit to check" className="space-y-4">
      <div className="grid gap-4 sm:grid-cols-2">
        <div className="space-y-1">
          <label htmlFor={`${id}-move`} className="text-sm font-medium">
            If everything you hold
          </label>
          <select
            id={`${id}-move`}
            ref={moveRef}
            value={move}
            onChange={(e) => setMove(Number(e.target.value))}
            className="block min-h-11 w-full rounded-md border border-input bg-background px-3 text-base"
          >
            {moves.map((size) => (
              <option key={size} value={size}>
                {moveText(size)}
              </option>
            ))}
          </select>
        </div>
        <div className="space-y-1">
          <label htmlFor={`${id}-amount`} className="text-sm font-medium">
            The most you could accept losing, in US dollars
          </label>
          <Input
            id={`${id}-amount`}
            type={hidden ? "password" : "text"}
            inputMode="decimal"
            autoComplete="off"
            value={text}
            onChange={(e) => setText(e.target.value)}
            aria-invalid={error !== null}
            aria-describedby={error ? `${id}-error` : undefined}
            className="min-h-11 text-base"
          />
          {error && (
            <p id={`${id}-error`} role="alert" className="text-sm text-destructive">
              {error}
            </p>
          )}
        </div>
      </div>
      <div className="text-sm">
        <p className="font-medium">What you agree to</p>
        <ul className="mt-1 list-disc space-y-1 pl-5 text-muted-foreground">
          <li className="break-words">Portfolio: {portfolioName}, the whole account.</li>
          <li>One check after each market close that has a price for every holding.</li>
          <li>Without enough data the check says so. It does not count as being under your limit.</li>
          <li>Results show in this app only. Nothing is sent to you, and nothing is traded.</li>
          <li>You can pause or delete it at any time.</li>
        </ul>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="min-h-11" disabled={busy}>
          {busy ? "Saving…" : paused ? "Confirm and keep it paused" : "Confirm and start checking"}
        </Button>
        <Button type="button" variant="ghost" className="min-h-11" disabled={busy} onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

function ConfirmDelete({
  busy,
  onCancel,
  onConfirm,
}: {
  busy: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const keep = useRef<HTMLButtonElement>(null);
  useEffect(() => keep.current?.focus(), []);
  return (
    <div className="border-l-2 border-destructive pl-4 text-sm">
      <p>Delete this limit? Checking stops, and its earlier checks are deleted too.</p>
      <div className="mt-2 flex flex-wrap gap-2">
        <Button type="button" variant="destructive" className="min-h-11" disabled={busy} onClick={onConfirm}>
          {busy ? "Deleting…" : "Delete this limit"}
        </Button>
        <Button ref={keep} type="button" variant="outline" className="min-h-11" disabled={busy} onClick={onCancel}>
          Keep it
        </Button>
      </div>
    </div>
  );
}

function failureText(error: Error): string {
  if (error instanceof ApiError && error.code === "limit_changed") {
    return "This limit was changed somewhere else. What is saved now is shown here. Check it, then try again.";
  }
  return "We do not know if that went through. What is saved now is shown here. Check it, then try again.";
}
