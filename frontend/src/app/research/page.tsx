"use client";

/**
 * Research one company: what it costs, how it screens on its own figures, and
 * everything behind that. One fetch feeds the page and nothing on it calls a
 * model unless the user clicks for it.
 */

import { Suspense, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Button } from "@/components/ui/button";
import { DataConfidence } from "@/components/data-confidence";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DetailSection } from "@/components/ui/detail-section";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { AnalystReportView } from "@/components/analyst-report";
import { EarningsComparison } from "@/components/earnings-comparison";
import { LearnHint } from "@/components/learn-hint";
import { PeersComparison } from "@/components/peers-comparison";
import { ReportExportButton } from "@/components/report-export-button";
import { ResearchCharts } from "@/components/research-charts";
import { ResearchCoverageList } from "@/components/research-coverage";
import { ResearchFinancials } from "@/components/research-financials";
import { ResearchTestDrawer } from "@/components/research-test-drawer";
import { ResearchThesis } from "@/components/research-thesis";
import { TickerNews } from "@/components/ticker-news";
import { ValuationDcf } from "@/components/valuation-dcf";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { day, pct, signedPct } from "@/lib/account-format";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { authHref } from "@/lib/auth-redirect";
import { useSessionState, writeSession } from "@/lib/use-session-state";
import { RESEARCH_LOADED_KEY } from "@/lib/copilot-page-context";
import { type CryptoAsset, cryptoAsset, cryptoLabel } from "@/lib/crypto-assets";
import { track } from "@/lib/analytics";
import {
  useResearchBundle,
  useResearchCoverage,
  type FactPack,
  type ResearchVerdict,
  type ResearchBundle,
} from "@/lib/queries";
import {
  earningsFact,
  financialsFact,
  momentumFact,
  newsFact,
  peersFact,
  pointsFact,
  sourcesFact,
  valuationFact,
} from "@/lib/research-facts";
import { money } from "@/lib/research-format";

export default function ResearchPage() {
  const router = useRouter();
  const { user, loading: authLoading, configured } = useAuth();

  useEffect(() => {
    if (!configured) return;
    if (!authLoading && !user) {
      router.replace(authHref("/login", "/research"));
    }
  }, [user, authLoading, configured, router]);

  if (!configured) return <ConfigureNotice />;
  if (authLoading || !user) return <PageSkeleton />;

  return (
    <div className="mx-auto flex max-w-4xl flex-col gap-6">
      <header className="space-y-2">
        <p className="text-xs font-medium uppercase tracking-widest text-primary">From idea to portfolio impact</p>
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">Research</h1>
        <p className="text-sm text-muted-foreground">
          See what a company&apos;s own figures say, then test how it would change your portfolio.
        </p>
      </header>

      {/* useSearchParams (inside the workbench) requires a Suspense boundary
          when the route is statically prerendered — same pattern as /copilot. */}
      <Suspense fallback={<PageSkeleton />}>
        <ResearchWorkbench />
      </Suspense>
    </div>
  );
}

function ResearchWorkbench() {
  // The search box stays plain useState (no need to persist every keystroke);
  // only the ACTIVE ticker is persisted to sessionStorage, so switching
  // screens/tabs and coming back restores the loaded company (the bundle reloads
  // from the React Query cache instantly) instead of an empty search box.
  const [symbol, setSymbol] = useState("");
  const [activeTicker, setActiveTicker] = useSessionState<string | null>(
    "mm:research:ticker",
    null,
  );
  // Research is company research. A coin pair (BTC-USD) has none, so it is
  // never fetched; a bare "BTC" is the fund and is researched as usual.
  const coin = cryptoAsset(activeTicker);
  const bundle = useResearchBundle(coin ? null : activeTicker);

  const b = bundle.data?.bundle;
  const fp = b?.fact_pack ?? undefined;

  // Tell Copilot which symbol is actually on screen. Recorded only once data
  // for it has arrived, so a symbol that failed to load is never sent as context.
  const loadedTicker = fp ? activeTicker : null;
  useEffect(() => {
    writeSession<string | null>(RESEARCH_LOADED_KEY, loadedTicker);
  }, [loadedTicker]);

  function run(raw: string) {
    const ticker = raw.trim().toUpperCase();
    if (!ticker) return;
    // Privacy: never send the ticker itself to analytics — searching a symbol
    // can reveal what the user holds.
    track("research_started");
    setActiveTicker(ticker);
  }

  // Honor a `?ticker=` deep-link (e.g. the Copilot "Research NVDA" action) —
  // REACTIVELY: a query change on the already-mounted page (Copilot navigating
  // to a second ticker, browser back/forward between two deep-links) must
  // update the loaded ticker too, not just the first mount. Guards:
  //   * seededParam dedupes per URL VALUE — the same param never re-fires;
  //   * norm === activeTicker skips run() — no duplicate bundle fetch;
  //   * an empty/absent param never clears the persisted ticker;
  //   * input is normalized (trim/uppercase) and length-bounded to match the
  //     backend's Path(max_length=20) — anything else flows through the same
  //     run() path and surfaces the normal "couldn't find data" state.
  const searchParams = useSearchParams();
  const seededParam = useRef<string | null>(null);
  useEffect(() => {
    const raw = searchParams.get("ticker");
    const norm = (raw ?? "").trim().toUpperCase();
    if (!norm || norm.length > 20) return;
    if (seededParam.current === norm) return; // this URL value was already honored
    seededParam.current = norm;
    if (norm === activeTicker) return; // already loaded
    run(norm);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [searchParams, activeTicker]);

  return (
    <div className="space-y-6">
      <form
        onSubmit={(e) => {
          e.preventDefault();
          run(symbol);
        }}
        className="flex gap-2"
      >
        <Input
          aria-label="Ticker symbol"
          placeholder="Search a ticker — e.g. AAPL, NVDA, SPY"
          value={symbol}
          onChange={(e) => setSymbol(e.target.value)}
          autoCapitalize="characters"
          className="uppercase"
        />
        <Button type="submit" disabled={bundle.isFetching || symbol.trim() === ""}>
          {bundle.isFetching ? "Loading…" : "Research"}
        </Button>
      </form>

      {bundle.isLoading && <FactPackSkeleton />}
      {bundle.isError && !bundle.isLoading && <ErrorCard error={bundle.error} />}

      {coin && <CoinNotice coin={coin} />}
      {b && fp && <ResearchReport key={fp.ticker} b={b} fp={fp} />}
      {b && !fp && (
        <Card>
          <CardContent className="py-6 text-sm text-muted-foreground">
            We couldn&apos;t find data for that ticker. Check the symbol and try again.
          </CardContent>
        </Card>
      )}

      {!activeTicker && <EmptyState />}
    </div>
  );
}

function ResearchReport({ b, fp }: { b: ResearchBundle; fp: FactPack }) {
  const { hasPortfolios } = usePortfolioContext();
  const [testOpen, setTestOpen] = useState(false);
  const coverage = useResearchCoverage(fp.ticker);
  return (
    <div className="space-y-6">
      <CompanyHeader fp={fp}>
        {hasPortfolios && (
          <Button
            type="button"
            onClick={() => {
              setTestOpen(true);
              track("research_test_started", {}); // value-free
            }}
          >
            Test {fp.ticker} in my portfolio
          </Button>
        )}
      </CompanyHeader>
      {/* No box of its own, so the spacing above does not push the panel down. */}
      <div className="contents">
        <ResearchTestDrawer ticker={fp.ticker} open={testOpen} onClose={() => setTestOpen(false)} />
      </div>

      {b.verdict && <HowItScreens verdict={b.verdict} />}
      <StandsOut fp={fp} verdict={b.verdict ?? null} />

      <div className="border-b border-border">
        <DetailSection title="Valuation" fact={valuationFact(b)}>
          <ValuationCard fp={fp} />
          <AnalystCard fp={fp} />
          <ValuationDcf ticker={fp.ticker} data={b.dcf ?? undefined} />
        </DetailSection>
        <DetailSection title="Financials" fact={financialsFact(b)}>
          <ResearchCharts financials={b.financials ?? undefined} />
          <div className="grid gap-5 lg:grid-cols-2">
            <ProfitabilityCard fp={fp} />
            <GrowthCard fp={fp} />
          </div>
          <ResearchFinancials ticker={fp.ticker} data={b.financials ?? undefined} />
        </DetailSection>
        <DetailSection title="Earnings" fact={earningsFact(b)}>
          <EarningsComparison ticker={fp.ticker} data={b.earnings ?? undefined} />
        </DetailSection>
        <DetailSection title="Peers" fact={peersFact(b)}>
          <PeersComparison ticker={fp.ticker} data={b.peers ?? undefined} />
        </DetailSection>
        <DetailSection title="Momentum and ownership" fact={momentumFact(b)}>
          <MomentumCard fp={fp} />
          <OwnershipCard fp={fp} />
        </DetailSection>
        <DetailSection title="News and filings" fact={newsFact(b)}>
          <TickerNews ticker={fp.ticker} data={b.news ?? undefined} />
        </DetailSection>
        {b.thesis && (
          <DetailSection title="Bull and bear points" fact={pointsFact(b)}>
            <ResearchThesis ticker={fp.ticker} initial={b.thesis} />
          </DetailSection>
        )}
        <DetailSection
          title="Sources and gaps"
          fact={
            coverage.data
              ? sourcesFact(coverage.data)
              : coverage.isLoading
                ? "checking…"
                : "could not be loaded"
          }
        >
          {/* The list below has every source and gap, so the block leaves them out. */}
          <DataConfidence
            confidence={
              coverage.data && { ...coverage.data.data_confidence, sources: [], missing: [] }
            }
          />
          <ResearchCoverageList ticker={fp.ticker} />
        </DetailSection>
        <DetailSection title="Report" fact="to read, print or save">
          <AnalystReportView ticker={fp.ticker} />
          <div className="space-y-2">
            <p className="text-sm text-muted-foreground">
              Or only how it screens and what stands out, on one page:
            </p>
            <ReportExportButton
              kind="ticker"
              payload={{ fact_pack: fp, verdict: b.verdict ?? null }}
              label="Open the one-page summary"
            />
          </div>
        </DetailSection>
      </div>

      <CopilotHandoff ticker={fp.ticker} />
    </div>
  );
}

/** Opens Copilot with a question filled in. Nothing is sent until the user does. */
function CopilotHandoff({ ticker }: { ticker: string }) {
  const questions = [
    `What are the key risks of holding ${ticker}?`,
    `How would ${ticker} affect my portfolio's risk?`,
    `Compare ${ticker} to its peers`,
  ];
  return (
    <section aria-labelledby="ask-copilot" className="space-y-3">
      <h2 id="ask-copilot" className="text-base font-semibold">
        Ask Copilot about {ticker}
      </h2>
      <div className="flex flex-wrap gap-2">
        {questions.map((q) => (
          <Link
            key={q}
            href={`/copilot?q=${encodeURIComponent(q)}`}
            onClick={() => track("copilot_handoff_clicked", { source: "research" })}
            className="inline-flex min-h-11 items-center rounded-full border border-border px-4 py-2 text-sm text-muted-foreground transition hover:bg-accent hover:text-accent-foreground"
          >
            {q}
          </Link>
        ))}
      </div>
      <LearnHint topic="stock-research" label="How to research a stock" className="ui-link" />
    </section>
  );
}

// ── the company ─────────────────────────────────────────────────────

const SOURCE_NAME: Record<string, string> = {
  fmp: "FMP",
  yfinance: "Yahoo Finance",
  "fmp+yfinance": "FMP and Yahoo Finance",
};

/** Who supplied one block of the facts, or null when nobody did. */
function sourceOf(fp: FactPack, block: string): string | null {
  const row = fp.data_quality.sources.find((s) => s.field === block);
  return (row && SOURCE_NAME[row.source]) ?? null;
}

function CompanyHeader({ fp, children }: { fp: FactPack; children: React.ReactNode }) {
  const line = [fp.sector, fp.industry].filter(Boolean).join(" · ");
  const read = fp.as_of ?? fp.cache?.fetched_at;
  return (
    <section className="space-y-4">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">
          {fp.name || fp.ticker} <span className="text-muted-foreground">({fp.ticker})</span>
        </h2>
        {line && <p className="text-sm text-muted-foreground">{line}</p>}
      </div>
      <dl className="grid grid-cols-2 gap-3 sm:grid-cols-3">
        <Stat label="Price" value={money(fp.price)} />
        <Stat label="Market value" value={money(fp.market_cap)} />
        <Stat label="Beta" value={num(fp.beta)} />
      </dl>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p className="text-xs text-muted-foreground">
          {read && `Read on ${day(read)}. `}
          {fp.cache?.stale && "This is an earlier copy: the latest could not be loaded."}
        </p>
        {children}
      </div>
    </section>
  );
}

// ── how it screens + what stands out ────────────────────────────────

const AREA: Record<string, string> = {
  valuation: "Valuation",
  growth: "Growth",
  quality: "Profitability",
  momentum: "Analyst targets",
  risk: "Risk checks",
};

function HowItScreens({ verdict }: { verdict: ResearchVerdict }) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <h2 className="text-xl font-semibold tracking-tight">How it screens</h2>
          <span
            className={`rounded-md px-3 py-1 text-sm font-semibold ${ratingTone(verdict.rating).badge}`}
          >
            {verdict.rating}
          </span>
        </div>
      </CardHeader>
      <CardContent className="space-y-5">
        <p className="text-base leading-relaxed">{verdict.summary}</p>
        <div className="space-y-3">
          {verdict.dimensions.map((d) => (
            <Area key={d.name} label={AREA[d.name] ?? d.name} score={d.score} note={d.note} />
          ))}
        </div>
        <p className="text-xs text-muted-foreground">
          The figures only, not investment advice. Higher is better in every area.
        </p>
      </CardContent>
    </Card>
  );
}

function Area({
  label,
  score,
  note,
}: {
  label: string;
  score: number | null;
  note?: string | null;
}) {
  return (
    <div>
      <div className="flex items-center justify-between gap-3 text-sm">
        <span className="font-medium">{label}</span>
        {score === null ? (
          <span className="text-muted-foreground">No data</span>
        ) : (
          <span className={scoreTone(score).text}>{score}/100</span>
        )}
      </div>
      {score !== null && (
        <div
          role="meter"
          aria-label={label}
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={score}
          className="mt-1 h-2 w-full overflow-hidden rounded-full bg-muted"
        >
          <div className={`h-full rounded-full ${scoreTone(score).bar}`} style={{ width: `${score}%` }} />
        </div>
      )}
      {note && <p className="mt-1 text-xs text-muted-foreground">{note}</p>}
    </div>
  );
}

function StandsOut({ fp, verdict }: { fp: FactPack; verdict: ResearchVerdict | null }) {
  const areas = verdict?.dimensions ?? [];
  const judged = areas.some((d) => d.name !== "risk" && d.score !== null);
  const checked = areas.some((d) => d.name === "risk" && d.score !== null);
  return (
    <Card>
      <CardHeader className="pb-3">
        <h2 className="text-base font-semibold">What stands out</h2>
      </CardHeader>
      <CardContent className="grid gap-5 sm:grid-cols-2">
        <Points
          title="Strengths"
          items={fp.drivers}
          empty={judged ? "Nothing stands out." : "There is not enough data to judge this."}
          dot="bg-emerald-500"
        />
        <Points
          title="Warnings"
          items={fp.risk_flags}
          empty={
            checked
              ? "None of our checks raised a warning."
              : "There is not enough data to judge the risks."
          }
          dot="bg-amber-500"
        />
      </CardContent>
    </Card>
  );
}

function Points({
  title,
  items,
  empty,
  dot,
}: {
  title: string;
  items: string[];
  empty: string;
  dot: string;
}) {
  return (
    <div>
      <h3 className="text-sm font-semibold">{title}</h3>
      {items.length === 0 ? (
        <p className="mt-1 text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul className="mt-1 space-y-1 text-sm">
          {items.map((it) => (
            <li key={it} className="flex gap-2">
              <span aria-hidden className={`mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
              <span>{it}</span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

// ── the cards inside the sections ────────────────────────────────────

function MomentumCard({ fp }: { fp: FactPack }) {
  const m = fp.momentum;
  if (!m || (m.rsi_14 == null && m.sma_50 == null && m.fifty_two_week_high == null)) {
    return <p className="text-sm text-muted-foreground">There is no price history to read.</p>;
  }
  return (
    <FactCard
      title="Price momentum"
      source={sourceOf(fp, "momentum")}
      note="Where the price stands against its own past. Not a signal to buy or sell."
      tag={m.trend ?? null}
      tone={m.trend === "uptrend" ? "good" : m.trend === "downtrend" ? "bad" : null}
    >
      <Stat label="RSI, 14 days" value={num(m.rsi_14)} />
      <Stat label="Against 50-day average" value={signedPct(m.price_vs_sma50_pct)} />
      <Stat label="Against 200-day average" value={signedPct(m.price_vs_sma200_pct)} />
      <Stat label="From 52-week high" value={signedPct(m.pct_from_52w_high)} />
      <Stat label="From 52-week low" value={signedPct(m.pct_off_52w_low)} />
      <Stat label="52-week low" value={money(m.fifty_two_week_low)} />
      <Stat label="52-week high" value={money(m.fifty_two_week_high)} />
      <Stat label="Volatility, 20 days" value={pct(m.realized_vol_20d)} />
      <Stat label="Volatility, 60 days" value={pct(m.realized_vol_60d)} />
    </FactCard>
  );
}

function OwnershipCard({ fp }: { fp: FactPack }) {
  const held = fp.ownership?.institutional_pct;
  const ins = fp.insider;
  const traded = (ins?.buys_90d ?? 0) + (ins?.sells_90d ?? 0) > 0;
  if (held == null && !traded) {
    return <p className="text-sm text-muted-foreground">There are no ownership figures.</p>;
  }
  return (
    <FactCard
      title="Who owns it"
      source={sourceOf(fp, held != null ? "ownership" : "insider")}
      note={traded ? undefined : "We have no insider trades for the last 90 days."}
      tag={ins?.signal ? `insiders ${ins.signal}` : null}
      tone={ins?.signal === "net buying" ? "good" : ins?.signal === "net selling" ? "warn" : null}
    >
      <Stat label="Held by institutions" value={pct(held)} />
      {traded && (
        <>
          <Stat label="Insider buys, 90 days" value={num(ins?.buys_90d)} />
          <Stat label="Insider sells, 90 days" value={num(ins?.sells_90d)} />
          <Stat label="Net shares, 90 days" value={num(ins?.net_shares_90d)} />
        </>
      )}
    </FactCard>
  );
}

const BAND: Record<string, { text: string; tone: Tone }> = {
  cheap: { text: "below its peers", tone: "good" },
  "in-line": { text: "in line with its peers", tone: null },
  rich: { text: "above its peers", tone: "warn" },
};

function ValuationCard({ fp }: { fp: FactPack }) {
  const v = fp.valuation;
  const band = v.band ? BAND[v.band] : undefined;
  return (
    <FactCard
      title="What you pay for"
      source={sourceOf(fp, "fundamentals")}
      tag={band?.text ?? null}
      tone={band?.tone ?? null}
    >
      <Stat label="P/E" value={num(v.pe)} />
      <Stat label="Forward P/E" value={num(v.forward_pe)} />
      <Stat label="Median P/E of peers" value={num(v.peer_median_pe)} />
      <Stat label="P/S" value={num(v.ps)} />
      <Stat label="P/B" value={num(v.pb)} />
      <Stat label="EV/EBITDA" value={num(v.ev_ebitda)} />
      <Stat label="Free cash flow yield" value={pct(v.fcf_yield)} />
      <Stat label="Dividend yield" value={pct(v.dividend_yield)} />
    </FactCard>
  );
}

function ProfitabilityCard({ fp }: { fp: FactPack }) {
  const q = fp.quality;
  return (
    <FactCard title="Profit and debt" source={sourceOf(fp, "fundamentals")}>
      <Stat label="Gross margin" value={pct(q.gross_margin)} />
      <Stat label="Operating margin" value={pct(q.operating_margin)} />
      <Stat label="Net margin" value={pct(q.net_margin)} />
      <Stat label="Return on equity" value={pct(q.roe)} />
      <Stat label="Return on assets" value={pct(q.roa)} />
      <Stat label="Return on capital" value={pct(q.roic)} />
      <Stat label="Current ratio" value={num(q.current_ratio)} />
      <Stat label="Debt to equity" value={num(q.debt_to_equity)} />
      <Stat label="Interest coverage" value={num(q.interest_coverage)} />
    </FactCard>
  );
}

function GrowthCard({ fp }: { fp: FactPack }) {
  const g = fp.growth;
  return (
    <FactCard
      title="Growth a year"
      source={sourceOf(fp, "growth")}
      note={g.periods ? `On average, over ${g.periods} reported years.` : undefined}
    >
      <Stat label="Revenue" value={signedPct(g.revenue_cagr)} />
      <Stat label="EPS" value={signedPct(g.eps_cagr)} />
      <Stat label="Free cash flow" value={signedPct(g.fcf_cagr)} />
    </FactCard>
  );
}

function AnalystCard({ fp }: { fp: FactPack }) {
  const a = fp.analyst;
  const hasTargets =
    a.target_low != null || a.target_consensus != null || a.target_high != null;
  if (!a.rating && !hasTargets && a.num_analysts == null) return null;

  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="text-base">What analysts say</CardTitle>
        {sourceOf(fp, "analyst") && (
          <CardDescription>From {sourceOf(fp, "analyst")}</CardDescription>
        )}
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
          {a.rating && (
            <span className={`rounded-md px-3 py-1 font-semibold ${ratingTone(a.rating).badge}`}>
              {humanizeRating(a.rating)}
            </span>
          )}
          {a.num_analysts != null && (
            <span className="text-muted-foreground">{num(a.num_analysts)} analysts</span>
          )}
          {a.implied_upside_pct != null && (
            <span className="text-muted-foreground">
              Average target {signedPct(a.implied_upside_pct)} from the price
            </span>
          )}
        </div>
        {hasTargets && (
          <PriceTargetBar
            low={a.target_low}
            mean={a.target_consensus}
            high={a.target_high}
            current={fp.price}
          />
        )}
      </CardContent>
    </Card>
  );
}

function PriceTargetBar({
  low,
  mean,
  high,
  current,
}: {
  low: number | null | undefined;
  mean: number | null | undefined;
  high: number | null | undefined;
  current: number | null | undefined;
}) {
  if (low == null || high == null || high <= low) {
    return (
      <div className="flex gap-5 text-sm">
        {low != null && (
          <span className="text-muted-foreground">
            Low <span className="font-medium text-foreground">{money(low)}</span>
          </span>
        )}
        {mean != null && (
          <span className="text-muted-foreground">
            Avg <span className="font-medium text-foreground">{money(mean)}</span>
          </span>
        )}
        {high != null && (
          <span className="text-muted-foreground">
            High <span className="font-medium text-foreground">{money(high)}</span>
          </span>
        )}
      </div>
    );
  }
  const span = high - low;
  const posPct = (val: number) =>
    Math.max(0, Math.min(100, ((val - low) / span) * 100));
  return (
    <div>
      <div className="relative h-2 w-full rounded-full bg-gradient-to-r from-red-500/30 via-amber-500/30 to-emerald-500/40">
        {current != null && (
          <div
            className="absolute top-1/2 h-4 w-0.5 -translate-y-1/2 bg-foreground"
            style={{ left: `${posPct(current)}%` }}
            title={`Current ${money(current)}`}
          />
        )}
      </div>
      <div className="mt-2 flex justify-between text-xs">
        <span className="text-muted-foreground">
          Low <span className="font-medium text-foreground">{money(low)}</span>
        </span>
        {mean != null && (
          <span className="text-muted-foreground">
            Avg <span className="font-medium text-foreground">{money(mean)}</span>
          </span>
        )}
        <span className="text-muted-foreground">
          High <span className="font-medium text-foreground">{money(high)}</span>
        </span>
      </div>
    </div>
  );
}

// ── shared building blocks ──────────────────────────────────────────

type Tone = "good" | "warn" | "bad" | null;

const TAG_TONE = {
  good: "bg-emerald-500/15 text-emerald-700 dark:text-emerald-300",
  warn: "bg-amber-500/15 text-amber-700 dark:text-amber-300",
  bad: "bg-red-500/15 text-red-700 dark:text-red-300",
  plain: "bg-muted text-muted-foreground",
};

/** A titled grid of figures that share one source. */
function FactCard({
  title,
  source,
  note,
  tag,
  tone = null,
  children,
}: {
  title: string;
  source: string | null;
  note?: string;
  tag?: string | null;
  tone?: Tone;
  children: React.ReactNode;
}) {
  return (
    <Card>
      <CardHeader className="pb-3">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <CardTitle className="text-base">{title}</CardTitle>
          {tag && (
            <span
              className={`rounded-md px-2.5 py-1 text-xs font-semibold first-letter:uppercase ${TAG_TONE[tone ?? "plain"]}`}
            >
              {tag}
            </span>
          )}
        </div>
        {(source || note) && (
          <CardDescription>
            {[source && `From ${source}.`, note].filter(Boolean).join(" ")}
          </CardDescription>
        )}
      </CardHeader>
      <CardContent>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-3 sm:grid-cols-3">{children}</dl>
      </CardContent>
    </Card>
  );
}

function Stat({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 font-medium tabular-nums">{value}</dd>
    </div>
  );
}

// ── states ──────────────────────────────────────────────────────────

/** A coin has no company figures, so there is nothing to research or test here. */
function CoinNotice({ coin }: { coin: CryptoAsset }) {
  return (
    <Card>
      <CardContent className="space-y-2 py-6 text-sm text-muted-foreground">
        <p>
          {cryptoLabel(coin)} is a coin, and Research covers companies and funds. Your coins are
          valued and included in risk on Holdings and Analyze.
        </p>
        <Link href="/portfolios" className="ui-link inline-flex min-h-11 items-center">
          Go to Holdings
        </Link>
      </CardContent>
    </Card>
  );
}

function EmptyState() {
  return (
    <Card>
      <CardContent className="py-10 text-center">
        <p className="text-sm text-muted-foreground">
          Search a ticker above to see its price, how it screens on its own
          figures, and what is behind them.
        </p>
      </CardContent>
    </Card>
  );
}

function FactPackSkeleton() {
  return (
    <div className="space-y-4">
      <Skeleton className="h-32 w-full" />
      <Skeleton className="h-48 w-full" />
      <Skeleton className="h-48 w-full" />
    </div>
  );
}

function ErrorCard({ error }: { error: Error }) {
  const msg =
    error instanceof ApiError && error.code === "unprocessable_entity"
      ? "We couldn't find data for that ticker. Check the symbol and try again."
      : error.message || "Something went wrong. Try again.";
  return (
    <Card>
      <CardContent className="py-6 text-sm text-muted-foreground">{msg}</CardContent>
    </Card>
  );
}

function ConfigureNotice() {
  return (
    <Card className="mx-auto max-w-2xl">
      <CardHeader>
        <CardTitle>Sign in to research a stock</CardTitle>
        <CardDescription>Sign in to save research to your account.</CardDescription>
      </CardHeader>
      <CardContent className="text-sm">
        <Link href="/score">
          <Button variant="outline">Try the demo score</Button>
        </Link>
      </CardContent>
    </Card>
  );
}

function PageSkeleton() {
  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <Skeleton className="h-8 w-56" />
      <Skeleton className="h-12 w-full" />
      <Skeleton className="h-64 w-full" />
    </div>
  );
}

// ── format helpers ──────────────────────────────────────────────────

function num(v: number | null | undefined): string {
  if (v == null || !Number.isFinite(v)) return "—";
  const abs = Math.abs(v);
  if (abs !== 0 && abs < 0.01) return v.toFixed(4);
  return v.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function ratingTone(rating: string): { badge: string } {
  const r = rating.toUpperCase().replace(/\s+/g, "_");
  if (r === "INSUFFICIENT_DATA") return { badge: "bg-muted text-muted-foreground" };
  // Our own screen runs from Strong to Very Weak. The BUY/SELL words are only
  // for the analyst card, which repeats what Wall Street published.
  if (r === "STRONG" || r === "FAVORABLE" || r === "STRONG_BUY" || r === "BUY")
    return { badge: "bg-emerald-500/15 text-emerald-600 dark:text-emerald-400" };
  if (
    r === "WEAK" ||
    r === "VERY_WEAK" ||
    r === "STRONG_SELL" ||
    r === "SELL" ||
    r === "REDUCE" ||
    r === "AVOID"
  )
    return { badge: "bg-red-500/15 text-red-600 dark:text-red-400" };
  return { badge: "bg-amber-500/15 text-amber-600 dark:text-amber-400" };
}

function scoreTone(score: number): { bar: string; text: string } {
  if (score >= 67)
    return { bar: "bg-emerald-500", text: "text-emerald-600 dark:text-emerald-400" };
  if (score >= 40)
    return { bar: "bg-amber-500", text: "text-amber-600 dark:text-amber-400" };
  return { bar: "bg-red-500", text: "text-red-600 dark:text-red-400" };
}

function humanizeRating(rating: string): string {
  return rating
    .replace(/_/g, " ")
    .toLowerCase()
    .replace(/\b\w/g, (c) => c.toUpperCase());
}
