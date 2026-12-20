/**
 * ScorePage state-machine test.
 *
 * Covers the three observable UI states:
 *   1. empty   — pristine load shows "No score yet"
 *   2. result  — successful POST renders the score block
 *   3. error   — backend failure renders the destructive card
 *
 * `fetch` is mocked at the global level so we never hit a real backend
 * during CI.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

// Anonymous by default → the public manual sandbox (these tests cover that
// path). Signed-in visitors are sent to the Analyze workspace.
const auth: { user: { id: string } | null; configured: boolean } = { user: null, configured: true };
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ ...auth, loading: false, accessToken: auth.user ? "jwt" : null }),
}));
const replace = vi.fn();
vi.mock("next/navigation", () => ({ useRouter: () => ({ replace }) }));

import ScorePage from "./page";

function mockEnvelope(
  body: unknown,
  init: { status?: number } = {},
): ReturnType<typeof vi.spyOn> {
  return vi
    .spyOn(globalThis, "fetch")
    .mockResolvedValueOnce(
      new Response(JSON.stringify(body), {
        status: init.status ?? 200,
        headers: { "Content-Type": "application/json" },
      }),
    );
}

afterEach(() => {
  Object.assign(auth, { user: null, configured: true });
  replace.mockClear();
  vi.restoreAllMocks();
});

describe("ScorePage", () => {
  it("sends a signed-in user to their own score, without showing the sandbox", () => {
    auth.user = { id: "u1" };
    renderWithQuery(<ScorePage />);
    expect(replace).toHaveBeenCalledWith("/analyze?view=overview");
    expect(screen.queryByRole("button", { name: /run score/i })).not.toBeInTheDocument();
  });

  it("asks for a missing amount instead of scoring it as $0", async () => {
    const user = userEvent.setup();
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    renderWithQuery(<ScorePage />);
    await user.clear(screen.getAllByLabelText("Market value")[0]);
    await user.click(screen.getByRole("button", { name: /run score/i }));
    expect(screen.getByRole("alert")).toHaveTextContent("SPY: Enter an amount.");
    expect(fetchSpy.mock.calls.some(([url]) => String(url).includes("/risk/score"))).toBe(false);
  });

  it("keeps the sandbox on a build without accounts", () => {
    Object.assign(auth, { user: { id: "u1" }, configured: false });
    renderWithQuery(<ScorePage />);
    expect(replace).not.toHaveBeenCalled();
    expect(screen.getByRole("button", { name: /run score/i })).toBeInTheDocument();
  });

  it("renders the empty state by default", () => {
    renderWithQuery(<ScorePage />);
    expect(replace).not.toHaveBeenCalled();
    expect(
      screen.getByRole("heading", { name: /score any portfolio/i }),
    ).toBeInTheDocument();
    expect(screen.getByText(/no score yet/i)).toBeInTheDocument();
  });

  it("renders the result panel on a successful response", async () => {
    mockEnvelope({
      data: {
        overall_score: 712,
        analysis_mode: "synthetic_demo",
        risk_preference: 3,
        risk_target: {},
        metrics: {
          annual_return: 0.08,
          annual_volatility: 0.12,
          sharpe_ratio: 0.5,
          max_drawdown: -0.07,
          var_95_daily: -0.012,
          cvar_95_daily: -0.017,
          beta_to_benchmark: 0.78,
          total_value: 100000,
          cash_weight: 0,
          data_coverage: 1,
          observations: 252,
          data_quality_notes: ["returns matrix synthesised for testing"],
        },
        dimensions: {
          risk_match: { name: "Risk Match", score: 7.2, status: "good", detail: "beta is balanced" },
          risk_adjusted_return: {
            name: "Risk-Adjusted Return",
            score: 6.9,
            status: "good",
            detail: "",
          },
          downside_protection: {
            name: "Downside Protection",
            score: 8.2,
            status: "strong",
            detail: "",
          },
        },
      },
      error: null,
      meta: { request_id: "rid", elapsed_ms: 10 },
    });

    const user = userEvent.setup();
    renderWithQuery(<ScorePage />);

    await user.click(screen.getByRole("button", { name: /run score/i }));

    // The score hero + Overview (metrics) paint first.
    expect(await screen.findByText("712")).toBeInTheDocument();
    expect(
      screen.getByText(/returns matrix synthesised for testing/i),
    ).toBeInTheDocument();
    expect(screen.getByText(/illustrative portfolio health score/i)).toBeInTheDocument();
    expect(screen.getByText(/seeded synthetic returns, not live history/i)).toBeInTheDocument();
    expect(screen.queryByText(/how you compare/i)).not.toBeInTheDocument();
    expect(
      screen.getByText(/illustrative synthetic returns — not live market history/i),
    ).toBeInTheDocument();

    // Dimension driver cards live behind the Drivers tab now.
    await user.click(screen.getByRole("tab", { name: /drivers/i }));
    expect(await screen.findByText("Risk Match")).toBeInTheDocument();
    expect(screen.getByText("Risk-Adjusted Return")).toBeInTheDocument();
    expect(screen.getByText("Downside Protection")).toBeInTheDocument();

    // Nothing that needs a saved portfolio is offered here.
    expect(screen.getAllByRole("tab").map((t) => t.textContent)).toEqual(["Overview", "Drivers"]);
  });

  it("shows the Margin & cash impact callout for a leveraged book", async () => {
    mockEnvelope({
      data: {
        overall_score: 640,
        risk_preference: 3,
        risk_target: {},
        metrics: {
          annual_return: 0.04, // levered/equity-level return (dragged by borrow)
          annual_volatility: 0.3,
          sharpe_ratio: 0.9, // POSITIVE asset-mix Sharpe despite leverage
          max_drawdown: -0.2,
          var_95_daily: -0.03,
          cvar_95_daily: -0.04,
          beta_to_benchmark: 1.4,
          total_value: 200000,
          cash_weight: 0,
          data_coverage: 1,
          observations: 252,
          data_quality_notes: [],
          leverage: 2.0,
          gross_annual_return: 0.085, // unlevered asset-mix return
          margin_cost_annual: 0.045,
        },
        dimensions: {
          risk_match: { name: "Risk Match", score: 5, status: "ok", detail: "" },
          risk_adjusted_return: { name: "Risk-Adjusted Return", score: 6, status: "ok", detail: "" },
          downside_protection: { name: "Downside Protection", score: 4, status: "watch", detail: "" },
        },
        financing_resilience: {
          status: "covered",
          gross_assets: 200000,
          net_equity: 100000,
          margin_loan: 100000,
          cash_balance: 0,
          cash_equivalent_value: 100000,
          liquid_resources: 100000,
          risk_asset_value: 100000,
          margin_coverage_ratio: 1,
          residual_margin: 0,
          gross_leverage: 2,
          post_offset_risk_leverage: 1,
          cash_equivalents: [
            { ticker: "SGOV", market_value: 100000, classification_source: "known_treasury_fund" },
          ],
          methodology_note: "Current-value liquidation estimate; not a broker guarantee.",
        },
      },
      error: null,
      meta: { request_id: "rid", elapsed_ms: 10 },
    });

    const user = userEvent.setup();
    renderWithQuery(<ScorePage />);
    await user.click(screen.getByRole("button", { name: /run score/i }));

    // Sharpe is labeled as asset-mix quality and stays positive.
    expect(await screen.findByText(/asset-mix quality/i)).toBeInTheDocument();
    // The leverage cost is surfaced separately, not hidden in the Sharpe.
    expect(screen.getByText(/financing & liquidity/i)).toBeInTheDocument();
    expect(screen.getByText("2.00×")).toBeInTheDocument();
    expect(screen.getByText("1.00×")).toBeInTheDocument();
    expect(screen.getByText(/100% margin covered/i)).toBeInTheDocument();
  });

  it("renders the error panel when the backend rejects", async () => {
    mockEnvelope(
      {
        data: null,
        error: {
          code: "validation_failed",
          message: "holdings must not be empty",
          details: {},
        },
        meta: { request_id: "rid-err" },
      },
      { status: 422 },
    );

    const user = userEvent.setup();
    renderWithQuery(<ScorePage />);
    await user.click(screen.getByRole("button", { name: /run score/i }));

    expect(
      await screen.findByText(/something went wrong/i),
    ).toBeInTheDocument();
    // The backend message still surfaces; the raw status/code dump was removed.
    expect(
      screen.getByText(/holdings must not be empty/i),
    ).toBeInTheDocument();
  });
});
