"use client";

/**
 * The case for and against a company. Every sentence is built from its figures
 * on the server. On a click, a model may pick which points come first; it
 * writes nothing.
 */

import Link from "next/link";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { isBillingEnabled, BETA_LIMIT_MESSAGE } from "@/lib/billing-flag";
import { ApiError } from "@/lib/api";
import { useThesis, type ThesisOutput } from "@/lib/queries";

export function ResearchThesis({ ticker, initial }: { ticker: string; initial: ThesisOutput }) {
  const m = useThesis();
  const thesis = m.data?.thesis ?? initial;
  const canOrder = [
    thesis.bull_case,
    thesis.bear_case,
    thesis.monitor_next_quarter,
    thesis.questions_for_management,
  ].some((points) => points.length > 1);

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          {thesis.key_debate && <CardTitle className="text-base">What it comes down to</CardTitle>}
          {thesis.ai_generated && (
            <span className="rounded bg-primary/15 px-2 py-0.5 text-xs font-medium text-primary">
              Order picked by AI
            </span>
          )}
        </div>
        {thesis.key_debate && (
          <CardDescription className="text-foreground">{thesis.key_debate}</CardDescription>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 sm:grid-cols-2">
          <Lane title="Bull case" items={thesis.bull_case} tone="emerald" />
          <Lane title="Bear case" items={thesis.bear_case} tone="red" />
        </div>
        <Lane title="What to watch next quarter" items={thesis.monitor_next_quarter} />
        <Lane title="What would change the view" items={thesis.what_would_change_view} />
        <Lane title="Questions for management" items={thesis.questions_for_management} />
        {thesis.warnings.map((w) => (
          <p key={w} className="text-sm text-muted-foreground">
            {w}
          </p>
        ))}
        {canOrder && !m.data && (
          <div className="flex flex-wrap items-center gap-3">
            <Button
              size="sm"
              variant="outline"
              onClick={() => m.mutate({ ticker })}
              disabled={m.isPending}
            >
              {m.isPending ? "Picking…" : "Let AI pick what to read first"}
            </Button>
            {m.isError && <ErrorNote error={m.error} />}
          </div>
        )}
        {m.data && !thesis.ai_generated && (
          <p className="text-sm text-muted-foreground">
            AI did not give a usable order, so the points are in our own order.
          </p>
        )}
        <p className="text-xs leading-relaxed text-muted-foreground">{thesis.disclaimer}</p>
      </CardContent>
    </Card>
  );
}

function Lane({
  title,
  items,
  tone,
}: {
  title: string;
  items: string[];
  tone?: "emerald" | "red";
}) {
  if (items.length === 0) return null;
  const dot = tone === "emerald" ? "bg-emerald-500" : tone === "red" ? "bg-red-500" : "bg-muted-foreground";
  return (
    <div>
      <h3 className="mb-1.5 text-xs font-semibold text-muted-foreground">{title}</h3>
      <ul className="space-y-1.5 text-sm">
        {items.map((it) => (
          <li key={it} className="flex gap-2">
            <span aria-hidden className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
            <span>{it}</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function ErrorNote({ error }: { error: Error }) {
  const overLimit = error instanceof ApiError && error.code === "quota_exceeded";
  return (
    <p role="alert" className="text-sm text-muted-foreground">
      {!overLimit ? (
        "AI could not be reached. Try again in a moment."
      ) : isBillingEnabled() ? (
        <>
          You&apos;re out of AI credits for this month.{" "}
          <Link href="/pricing" className="text-primary hover:underline">
            See plans
          </Link>
        </>
      ) : (
        BETA_LIMIT_MESSAGE
      )}
    </p>
  );
}
