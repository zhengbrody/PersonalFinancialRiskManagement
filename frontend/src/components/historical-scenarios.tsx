"use client";

/**
 * Today's holdings replayed through COVID / 2022 / 2018 / GFC (the
 * /risk/historical_scenarios endpoint). A what-if, never the account's own past.
 * Renders nothing if no episode could be replayed (fail-soft).
 */

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import type { HistoricalScenarioRow, HistoricalScenarios } from "@/lib/queries";
import { cn } from "@/lib/utils";
import { tickerLabel } from "@/lib/crypto-assets";

function pct(v: number | null | undefined): string {
  if (v == null || Number.isNaN(v)) return "—";
  const s = v >= 0 ? "+" : "";
  return `${s}${(v * 100).toFixed(1)}%`;
}
function tone(v: number | null | undefined): string {
  if (v == null) return "";
  return v >= 0 ? "text-emerald-600 dark:text-emerald-400" : "text-red-600 dark:text-red-400";
}

export function HistoricalScenarios({
  data,
  loading,
}: {
  data: HistoricalScenarios | undefined;
  loading: boolean;
}) {
  const rows = data?.scenarios ?? [];
  if (!loading && !rows.some((s) => s.portfolio_return != null)) return null; // fail-soft

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">If history repeated</CardTitle>
        <CardDescription>
          What the holdings you own today would have done in past market falls, using
          their real prices. This is not what your account earned.
        </CardDescription>
      </CardHeader>
      <CardContent className="grid gap-3 p-4 sm:grid-cols-2">
        {loading && rows.length === 0 && (
          <>
            <Skeleton className="h-28" />
            <Skeleton className="h-28" />
          </>
        )}
        {rows.map((s) => (
          <Episode key={s.label} s={s} />
        ))}
        {!!data?.notes?.length && (
          <ul className="space-y-1 text-xs text-muted-foreground sm:col-span-2">
            {data.notes.map((note) => (
              <li key={note}>{note}</li>
            ))}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

/** "Not back yet" and "cannot tell" are different answers. */
function recovery(s: HistoricalScenarioRow): string {
  if (s.recovery_days != null) return `${s.recovery_days} trading days`;
  if (s.recovery_status === "did_not_fall") return "did not fall";
  if (s.recovery_status === "not_recovered") {
    return s.recovery_as_of ? `not recovered as of ${s.recovery_as_of}` : "not recovered";
  }
  return "cannot estimate";
}

function Episode({ s }: { s: HistoricalScenarioRow }) {
  const missing = s.missing ?? [];
  return (
    <div className="rounded-lg border border-border bg-muted/20 p-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-medium">{s.label}</span>
        <span className="text-[11px] text-muted-foreground">
          {s.start} → {s.end}
        </span>
      </div>
      <div className="mt-2 flex items-baseline gap-2">
        <span className={cn("font-mono text-2xl", tone(s.portfolio_return))}>
          {pct(s.portfolio_return)}
        </span>
        <span className="text-xs text-muted-foreground">
          {s.portfolio_return == null
            ? "not enough price history for this period"
            : "today's holdings"}
        </span>
      </div>
      <dl className="mt-2 space-y-0.5 text-xs text-muted-foreground">
        <Row label="S&P 500" value={pct(s.market_return)} />
        <Row label="Deepest drawdown" value={pct(s.max_drawdown)} />
        <Row label="Time to recover" value={recovery(s)} />
        {s.portfolio_return != null && missing.length > 0 && (
          <>
            <Row
              label="Share of your holdings included"
              value={s.coverage != null ? `${(s.coverage * 100).toFixed(0)}%` : "unknown"}
            />
            <Row label="Left out" value={missing.map(tickerLabel).join(", ")} />
          </>
        )}
      </dl>
      {s.recovery_note && (
        <p className="mt-2 text-xs text-muted-foreground">{s.recovery_note}</p>
      )}
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex justify-between gap-2">
      <dt>{label}</dt>
      <dd className="min-w-0 break-words text-right font-mono text-foreground">{value}</dd>
    </div>
  );
}
