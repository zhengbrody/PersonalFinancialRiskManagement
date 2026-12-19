"use client";

/**
 * Risk diagnosis, shared by the Analyze Overview and the Risk Report. It shows
 * the text the server calculated and never computes or writes a number itself.
 * Opening it never runs a model: "Ask Copilot" only opens Copilot with a
 * question ready to send.
 */

import { useEffect, useRef } from "react";
import Link from "next/link";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { track } from "@/lib/analytics";
import type { RiskExplain, Severity } from "@/lib/queries";
import { cn } from "@/lib/utils";

const SEVERITY_STYLE: Record<Severity, { label: string; cls: string }> = {
  low: { label: "Low risk", cls: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400 border-emerald-500/30" },
  moderate: { label: "Moderate risk", cls: "bg-amber-500/15 text-amber-600 dark:text-amber-400 border-amber-500/30" },
  elevated: { label: "Elevated risk", cls: "bg-orange-500/15 text-orange-600 dark:text-orange-400 border-orange-500/30" },
  high: { label: "High risk", cls: "bg-red-500/15 text-red-600 dark:text-red-400 border-red-500/30" },
};

export function SeverityBadge({ severity }: { severity: Severity }) {
  const s = SEVERITY_STYLE[severity];
  return (
    <span className={cn("rounded-full border px-2.5 py-0.5 text-xs font-semibold", s.cls)}>
      {s.label}
    </span>
  );
}

/** Without enough data there is no rating to show. */
const isRated = (explain: RiskExplain) => explain.directional_allowed !== false;

/** Opens Copilot with a question in the box. The user decides whether to send. */
export function AskCopilotLink({
  question,
  source,
  label = "Ask Copilot about this",
}: {
  question: string;
  source: string; // analytics label only, never the question
  label?: string;
}) {
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
      <Link
        href={`/copilot?q=${encodeURIComponent(question)}`}
        onClick={() => track("copilot_opened", { source })}
        className="inline-flex min-h-11 items-center rounded-md border border-border px-3 text-sm font-medium hover:bg-accent focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {label}
      </Link>
      <span className="text-xs text-muted-foreground">
        Opens with a question ready. Nothing is sent until you press Ask.
      </span>
    </div>
  );
}

export function RiskDiagnosis({
  explain,
  loading,
  source,
  title = "Your risk in plain words",
}: {
  explain: RiskExplain | undefined;
  loading: boolean;
  source: "score" | "risk";
  title?: string;
}) {
  // Fire a privacy-safe funnel event once per severity (no tickers / $).
  const tracked = useRef<string | null>(null);
  useEffect(() => {
    if (!explain) return;
    const severity = isRated(explain) ? explain.severity : "not_rated";
    if (tracked.current !== severity) {
      tracked.current = severity;
      track("risk_diagnosis_viewed", { severity, source });
    }
  }, [explain, source]);

  if (loading && !explain) return <DiagnosisSkeleton />;
  if (!explain) return null;

  const rated = isRated(explain);
  const gaps = explain.data_gaps ?? [];
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">{title}</CardTitle>
          {rated ? (
            <SeverityBadge severity={explain.severity} />
          ) : (
            <span className="rounded-full border border-border bg-muted px-2.5 py-0.5 text-xs font-semibold text-muted-foreground">
              Not rated
            </span>
          )}
        </div>
        <CardDescription className="pt-1 text-sm text-foreground">
          {explain.headline}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {gaps.length > 0 && (
          <div className="rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-sm">
            <p className="font-medium">Missing from this picture</p>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {gaps.map((gap) => (
                <li key={gap}>{gap}</li>
              ))}
            </ul>
            <Link
              href="/portfolios"
              className="mt-1 inline-flex min-h-11 items-center text-primary hover:underline"
            >
              Check your holdings
            </Link>
          </div>
        )}
        <ul className="space-y-1.5 text-sm">
          {explain.summary_bullets.map((b, i) => (
            <li key={i} className="flex gap-2">
              <span aria-hidden className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-primary/70" />
              <span>{b}</span>
            </li>
          ))}
        </ul>

        {rated && (
          <div className="rounded-md border border-border bg-muted/30 px-3 py-2 text-sm">
            <span className="text-xs text-muted-foreground">Look at this first</span>
            <p className="mt-0.5 font-medium">{explain.primary_driver}</p>
          </div>
        )}

        {explain.watch_items.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {explain.watch_items.map((w, i) => (
              <span
                key={i}
                className="rounded-full border border-border bg-background px-2 py-0.5 text-xs text-muted-foreground"
              >
                {w}
              </span>
            ))}
          </div>
        )}

        <AskCopilotLink
          source={`diagnosis_${source}`}
          question={
            rated
              ? "What are the main risks in my portfolio, and what should I look at first?"
              : "What data is missing from my portfolio, and what can you still explain without it?"
          }
        />

        <ul className="space-y-0.5 border-t border-border pt-2 text-xs text-muted-foreground">
          <li>
            Calculated from your saved holdings
            {explain.price_date ? ` with prices up to ${explain.price_date}` : ""}.
          </li>
          {explain.caveats.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
        </ul>
      </CardContent>
    </Card>
  );
}

/** Things to check next: the reason, the number behind it and where to look. */
export function ActionCards({
  explain,
  loading,
}: {
  explain: RiskExplain | undefined;
  loading: boolean;
}) {
  if (loading && !explain) return <DiagnosisSkeleton />;
  if (!explain) return null;

  if (explain.suggested_actions.length === 0) {
    return (
      <Card>
        <CardContent className="py-6 text-sm text-muted-foreground">
          None of the checks on this page crossed a warning level.
        </CardContent>
      </Card>
    );
  }

  return (
    <div className="space-y-3">
      {explain.suggested_actions.map((a, i) => (
        <Card key={i}>
          <CardHeader className="pb-2">
            <CardTitle className="text-sm">{a.reason}</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2 text-sm">
            {a.evidence && (
              <p>
                <span className="text-xs uppercase tracking-wide text-muted-foreground">
                  Why
                </span>
                <br />
                {a.evidence}
              </p>
            )}
            {a.next_step && (
              <p>
                <span className="text-xs uppercase tracking-wide text-muted-foreground">
                  Possible next step
                </span>
                <br />
                {a.next_step}
              </p>
            )}
            <p className="text-xs italic text-muted-foreground">{a.disclaimer}</p>
          </CardContent>
        </Card>
      ))}
    </div>
  );
}

function DiagnosisSkeleton() {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <Skeleton className="h-4 w-40" />
          <Skeleton className="h-5 w-24" />
        </div>
        <Skeleton className="mt-2 h-4 w-3/4" />
      </CardHeader>
      <CardContent className="space-y-2">
        <Skeleton className="h-3 w-full" />
        <Skeleton className="h-3 w-5/6" />
        <Skeleton className="h-3 w-2/3" />
        <Skeleton className="mt-3 h-10 w-full" />
      </CardContent>
    </Card>
  );
}
