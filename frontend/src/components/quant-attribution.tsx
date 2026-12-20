"use client";

/**
 * Today's holdings against the S&P 500, in Analyze > History. Runs on request
 * (heavy compute) and uses no model and no credits.
 */

import { useEffect } from "react";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { HorizontalBarChart, type BarDatum } from "@/components/ui/bar-chart";
import { DataTable, type Column } from "@/components/ui/data-table";
import { TickerBadge } from "@/components/ui/ticker-badge";
import { DataProvenance } from "@/components/data-provenance";
import { day, pct, signedPct } from "@/lib/account-format";
import { ApiError } from "@/lib/api";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { useAttribution, type Attribution, type HoldingAgainstBenchmark } from "@/lib/queries";

const points = (v: number | null | undefined) => signedPct(v).replace("%", "");
function num(v: number | null | undefined, digits = 2): string {
  if (v == null || Number.isNaN(v)) return "—";
  return v.toFixed(digits);
}

export function QuantAttribution() {
  const attr = useAttribution();
  const err = attr.error as ApiError | null;
  // On-demand result belongs to the active book — clear it on a switch.
  const { activePortfolioId } = usePortfolioContext();
  useEffect(() => {
    attr.reset();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [activePortfolioId]);

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-sm text-muted-foreground">
          Which of today&apos;s holdings kept up with the S&amp;P 500, and what
          the mix moves with.
        </p>
        <Button size="sm" disabled={attr.isPending} onClick={() => attr.mutate()}>
          {attr.isPending ? "Computing…" : attr.data ? "Re-run" : "Run attribution"}
        </Button>
      </div>

      {attr.isPending && <Skeleton className="h-64" />}
      {err && <AttributionError error={err} />}
      {!attr.isPending && attr.data && <AttributionResult data={attr.data} />}
      {!attr.isPending && !attr.data && !err && (
        <Card>
          <CardContent className="py-6 text-sm text-muted-foreground">
            Nothing has run yet.
          </CardContent>
        </Card>
      )}
    </div>
  );
}

function AttributionResult({ data }: { data: Attribution }) {
  return (
    <div className="space-y-4">
      {data.notes.length > 0 && (
        <ul className="space-y-1 text-sm text-muted-foreground">
          {data.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
      <AgainstTheMarket data={data} />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Kpi label="Against it, per year" value={`${points(data.active_return_annual)} pts`} />
        <Kpi label="Tracking error" value={pct(data.tracking_error, 2)} />
        <Kpi label="Information ratio" value={num(data.information_ratio)} />
        <Kpi label="Days ahead of it" value={pct(data.hit_ratio, 0)} />
      </div>

      {data.factor && (
        <Card>
          <CardHeader className="pb-2">
            <CardTitle className="text-base">Factor exposure</CardTitle>
            <CardDescription>
              How your portfolio loads on the big market factors (regression
              betas). Alpha {pct(data.factor.alpha, 2)} · R² {num(data.factor.r_squared)}.
            </CardDescription>
          </CardHeader>
          <CardContent className="p-4">
            <HorizontalBarChart
              data={factorBars(data)}
              valueFormatter={(v) => v.toFixed(2)}
              ariaLabel="Factor betas"
            />
          </CardContent>
        </Card>
      )}
      <DataProvenance
        asOf={data.as_of}
        source="Daily closing prices"
        observations={data.observations}
      />
    </div>
  );
}

const COLUMNS: Column<HoldingAgainstBenchmark>[] = [
  { key: "ticker", header: "Holding", render: (r) => <TickerBadge ticker={r.ticker} />, sortValue: (r) => r.ticker },
  { key: "weight", header: "Share", align: "right", render: (r) => pct(r.weight, 0), sortValue: (r) => r.weight },
  { key: "return", header: "Its return", align: "right", render: (r) => signedPct(r.period_return), sortValue: (r) => r.period_return ?? -Infinity },
  { key: "ahead", header: "Points added", align: "right", render: (r) => points(r.ahead), sortValue: (r) => r.ahead ?? -Infinity },
];

function AgainstTheMarket({ data }: { data: Attribution }) {
  const { portfolio_return: mix, benchmark_return: market } = data;
  if (mix == null || market == null || data.holdings.length === 0) return null;
  const gap = Math.round((mix - market) * 1000) / 10;
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">
          {gap === 0
            ? "Level with the S&P 500"
            : `${Math.abs(gap).toFixed(1)} points ${gap > 0 ? "ahead of" : "behind"} the S&P 500`}
        </CardTitle>
        <CardDescription>
          Today&apos;s holdings {signedPct(mix)}, the S&amp;P 500 {signedPct(market)}
          {data.start_date && data.as_of && `, from ${day(data.start_date)} to ${day(data.as_of)}`}. Cash
          is not counted, and this is not your account&apos;s own return.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2 p-4">
        <DataTable rows={data.holdings} columns={COLUMNS} rowKey={(r) => r.ticker} initialSort={{ key: "ahead", dir: "desc" }} minWidth={300} />
        <p className="text-xs text-muted-foreground">
          Points added is a holding&apos;s share times how far its return was from the S&amp;P 500&apos;s.
          They add up to the whole gap.
        </p>
      </CardContent>
    </Card>
  );
}

function factorBars(data: Attribution): BarDatum[] {
  return Object.entries(data.factor?.factor_betas ?? {})
    .filter(([, b]) => b != null)
    .map(([factor, b]) => ({
      label: factor,
      value: Math.round((b as number) * 1000) / 1000,
      color: (b as number) >= 0 ? "hsl(var(--primary))" : "hsl(var(--muted-foreground))",
    }));
}

function Kpi({ label, value }: { label: string; value: string }) {
  return (
    <Card>
      <CardContent className="space-y-1 p-4">
        <p className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</p>
        <p className="font-mono text-2xl">{value}</p>
      </CardContent>
    </Card>
  );
}

function AttributionError({ error }: { error: ApiError }) {
  const msg =
    error.code === "no_active_portfolio"
      ? "Create a portfolio (2+ holdings) to attribute performance."
      : error.code === "unprocessable"
        ? error.message
        : "Couldn't compute attribution — try again shortly.";
  return (
    <Card className="border-destructive/40">
      <CardContent className="py-4 text-sm">{msg}</CardContent>
    </Card>
  );
}
