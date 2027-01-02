"use client";

import { useEffect } from "react";
import Link from "next/link";
import { track } from "@/lib/analytics";
import { journeySteps, startAction } from "@/lib/today-priority";

export function SetupSteps({ done }: { done: Parameters<typeof journeySteps>[0] }) {
  const { steps, nextIndex, allDone } = journeySteps(done);
  if (allDone) return null;
  return (
    <details className="border-t border-border">
      <summary className="min-h-11 cursor-pointer py-3 text-[0.9375rem] font-medium">
        Getting started{" "}
        <span className="font-normal text-muted-foreground">
          {steps.filter((s) => s.done).length} of {steps.length} done
        </span>
      </summary>
      <ol aria-label="Getting started progress" className="divide-y divide-border text-sm">
        {steps.map((s, i) => (
          <li key={s.key} className="flex min-h-11 items-center justify-between gap-3">
            {i === nextIndex ? (
              <Link
                href={s.href}
                className="flex min-h-11 items-center font-medium text-primary hover:underline"
              >
                {s.label}
              </Link>
            ) : (
              <span className="text-muted-foreground">{s.label}</span>
            )}
            <span className="shrink-0 text-muted-foreground">
              {s.done ? "Done" : i === nextIndex ? "Next" : "To do"}
            </span>
          </li>
        ))}
      </ol>
    </details>
  );
}

export function EmptyAccount({ portfolioId }: { portfolioId: string | null }) {
  const action = startAction(portfolioId);
  const { kind } = action;
  useEffect(() => track("today_primary_action", { kind }), [kind]);
  return (
    <section aria-labelledby="empty-title" className="max-w-xl py-4 sm:py-10">
      <h2 id="empty-title" className="text-2xl font-semibold tracking-tight sm:text-3xl">
        {action.title}
      </h2>
      <p className="mt-3 text-base text-muted-foreground">{action.description}</p>
      <Link href={action.href} className="workspace-primary mt-6 w-full sm:w-auto">
        {kind === "create_portfolio" ? "Create a portfolio" : "Add holdings"}
      </Link>
      <p className="mt-4 text-sm text-muted-foreground">
        Just looking?{" "}
        <Link
          href="/demo-risk-check"
          className="inline-flex min-h-11 items-center font-medium text-primary hover:underline"
        >
          Open an example with made-up holdings
        </Link>
      </p>
    </section>
  );
}
