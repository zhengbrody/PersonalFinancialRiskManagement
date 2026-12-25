"use client";

/**
 * How positive the recent headlines of each holding are (signed-in only).
 * On demand: it spends credits, so the user clicks to run it. A row shows the
 * score and the headlines it came from, or "Not scored" and why.
 */

import Link from "next/link";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { track } from "@/lib/analytics";
import { ApiError } from "@/lib/api";
import { BETA_LIMIT_MESSAGE, isBillingEnabled } from "@/lib/billing-flag";
import { useAuth } from "@/lib/auth-context";
import { usePortfolioSentiment, type SentimentRow } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { tickerLabel } from "@/lib/crypto-assets";

function tone(score: number): string {
  if (score >= 60) return "text-emerald-600 dark:text-emerald-400";
  if (score <= 40) return "text-red-600 dark:text-red-400";
  return "text-amber-600 dark:text-amber-400";
}
function barColor(score: number): string {
  if (score >= 60) return "bg-emerald-500/70";
  if (score <= 40) return "bg-red-500/70";
  return "bg-amber-500/70";
}

export function PortfolioSentiment() {
  const { user, configured } = useAuth();
  const sentiment = usePortfolioSentiment();

  // Public visitors can't score a portfolio — keep the section signed-in only.
  if (!configured || !user) return null;

  const err = sentiment.error as ApiError | null;
  const quotaHit = err instanceof ApiError && err.code === "quota_exceeded";

  return (
    <Card>
      <CardHeader className="pb-2">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <CardTitle className="text-base">Headlines about your holdings</CardTitle>
            <CardDescription>
              AI reads recent headlines and scores how positive they are. It does not change your
              risk figures.
            </CardDescription>
          </div>
          <Button
            size="sm"
            disabled={sentiment.isPending}
            onClick={() => {
              sentiment.mutate(undefined, {
                onSuccess: (d) => track("markets_sentiment_viewed", { ai: d.ai_generated }),
              });
            }}
          >
            {sentiment.isPending
              ? "Scoring…"
              : sentiment.data
                ? "Refresh"
                : "Score my holdings"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {sentiment.isPending && (
          <>
            <Skeleton className="h-12" />
            <Skeleton className="h-12" />
          </>
        )}

        {quotaHit && (
          <div className="rounded-md border border-amber-500/30 bg-amber-500/10 p-3 text-sm">
            {isBillingEnabled() ? (
              <>
                You&apos;re out of AI credits for this month.{" "}
                <Link href="/pricing" className="font-medium text-primary hover:underline">
                  See plans →
                </Link>
              </>
            ) : (
              BETA_LIMIT_MESSAGE
            )}
          </div>
        )}
        {err && !quotaHit && (
          <p className="text-sm text-red-500">The headlines could not be scored. Try again shortly.</p>
        )}

        {sentiment.data && sentiment.data.sentiments.length === 0 && (
          <p className="text-sm text-muted-foreground">
            No holdings to score yet — add some on the Holdings page.
          </p>
        )}

        {sentiment.data?.sentiments.map((s: SentimentRow) => (
          <div key={s.ticker} className="rounded-md border border-border bg-muted/20 p-3">
            <div className="flex items-center justify-between gap-3">
              <span className="font-mono font-medium">{tickerLabel(s.ticker)}</span>
              <span
                className={cn(
                  "text-sm font-semibold",
                  s.score === null ? "text-muted-foreground" : tone(s.score),
                )}
              >
                {s.label}
              </span>
            </div>
            {s.score !== null && (
              <div
                role="meter"
                aria-label={`${tickerLabel(s.ticker)} headlines, ${s.score} of 100`}
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={s.score}
                className="mt-2 h-2 w-full overflow-hidden rounded-full bg-muted"
              >
                <div className={cn("h-full", barColor(s.score))} style={{ width: `${s.score}%` }} />
              </div>
            )}
            {s.narrative && (
              <p className="mt-1.5 text-xs text-muted-foreground">{s.narrative}</p>
            )}
            {s.headlines.length > 0 && (
              <details className="mt-1 text-xs text-muted-foreground">
                <summary className="min-h-11 cursor-pointer py-3.5">
                  {s.headlines.length === 1 ? "1 headline" : `${s.headlines.length} headlines`} read
                </summary>
                <ul className="list-disc space-y-1 pl-4">
                  {s.headlines.map((h) => (
                    <li key={h} className="break-words">
                      {h}
                    </li>
                  ))}
                </ul>
              </details>
            )}
          </div>
        ))}
      </CardContent>
    </Card>
  );
}
