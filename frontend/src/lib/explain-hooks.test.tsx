/**
 * The explanations load by themselves, so nothing they send may ask for a model.
 * Real hooks and a real query cache; only the network is replaced.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u1" }, accessToken: "token" }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { RiskDiagnosis } from "@/components/risk-diagnosis";
import { type OptionExposure, type RiskReport, useOptionExplain, useRiskExplain } from "./queries";
import { explainInputFromReport } from "./risk-explain-input";
import { useScoreExplain } from "./use-score-explain";
import type { ScoreResponse } from "./schemas";

const SCORE = {
  overall_score: 700,
  dimensions: {},
  metrics: { max_drawdown: 0.45 },
} as unknown as ScoreResponse;
const REPORT = {
  max_drawdown: -0.45,
  component_var_pct: [],
  factor_betas: [],
  liquidity: [],
} as unknown as RiskReport;
const EXPOSURE = { contracts: 2, flags: [] } as unknown as OptionExposure;

const reply = (data: unknown) =>
  new Response(JSON.stringify({ data, error: null, meta: { request_id: "r" } }), { status: 200 });

const portfolios = (activeId: string) => ({
  user_id: "u1",
  email: null,
  portfolios: ["p1", "p2"].map((id) => ({
    id,
    user_id: "u1",
    name: id,
    holdings: {},
    margin_loan: null,
    contributed_capital: null,
    cash_balance: null,
    is_default: id === activeId,
    created_at: null,
    updated_at: null,
  })),
});

let snapshot: (() => void) | null = null; // set: the snapshot request is still open
let asked: { url: string; body: Record<string, unknown> }[] = [];

beforeEach(() => {
  snapshot = null;
  asked = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (url, init) => {
    const path = String(url);
    if (path.includes("/portfolios/me")) return reply(portfolios("p1"));
    if (path.includes("/last_snapshot")) {
      if (snapshot) await new Promise<void>((done) => (snapshot = done));
      return reply({ snapshot: { as_of: "2026-12-01", overall_score: 640 } });
    }
    const body = JSON.parse(String(init?.body));
    asked.push({ url: path, body });
    return reply({
      severity: "elevated",
      headline: body.snapshot_delta ? "Text with the last score" : "Text at once",
      summary_bullets: [],
      primary_driver: "",
      watch_items: [],
      suggested_actions: [],
      caveats: [],
      ai_generated: false,
    });
  });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } });

function ScoreTab() {
  const explain = useScoreExplain(SCORE);
  return <RiskDiagnosis explain={explain.data} loading={explain.isLoading} source="score" />;
}
function ReportTab() {
  const explain = useRiskExplain(explainInputFromReport(REPORT));
  return <RiskDiagnosis explain={explain.data} loading={explain.isLoading} source="risk" />;
}
function OptionsTab() {
  return <p>{useOptionExplain(EXPOSURE).data?.headline}</p>;
}

describe("automatic explanations", () => {
  it("never ask for a model: first open, switching tabs, coming back, refreshing", async () => {
    const client = newClient();
    const page = (tab: React.ReactNode) => (
      <QueryClientProvider client={client}>{tab}</QueryClientProvider>
    );
    const view = render(page(<ScoreTab />));
    for (const tab of [<ReportTab key="r" />, <OptionsTab key="o" />, <ScoreTab key="s" />]) {
      await screen.findByText(/^Text /);
      view.rerender(page(tab));
    }
    await screen.findByText("Text with the last score");
    view.unmount();
    render(page(<ScoreTab />));
    await screen.findByText("Text with the last score");
    await act(() => client.invalidateQueries());

    const urls = asked.map((a) => a.url);
    expect(urls.some((u) => u.includes("/risk/explain"))).toBe(true);
    expect(urls.some((u) => u.includes("/options/explain"))).toBe(true);
    for (const { body } of asked) {
      expect(body).not.toHaveProperty("use_ai");
      expect(body.portfolio_id).toBe("p1");
    }
  });

  it("shows the text before the previous score arrives, and keeps it while that line is added", async () => {
    snapshot = () => {};
    const { container } = render(
      <QueryClientProvider client={newClient()}>
        <ScoreTab />
      </QueryClientProvider>,
    );
    expect(await screen.findByText("Text at once")).toBeInTheDocument();

    let blank = false;
    const watch = new MutationObserver(() => {
      if (!container.textContent?.includes("Text ")) blank = true;
    });
    watch.observe(container, { childList: true, subtree: true, characterData: true });
    act(() => snapshot?.());
    expect(await screen.findByText("Text with the last score")).toBeInTheDocument();
    watch.disconnect();
    expect(blank).toBe(false);
  });

  it("does not show one portfolio's text under another", async () => {
    const client = newClient();
    render(
      <QueryClientProvider client={client}>
        <ReportTab />
      </QueryClientProvider>,
    );
    await screen.findByText("Text at once");
    vi.mocked(globalThis.fetch).mockImplementation(async (url) =>
      String(url).includes("/portfolios/me")
        ? reply(portfolios("p2"))
        : new Promise<Response>(() => {}),
    );
    await act(() => client.invalidateQueries({ queryKey: ["portfolios"] }));
    await waitFor(() => expect(screen.queryByText("Text at once")).not.toBeInTheDocument());
  });
});
