"use client";

/**
 * Presentational pieces of the Health Score, shared by the public /score
 * sandbox and the signed-in Analyze workspace: the financing/cash badges under
 * the headline number, and the table of figures behind it. Pure display of the
 * score response; nothing is computed here.
 */

import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { DataProvenance } from "@/components/data-provenance";
import type { ScoreResponse } from "@/lib/schemas";
import { tickerLabel } from "@/lib/crypto-assets";

/** A score computed from seeded synthetic returns rather than market history. */
export function isSyntheticDemo(result: ScoreResponse): boolean {
  return (
    result.analysis_mode === "synthetic_demo" ||
    result.metrics.data_quality_notes.some((note) => note.toLowerCase().includes("synthes"))
  );
}

/** Margin (hidden risk) and cash badges for under the headline score. Renders
 * nothing for an unlevered, cash-light book. */
export function ScoreHeroMeta({ result }: { result: ScoreResponse }) {
  const metrics = result.metrics;
  const financing = result.financing_resilience;
  const lev = typeof metrics.leverage === "number" ? metrics.leverage : 1;
  const cashW = typeof metrics.cash_weight === "number" ? metrics.cash_weight : 0;
  const levered = lev > 1.0001;
  const cash = cashW > 0.05;
  if (!levered && !cash) return null;
  return (
    <div className="flex flex-wrap items-center gap-2 text-xs">
      {levered && (
        <span className="rounded-full border border-amber-500/40 bg-amber-500/10 px-2 py-0.5 font-medium text-amber-700 dark:text-amber-300">
          {lev.toFixed(2)}× gross financing
        </span>
      )}
      {financing?.margin_coverage_ratio != null && financing.margin_loan > 0 && (
        <span className="rounded-full border border-emerald-500/40 bg-emerald-500/10 px-2 py-0.5 font-medium text-emerald-700 dark:text-emerald-300">
          {(financing.margin_coverage_ratio * 100).toFixed(0)}% margin covered by cash-like assets
        </span>
      )}
      {financing?.post_offset_risk_leverage != null && financing.margin_loan > 0 && (
        <span className="rounded-full border border-border bg-muted/50 px-2 py-0.5 text-muted-foreground">
          {financing.post_offset_risk_leverage.toFixed(2)}× post-offset risk leverage
        </span>
      )}
      {cash && (
        <span className="rounded-full border border-border bg-muted/50 px-2 py-0.5 text-muted-foreground">
          {(cashW * 100).toFixed(0)}% cash
        </span>
      )}
    </div>
  );
}

export function ScoreMetricsCard({ result }: { result: ScoreResponse }) {
  const syntheticDemo = isSyntheticDemo(result);
  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Metrics</CardTitle>
        <CardDescription>The figures behind the score</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid grid-cols-2 gap-x-6 gap-y-1 text-sm md:grid-cols-3">
          <MetricRow label="Today's mix, average past return (yearly)" value={fmtPct(result.metrics.annual_return)} />
          <MetricRow label="Annual vol" value={fmtPct(result.metrics.annual_volatility)} />
          <MetricRow
            label="Sharpe (asset-mix quality)"
            value={fmtNum(result.metrics.sharpe_ratio, 2)}
          />
          <MetricRow label="Max DD" value={fmtPct(result.metrics.max_drawdown)} />
          <MetricRow
            label="Drawdown now"
            value={drawdownNowLabel(
              result.metrics.current_drawdown,
              result.metrics.max_drawdown,
            )}
          />
          <MetricRow label="VaR 95 (daily)" value={fmtPct(result.metrics.var_95_daily)} />
          <MetricRow label="CVaR 95 (daily)" value={fmtPct(result.metrics.cvar_95_daily)} />
          <MetricRow label="Gross value" value={fmtUSD(result.metrics.total_value)} />
          <MetricRow
            label="Net equity"
            value={fmtUSD(result.metrics.net_equity ?? result.metrics.total_value)}
          />
          <MetricRow
            label="Today, % of net equity"
            value={fmtMoneyPct(result.metrics.daily_pnl, result.metrics.daily_return)}
          />
          <MetricRow
            label="Total return"
            value={fmtMoneyPct(result.metrics.total_pnl, result.metrics.total_return)}
          />
          <MetricRow label="Observations" value={String(result.metrics.observations ?? "—")} />
        </div>

        <MarketBeta beta={result.metrics.beta_to_benchmark} />

        <MarginImpact result={result} />

        {result.metrics.data_quality_notes.length > 0 && (
          <div className="rounded-md border border-warning/40 bg-warning/10 p-3 text-xs text-muted-foreground">
            <div className="font-medium text-warning">Data quality notes</div>
            <ul className="mt-1 list-disc space-y-0.5 pl-5">
              {result.metrics.data_quality_notes.map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          </div>
        )}

        <DataProvenance
          source={
            syntheticDemo
              ? "Illustrative synthetic returns — not live market history"
              : "Computed from market-price history"
          }
          observations={result.metrics.observations}
          coverage={result.metrics.data_coverage}
          priceProvenance={result.price_provenance}
          scoreVersion={result.score_version}
        />
      </CardContent>
    </Card>
  );
}

/** Beta stands apart from the grid above: it does not count towards the score. */
function MarketBeta({ beta }: { beta: number | null | undefined }) {
  const known = typeof beta === "number" && Number.isFinite(beta);
  return (
    <div className="rounded-md border border-border bg-muted/20 p-3 text-xs">
      <div className="flex items-baseline justify-between gap-3">
        <span className="font-medium">Beta to the S&amp;P 500 (SPY)</span>
        <span className="font-mono text-sm">{known ? beta.toFixed(2) : "Not available"}</span>
      </div>
      <p className="mt-1 text-muted-foreground">
        {known
          ? `When the market moved 1%, your account moved about ${beta.toFixed(2)}%, with any loan and cash but without options.`
          : "We could not measure how closely your account follows the market."}{" "}
        It is shown for context and does not change your score.
      </p>
    </div>
  );
}

/**
 * Margin & cash impact — shown only for a leveraged book. Keeps the borrow
 * drag visible (transparency) so the leverage-invariant asset-mix Sharpe above
 * isn't mistaken for "no leverage risk".
 */
function MarginImpact({ result }: { result: ScoreResponse }) {
  const metrics = result.metrics;
  const financing = result.financing_resilience;
  const lev = metrics.leverage ?? 1;
  if (!lev || lev <= 1.0001) return null;
  return (
    <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3 text-xs">
      <div className="font-medium text-amber-600 dark:text-amber-400">
        Financing &amp; liquidity
      </div>
      <div className="mt-1 grid grid-cols-2 gap-x-6 gap-y-1 text-muted-foreground sm:grid-cols-3">
        <MetricRow label="Gross financing leverage" value={`${lev.toFixed(2)}×`} />
        <MetricRow
          label="Cash-like margin coverage"
          value={financing?.margin_coverage_ratio == null ? "—" : `${(financing.margin_coverage_ratio * 100).toFixed(0)}%`}
        />
        <MetricRow label="Residual margin" value={financing ? fmtUSD(financing.residual_margin) : "—"} />
        <MetricRow
          label="Post-offset risk leverage"
          value={financing?.post_offset_risk_leverage == null ? "—" : `${financing.post_offset_risk_leverage.toFixed(2)}×`}
        />
        <MetricRow label="Cash equivalents" value={financing ? fmtUSD(financing.cash_equivalent_value) : "—"} />
        <MetricRow label="Modeled borrow drag / yr" value={fmtPct(-(metrics.margin_cost_annual ?? 0))} />
        <MetricRow label="Today's mix, before borrowing" value={fmtPct(metrics.gross_annual_return)} />
        <MetricRow label="Today's mix, after borrowing" value={fmtPct(metrics.annual_return)} />
      </div>
      <p className="mt-1.5 text-muted-foreground">
        Cash-like holdings can offset a loan without selling risk assets, but they remain market
        securities in the score. Coverage uses current value before tax, spread and settlement;
        it is not a broker maintenance guarantee. Borrow drag uses the model rate, not your live
        broker APR.
      </p>
      {financing && financing.cash_equivalents.length > 0 && (
        <p className="mt-1 text-muted-foreground">
          {/* Say WHO classified each holding. An auto-matched Treasury fund and a
              holding the user marked cash-like themselves must not read alike. */}
          Classified cash-like:{" "}
          {financing.cash_equivalents
            .map(
              (h) =>
                `${tickerLabel(h.ticker)} (${
                  h.classification_source === "explicit" ? "you classified" : "auto"
                })`,
            )
            .join(", ")}
          .
          {financing.cash_equivalents.some((h) => h.classification_source === "explicit") && (
            <> Holdings you classified yourself are taken at your word, not verified.</>
          )}
        </p>
      )}
    </div>
  );
}

function MetricRow({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-wrap justify-between gap-x-3 border-b border-border/40 py-1">
      <span className="text-muted-foreground">{label}</span>
      <span className="font-mono">{value}</span>
    </div>
  );
}

function fmtPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${(v * 100).toFixed(2)}%`;
}

/** "Drawdown now" — distinguishes a stale (recovered) worst drawdown from one
 * the book is currently sitting in. At/near a fresh high we say "recovered". */
function drawdownNowLabel(
  current: number | null | undefined,
  max: number | null | undefined,
): string {
  if (current === null || current === undefined || Number.isNaN(current)) return "—";
  if (current < 0.01 && (max ?? 0) > 0.05) return "≈ at high";
  return fmtPct(current);
}

function fmtNum(v: number | null | undefined, dp = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toFixed(dp);
}

function fmtUSD(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `$${v.toLocaleString(undefined, { maximumFractionDigits: 0 })}`;
}

function fmtSignedUSD(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${v < 0 ? "-" : ""}$${Math.abs(v).toLocaleString(undefined, {
    maximumFractionDigits: 0,
  })}`;
}

function fmtSignedPct(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const sign = v > 0 ? "+" : "";
  return `${sign}${(v * 100).toFixed(2)}%`;
}

function fmtMoneyPct(
  money: number | null | undefined,
  pct: number | null | undefined,
): string {
  const a = fmtSignedUSD(money);
  const b = fmtSignedPct(pct);
  if (a === "—" && b === "—") return "—";
  if (b === "—") return a;
  if (a === "—") return b;
  return `${a} (${b})`;
}
