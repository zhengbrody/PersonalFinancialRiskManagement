"use client";

/**
 * /score — the public scoring sandbox (synthetic returns, labelled as such).
 * Signed-in users score their own portfolio in the Analyze workspace, so they
 * are sent there.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { ScoreGauge, scoreBand } from "@/components/score-gauge";
import { ScoreDrivers } from "@/components/score-drivers";
import { ScoreConcentration } from "@/components/score-concentration";
import {
  ScoreHeroMeta,
  ScoreMetricsCard,
  isSyntheticDemo,
} from "@/components/score-metrics";
import { ImproveScore } from "@/components/improve-score";
import { PortfolioValueSummary } from "@/components/portfolio-value-summary";
import { DataConfidence } from "@/components/data-confidence";
import { ReasonCodes } from "@/components/score-change-report";
import { RegimeContextLine } from "@/components/regime-context";
import { track } from "@/lib/analytics";
import { ApiError, apiFetch } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { parseCents, scaleValue } from "@/lib/whatif";
import { scoreResponseSchema } from "@/lib/schemas";
import type { Holding, ScoreRequest, ScoreResponse } from "@/lib/schemas";

const COCKPIT_TABS = [
  { value: "overview", label: "Overview" },
  { value: "drivers", label: "Drivers" },
];

type HoldingRow = { ticker: string; market_value: string };

const DEFAULT_ROWS: HoldingRow[] = [
  { ticker: "SPY", market_value: "60000" },
  { ticker: "BND", market_value: "40000" },
];

export default function ScorePage() {
  const router = useRouter();
  const { user, configured } = useAuth();
  const signedIn = Boolean(configured && user);

  useEffect(() => {
    if (signedIn) router.replace("/analyze?view=overview");
  }, [signedIn, router]);

  if (signedIn) return <Skeleton className="h-64 w-full" />;
  return <ScoreSandbox />;
}

function ScoreSandbox() {
  const [rows, setRows] = useState<HoldingRow[]>(DEFAULT_ROWS);
  const [riskPref, setRiskPref] = useState(3);
  const [result, setResult] = useState<ScoreResponse | null>(null);
  const [error, setError] = useState<ApiError | null>(null);
  const [inputError, setInputError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  function updateRow(i: number, patch: Partial<HoldingRow>) {
    setRows((prev) => prev.map((r, idx) => (idx === i ? { ...r, ...patch } : r)));
  }

  function addRow() {
    setRows((prev) => [...prev, { ticker: "", market_value: "" }]);
  }

  function removeRow(i: number) {
    setRows((prev) => prev.filter((_, idx) => idx !== i));
  }

  async function onSubmit(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    setResult(null);

    // A blank or odd amount is asked about, never scored as $0.
    const holdings: Holding[] = [];
    let problem: string | null = null;
    for (const row of rows) {
      const ticker = row.ticker.trim().toUpperCase();
      if (!ticker) continue;
      const amount = parseCents(row.market_value, { allowZero: false });
      if (!amount.ok) problem ??= `${ticker}: ${amount.error}`;
      else holdings.push({ ticker, market_value: amount.cents / 100, asset_type: "public_security" });
    }
    if (!problem && holdings.length === 0) problem = "Enter at least one ticker and an amount.";
    setInputError(problem);
    if (problem) return;
    setLoading(true);

    const body: ScoreRequest = {
      holdings,
      risk_preference: riskPref,
    };

    try {
      const data = await apiFetch<ScoreResponse>("/api/v1/risk/score", {
        method: "POST",
        body,
        schema: scoreResponseSchema,
      });
      setResult(data);
    } catch (err) {
      setError(err instanceof ApiError ? err : new ApiError(0, "unknown", String(err)));
    } finally {
      setLoading(false);
    }
  }

  const whatIfForm = (
    <form onSubmit={onSubmit} className="space-y-4">
      <div className="space-y-2">
        {rows.map((row, i) => (
          <div key={i} className="flex gap-2">
            <Input
              aria-label="Ticker"
              placeholder="SPY"
              value={row.ticker}
              onChange={(e) => updateRow(i, { ticker: e.target.value })}
              className="font-mono"
            />
            <Input
              aria-label="Market value"
              type="number"
              inputMode="decimal"
              placeholder="60000"
              value={row.market_value}
              onChange={(e) => updateRow(i, { market_value: e.target.value })}
              className="font-mono"
            />
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="px-2 font-mono text-xs"
              onClick={() => updateRow(i, { market_value: scaleValue(row.market_value, 0.9) })}
              aria-label={`Trim ${row.ticker || "row"} 10%`}
            >
              −10%
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="px-2 font-mono text-xs"
              onClick={() => updateRow(i, { market_value: scaleValue(row.market_value, 1.1) })}
              aria-label={`Add ${row.ticker || "row"} 10%`}
            >
              +10%
            </Button>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => removeRow(i)}
              aria-label="Remove row"
            >
              ×
            </Button>
          </div>
        ))}
        <Button type="button" variant="outline" size="sm" onClick={addRow}>
          + add holding
        </Button>
      </div>

      <div className="flex items-center gap-3">
        <label htmlFor="risk-pref" className="text-sm text-muted-foreground">
          Risk preference (1–5)
        </label>
        <Input
          id="risk-pref"
          type="number"
          min={1}
          max={5}
          value={riskPref}
          onChange={(e) => setRiskPref(Number(e.target.value) || 3)}
          className="w-20 font-mono"
        />
      </div>

      {inputError && (
        <p role="alert" className="text-sm text-destructive">
          {inputError}
        </p>
      )}
      <Button type="submit" disabled={loading} className="w-full">
        {loading ? "Scoring…" : "Run score"}
      </Button>
    </form>
  );

  const resultArea = (
    <div className="space-y-4">
      {loading && <ResultSkeleton />}
      {error && !loading && <ErrorPanel error={error} />}
      {result && !loading && <ResultPanel result={result} />}
      {!loading && !error && !result && (
        <Card>
          <CardHeader>
            <CardTitle>No score yet</CardTitle>
            <CardDescription>
              Press Run score to see how scoring works. This sandbox uses made-up returns, so the
              result is an example, not a score for these tickers.
            </CardDescription>
          </CardHeader>
        </Card>
      )}
    </div>
  );

  return (
    <div className="space-y-8">
      <header className="space-y-1">
        <p className="text-xs font-medium uppercase tracking-widest text-primary">
          Portfolio Health Score
        </p>
        <h1 className="text-3xl font-semibold tracking-tight">
          Score any portfolio
        </h1>
        <p className="text-sm text-muted-foreground">
          Try the deterministic scoring workflow with illustrative synthetic returns. Sign in and
          save holdings for a live market-history analysis.
        </p>
      </header>

      <div className="grid gap-6 lg:grid-cols-[1fr_1.4fr]">
        <Card>
          <CardHeader>
            <CardTitle>Holdings</CardTitle>
            <CardDescription>Edit, then run.</CardDescription>
          </CardHeader>
          <CardContent>{whatIfForm}</CardContent>
        </Card>
        <div>{resultArea}</div>
      </div>
    </div>
  );
}

function ResultSkeleton() {
  return (
    <Card>
      <CardHeader>
        <Skeleton className="h-4 w-32" />
      </CardHeader>
      <CardContent className="space-y-3">
        <Skeleton className="h-16 w-40" />
        <div className="grid gap-3 sm:grid-cols-3">
          <Skeleton className="h-20" />
          <Skeleton className="h-20" />
          <Skeleton className="h-20" />
        </div>
        <Skeleton className="h-32" />
      </CardContent>
    </Card>
  );
}

function ErrorPanel({ error }: { error: ApiError }) {
  return (
    <Card className="border-destructive/50">
      <CardHeader>
        <CardTitle className="text-destructive">
          {error.code === "network_error"
            ? "We couldn't reach the scoring service"
            : "Something went wrong"}
        </CardTitle>
      </CardHeader>
      <CardContent>
        <p className="text-sm text-muted-foreground">
          {error.code === "network_error"
            ? "Check your connection and try again in a moment."
            : error.message}
        </p>
      </CardContent>
    </Card>
  );
}

function ResultPanel({ result }: { result: ScoreResponse }) {
  const [tab, setTab] = useState("overview");
  const band = scoreBand(result.overall_score);
  const syntheticDemo = isSyntheticDemo(result);

  return (
    <div className="space-y-4">
      {/* ── hero: score + gauge (deterministic, paints first) ───────── */}
      <Card>
        <CardHeader className="pb-2">
          <CardTitle>
            {syntheticDemo ? "Illustrative Portfolio Health Score" : "Portfolio Health Score"}
          </CardTitle>
          <CardDescription>
            {syntheticDemo
              ? "Synthetic return assumptions · workflow demonstration only"
              : "0–1000 · MindMarket Portfolio Health"}
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-5">
          {syntheticDemo && (
            <div className="rounded-md border border-warning/50 bg-warning/10 px-3 py-2 text-sm text-muted-foreground">
              <span className="font-medium text-warning">Illustrative sandbox:</span>{" "}
              this score uses seeded synthetic returns, not live history for the tickers you
              entered. It demonstrates the scoring workflow; sign in and save a portfolio for a
              market-history score.
            </div>
          )}
          <div className="flex items-baseline gap-3">
            <span
              data-testid="score-page-overall"
              className="font-mono text-6xl font-semibold tracking-tight text-primary"
            >
              {result.overall_score}
            </span>
            <span className="text-lg text-muted-foreground">/ 1000</span>
            <span className={`text-sm font-semibold uppercase tracking-wide ${band.text}`}>
              {band.label}
            </span>
          </div>
          <ScoreGauge score={result.overall_score} />
          <ScoreHeroMeta result={result} />
          <DataConfidence confidence={result.data_confidence} className="mt-1" />
          <RegimeContextLine />
        </CardContent>
      </Card>

      <Tabs
        items={COCKPIT_TABS}
        value={tab}
        onValueChange={(v) => {
          setTab(v);
          track("risk_tab_changed", { tab: v, source: "score" });
        }}
      />

      {tab === "overview" && (
        <div className="space-y-4">
          <ReasonCodes score={result} />
          <ScoreConcentration concentration={result.concentration} />
          <ImproveScore score={result} />
          <PortfolioValueSummary metrics={result.metrics} />
          <ScoreMetricsCard result={result} />
        </div>
      )}
      {tab === "drivers" && (
        <div className="space-y-4">
          <ScoreDrivers score={result} />
          <ImproveScore score={result} />
        </div>
      )}

      <p className="pt-1 text-sm">
        <Link href="/analyze?view=drivers" className="text-primary hover:underline">
          See the full Risk Report → factor exposures, per-holding VaR, stress &amp; liquidity
        </Link>
      </p>
    </div>
  );
}
