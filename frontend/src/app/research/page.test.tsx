/**
 * `/research`: one bundle fetch feeds the whole page, and nothing on it calls a
 * model. The heavy data sections are reused components with their own tests, so
 * they are stubbed here.
 */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

const replaceMock = vi.fn();
// Controllable ?ticker= param — tests swap the holder value and rerender to
// simulate an in-place query change / browser back/forward (Next re-renders
// with a fresh useSearchParams() object on navigation).
const { searchParamsHolder } = vi.hoisted(() => ({
  searchParamsHolder: { value: new URLSearchParams() },
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
  useSearchParams: () => searchParamsHolder.value,
}));

const useAuthMock = vi.fn();
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => useAuthMock(),
}));

// Reused data sections have their own tests — stub them so they don't self-fetch.
vi.mock("@/components/research-charts", () => ({ ResearchCharts: () => <div>chart</div> }));
vi.mock("@/components/research-financials", () => ({ ResearchFinancials: () => <div>financials</div> }));
vi.mock("@/components/valuation-dcf", () => ({ ValuationDcf: () => <div>dcf</div> }));
vi.mock("@/components/peers-comparison", () => ({ PeersComparison: () => <div>peers-chart</div> }));
vi.mock("@/components/earnings-comparison", () => ({ EarningsComparison: () => <div>earnings</div> }));
vi.mock("@/components/ticker-news", () => ({ TickerNews: () => <div>news</div> }));
vi.mock("@/components/analyst-report", () => ({ AnalystReportView: () => <div>report</div> }));

import ResearchPage from "./page";

function authed() {
  useAuthMock.mockReturnValue({
    user: { id: "u-1", email: "owner@mindmarket.test" },
    accessToken: "test-jwt",
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signOut: vi.fn(),
  });
}

function envelope(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const billingEnvelope = {
  data: { user_id: "u-1", email: "owner@mindmarket.test", plan: "free", subscription: null, plans: [] },
  error: null,
  meta: { request_id: "r-billing" },
};

const FACT_PACK = {
  ticker: "AAPL",
  name: "Apple Inc.",
  sector: "Technology",
  industry: "Consumer Electronics",
  currency: "USD",
  as_of: "2026-05-31T00:00:00+00:00",
  price: 200.5,
  market_cap: 3.1e12,
  beta: 1.2,
  valuation: {
    pe: 30.1,
    forward_pe: 25.0,
    ps: 8.2,
    pb: 45.0,
    ev_ebitda: 22.0,
    fcf_yield: 0.031,
    dividend_yield: 0.025, // ratio → 2.5%
    band: "rich",
    peer_median_pe: 24.0,
  },
  quality: {
    gross_margin: 0.45,
    operating_margin: 0.3,
    net_margin: 0.25,
    roe: 1.5,
    roa: 0.28,
    roic: 0.55,
    current_ratio: 1.28,
    debt_to_equity: 0.32,
    interest_coverage: 40.0,
  },
  growth: {
    revenue_cagr: 0.08,
    eps_cagr: 0.12,
    fcf_cagr: 0.15,
    revenue_growth_yoy: 0.06,
    earnings_growth_yoy: 0.1,
    periods: 5,
  },
  analyst: {
    rating: "buy",
    num_analysts: 40,
    target_low: 180,
    target_consensus: 240,
    target_high: 300,
    implied_upside_pct: 0.197,
  },
  momentum: {
    rsi_14: 58.0,
    sma_50: 190.0,
    sma_200: 175.0,
    price_vs_sma50_pct: 0.0553,
    price_vs_sma200_pct: 0.1457,
    fifty_two_week_high: 215.0,
    fifty_two_week_low: 150.0,
    pct_from_52w_high: -0.0674,
    pct_off_52w_low: 0.3367,
    realized_vol_20d: 0.27,
    realized_vol_60d: 0.31,
    trend: "uptrend",
  },
  ownership: { institutional_pct: 0.61 },
  insider: { buys_90d: 3, sells_90d: 1, net_shares_90d: 5000, signal: "net buying" },
  peers: [
    { ticker: "MSFT", name: "Microsoft", market_cap: 3.0e12, pe: 33.0, ps: 12.0, net_margin: 0.36, roe: 0.42 },
  ],
  news: [],
  drivers: ["High gross margins and durable franchise"],
  risk_flags: ["Trades at a rich multiple vs peers"],
  data_quality: {
    coverage: 0.85,
    sources: [
      { field: "pe", source: "yfinance", as_of: null, coverage: 1 },
      { field: "quality", source: "yfinance", as_of: null, coverage: 1 },
    ],
    warnings: ["fmp_key_missing"],
  },
};

const VERDICT = {
  rating: "Favorable",
  conviction: "high",
  summary: "Apple Inc. screens as favorable. 5 of 5 areas had data.",
  dimensions: [
    { name: "valuation", score: 45, note: "P/E 30 against a peer median of 24" },
    { name: "growth", score: 60, note: null },
    { name: "quality", score: 88, note: "Net margin 25%" },
    { name: "momentum", score: 65, note: null },
    { name: "risk", score: 70, note: null },
  ],
  catalysts: ["High gross margins and durable franchise"],
  risks: ["Trades at a rich multiple vs peers"],
  what_would_change_my_mind: [],
  data_only: true,
};

const BUNDLE = {
  ticker: "AAPL",
  generated_at: "2026-05-31T00:00:00+00:00",
  as_of: "2026-05-31",
  data_confidence: 0.82,
  confidence_label: "high",
  fact_pack: FACT_PACK,
  verdict: VERDICT,
  financials: null,
  dcf: null,
  peers: null,
  earnings: null,
  thesis: null,
  news: null,
};

const COVERAGE = {
  ticker: "AAPL",
  as_of: "2026-05-31",
  generated_at: "2026-05-31T00:00:00+00:00",
  fields: [],
  missing: [],
  data_confidence: {
    label: "high",
    confidence: 0.82,
    overall_coverage: 0.9,
    critical_coverage: 1.0,
    as_of: "2026-05-31",
    stale: false,
    fallback_used: false,
    cross_source_agreement: 0.5,
    conviction_cap: "high",
    directional_allowed: true,
    sources: [],
    missing: [],
    reason_codes: [],
    agreement_checks: [
      {
        field: "last_price",
        status: "within_tolerance",
        rel_tolerance: 0.01,
        observed_rel_diff: 0.002,
        observations: [
          { source: "fmp", source_type: "primary", value: 200.5, unit: "usd" },
          { source: "yfinance", source_type: "secondary", value: 200.9, unit: "usd" },
        ],
      },
      {
        field: "market_cap",
        status: "disagreement",
        rel_tolerance: 0.03,
        observed_rel_diff: 0.12,
        observations: [
          { source: "fmp", source_type: "primary", value: 3.1e12, unit: "usd_total" },
          { source: "yfinance", source_type: "secondary", value: 2.73e12, unit: "usd_total" },
        ],
      },
    ],
  },
};

function routeFetch(bundle: Record<string, unknown> = BUNDLE) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input: RequestInfo | URL) => {
    const url = typeof input === "string" ? input : input.toString();
    if (url.includes("/coverage")) {
      return envelope({ data: COVERAGE, error: null, meta: { request_id: "r-cov" } });
    }
    const bundleMatch = url.match(/\/research\/([A-Z0-9.-]+)\/bundle/);
    if (bundleMatch) {
      const tk = bundleMatch[1];
      const body =
        tk === "AAPL"
          ? bundle
          : {
              ...bundle,
              ticker: tk,
              fact_pack: { ...FACT_PACK, ticker: tk, name: `${tk} Corp` },
            };
      return envelope({ data: { bundle: body }, error: null, meta: { request_id: "r-b" } });
    }
    return envelope(billingEnvelope);
  });
}

const urls = (spy: ReturnType<typeof routeFetch>) => spy.mock.calls.map((c) => String(c[0]));

beforeEach(() => {
  authed();
  searchParamsHolder.value = new URLSearchParams();
  sessionStorage.clear(); // the persisted active ticker must not leak between tests
});

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("ResearchPage", () => {
  it("renders the search box and the empty state", () => {
    routeFetch();
    renderWithQuery(<ResearchPage />);

    expect(screen.getByRole("heading", { name: /research/i })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: /ticker symbol/i })).toBeInTheDocument();
    expect(screen.getByText(/search a ticker above/i)).toBeInTheDocument();
  });

  it("shows how the company screens from the figures, and asks no model for it", async () => {
    const fetchSpy = routeFetch();
    const user = userEvent.setup();
    const view = renderWithQuery(<ResearchPage />);
    await user.type(screen.getByRole("textbox", { name: /ticker symbol/i }), "aapl");
    await user.click(screen.getByRole("button", { name: /research/i }));

    expect(await screen.findByText(/screens as favorable/i)).toBeInTheDocument();
    expect(screen.getByText("Favorable")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Profitability" })).toHaveAttribute("aria-valuenow", "88");
    expect(screen.getByText(/high gross margins and durable franchise/i)).toBeInTheDocument();

    view.rerender(<ResearchPage />);
    await new Promise((r) => setTimeout(r, 50));
    expect(urls(fetchSpy).filter((u) => /verdict|thesis/.test(u))).toEqual([]);
    expect(document.body.textContent).not.toMatch(/AI analyst|AI key|deterministic|quota|see plans/i);
  });

  it("says No data for an area nobody scored, and does not call silence good news", async () => {
    routeFetch({
      ...BUNDLE,
      fact_pack: { ...FACT_PACK, drivers: [], risk_flags: [] },
      verdict: {
        ...VERDICT,
        rating: "Insufficient data",
        summary: "We have no figures to rate Apple Inc. on.",
        dimensions: VERDICT.dimensions.map((d) => ({ ...d, score: null, note: null })),
      },
    });
    searchParamsHolder.value = new URLSearchParams("ticker=AAPL");
    renderWithQuery(<ResearchPage />);

    expect(await screen.findByText("Insufficient data")).toBeInTheDocument();
    expect(screen.getAllByText("No data")).toHaveLength(5);
    expect(screen.queryByRole("meter")).not.toBeInTheDocument();
    expect(document.body.textContent).not.toMatch(/\d+\/100/);
    expect(screen.getByText("There is not enough data to judge this.")).toBeInTheDocument();
    expect(screen.getByText("There is not enough data to judge the risks.")).toBeInTheDocument();
    expect(screen.queryByText(/none flagged|none of our checks/i)).not.toBeInTheDocument();
  });

  it("says no check raised a warning only when the risk checks ran", async () => {
    routeFetch({ ...BUNDLE, fact_pack: { ...FACT_PACK, risk_flags: [] } });
    searchParamsHolder.value = new URLSearchParams("ticker=AAPL");
    renderWithQuery(<ResearchPage />);
    expect(await screen.findByText("None of our checks raised a warning.")).toBeInTheDocument();
  });

  it("normalizes a lowercase/whitespace ?ticker= deep-link on mount", async () => {
    const fetchSpy = routeFetch();
    searchParamsHolder.value = new URLSearchParams("ticker=  nvda ");
    renderWithQuery(<ResearchPage />);

    expect((await screen.findAllByText(/NVDA Corp/i)).length).toBeGreaterThanOrEqual(1);
    const bundleCalls = urls(fetchSpy).filter((u) => u.includes("/bundle"));
    expect(bundleCalls.every((u) => u.includes("/research/NVDA/bundle"))).toBe(true);
  });

  it("reacts to an in-place ?ticker= change AND browser back/forward between two tickers", async () => {
    const fetchSpy = routeFetch();
    searchParamsHolder.value = new URLSearchParams("ticker=NVDA");
    const view = renderWithQuery(<ResearchPage />);
    expect((await screen.findAllByText(/NVDA Corp/i)).length).toBeGreaterThanOrEqual(1);

    // Copilot navigates to a SECOND ticker on the already-mounted page.
    searchParamsHolder.value = new URLSearchParams("ticker=MSFT");
    view.rerender(<ResearchPage />);
    expect((await screen.findAllByText(/MSFT Corp/i)).length).toBeGreaterThanOrEqual(1);
    expect(urls(fetchSpy).some((u) => u.includes("/research/MSFT/bundle"))).toBe(true);

    // Browser BACK: the first deep-link becomes active again (from the cache).
    searchParamsHolder.value = new URLSearchParams("ticker=NVDA");
    view.rerender(<ResearchPage />);
    expect((await screen.findAllByText(/NVDA Corp/i)).length).toBeGreaterThanOrEqual(1);
  });

  it("an empty ?ticker= never clears the persisted active ticker", async () => {
    routeFetch();
    sessionStorage.setItem("mm:research:ticker", JSON.stringify("NVDA"));
    searchParamsHolder.value = new URLSearchParams(); // plain /research
    renderWithQuery(<ResearchPage />);
    expect((await screen.findAllByText(/NVDA Corp/i)).length).toBeGreaterThanOrEqual(1);
  });
  it("does not research a coin: no fetch, no portfolio test, no Copilot handoff", async () => {
    const fetchSpy = routeFetch();
    searchParamsHolder.value = new URLSearchParams("ticker=btc-usd");
    renderWithQuery(<ResearchPage />);

    expect(await screen.findByText(/Bitcoin \(BTC\) is a coin, and Research covers companies/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Go to Holdings" })).toHaveAttribute("href", "/portfolios");
    await new Promise((r) => setTimeout(r, 30));
    expect(urls(fetchSpy).filter((u) => u.includes("/research/"))).toEqual([]);
    expect(screen.queryByRole("button", { name: /in my portfolio/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Ask Copilot about/)).not.toBeInTheDocument();
  });

  it("researches BTC, the fund, as usual", async () => {
    const fetchSpy = routeFetch();
    searchParamsHolder.value = new URLSearchParams("ticker=BTC");
    renderWithQuery(<ResearchPage />);
    expect((await screen.findAllByText(/BTC Corp/i)).length).toBeGreaterThanOrEqual(1);
    expect(urls(fetchSpy).some((u) => u.includes("/research/BTC/bundle"))).toBe(true);
    expect(screen.queryByText(/is a coin/)).not.toBeInTheDocument();
  });
});
