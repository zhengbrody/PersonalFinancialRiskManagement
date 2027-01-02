"use client";

/**
 * One line under the account value: what needs attention, the next thing to
 * try, or that nothing material changed. It keeps its height while the answers
 * load, and it never reads a missing answer as "nothing is wrong".
 */

import Link from "next/link";
import { Button } from "@/components/ui/button";
import { WorkspaceIcon } from "@/components/ui/workspace-icon";
import { useAmounts } from "@/lib/account-session";
import type { TodayAction } from "@/lib/today-priority";

export const WHAT_WE_CHECK = "We check prices, high risks, score drops and review dates.";

type Unchecked = { missing: string[]; retry: () => void };

export type StepStatus =
  | { state: "checking" }
  | { state: "action"; action: TodayAction; urgent: boolean; unchecked?: Unchecked }
  | ({ state: "failed" } & Unchecked)
  | { state: "quiet" }
  | { state: "first_record" };

export function ActionRow({ action, urgent = false }: { action: TodayAction; urgent?: boolean }) {
  return (
    <Link href={action.href} className="group flex min-h-[3.75rem] items-center gap-3 py-2">
      <span className="min-w-0 flex-1">
        <span className="block text-[0.9375rem] font-medium group-hover:underline">
          {urgent && <span className="text-warning">Needs attention: </span>}
          {action.title}
        </span>
        <span className="block text-[0.8125rem] text-muted-foreground">{action.description}</span>
      </span>
      <WorkspaceIcon name="arrow" className="h-5 w-5 shrink-0 text-primary" />
    </Link>
  );
}

function CouldNotCheck({ missing, retry }: Unchecked) {
  return (
    <div className="flex items-center justify-between gap-3">
      <p className="min-w-0 text-sm text-muted-foreground">We could not check {missing.join(", ")}.</p>
      <Button
        type="button"
        variant="ghost"
        className="-mr-3 min-h-11 shrink-0 px-3 text-primary"
        onClick={retry}
      >
        Try again
      </Button>
    </div>
  );
}

export function NextStep({ status }: { status: StepStatus }) {
  return (
    <section
      aria-label="What to look at next"
      aria-live="polite"
      // One action row plus the line below it.
      className="flex min-h-[calc(3.75rem+1px)] flex-col justify-center border-b border-border"
    >
      {status.state === "action" && (
        <>
          <ActionRow action={status.action} urgent={status.urgent} />
          {status.unchecked && <CouldNotCheck {...status.unchecked} />}
        </>
      )}
      {status.state === "checking" && (
        <p className="text-[0.9375rem] text-muted-foreground">Checking for anything that changed…</p>
      )}
      {status.state === "failed" && <CouldNotCheck missing={status.missing} retry={status.retry} />}
      {(status.state === "quiet" || status.state === "first_record") && (
        <div className="py-2">
          <p className="text-[0.9375rem] font-medium">
            {status.state === "quiet" ? "No material change detected" : "Nothing to compare with yet"}
          </p>
          <p className="text-[0.8125rem] text-muted-foreground">
            {status.state === "quiet"
              ? WHAT_WE_CHECK
              : "Changes show here once there is an earlier score to compare."}
          </p>
        </div>
      )}
    </section>
  );
}

export function AlsoWorthALook({
  actions,
  continueTitle,
}: {
  actions: TodayAction[];
  continueTitle: string | undefined;
}) {
  const amounts = useAmounts();
  if (actions.length === 0 && !continueTitle) return null;
  return (
    <section aria-labelledby="also-look">
      <h2 id="also-look" className="text-[0.9375rem] font-medium">
        Also worth a look
      </h2>
      <div className="mt-1 divide-y divide-border">
        {actions.map((a) => (
          <ActionRow key={a.kind} action={a} />
        ))}
        {continueTitle && (
          <ActionRow
            action={{
              kind: "review_plan",
              title: amounts.text(continueTitle),
              description: "Continue this saved plan.",
              href: "/analyze?view=plan",
            }}
          />
        )}
      </div>
    </section>
  );
}
