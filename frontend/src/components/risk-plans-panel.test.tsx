/** Saved plans: what is verified, what is only shown, and what today says. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { pinClock, renderWithQuery } from "@/test-utils";
import { BOOK, compare, review, savedPlan, savedPlanRow } from "../../e2e/support/simulate-fixtures";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u1" }, accessToken: "t", configured: true }),
}));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

import { track } from "@/lib/analytics";
import { RiskPlansPanel } from "./risk-plans-panel";

const saved = savedPlan(
  compare(BOOK, {
    expected_portfolio_id: BOOK.id,
    plans: [{ changes: [{ ticker: "AAA", amount_usd: -2000 }], funding: "cash" }],
    shock_pct: -0.1,
    loss_limit_usd: 1800,
    risk_preference: null,
  }),
);
const verified = savedPlanRow(saved);
// What the old lab stored: numbers a browser wrote, next to a high confidence.
const older = {
  ...verified,
  id: "00000009-0000-4000-8000-000000000000",
  title: "Trim NVDA",
  source: "scenario",
  provenance: "source_not_verified",
  baseline: { overall_score: 705, annual_volatility: 0.3 },
  expected_impact: { overall_score: 470, annual_volatility: 0.2 },
  proposed_changes: { op: "reduce", ticker: "NVDA", amount_usd: 500 },
  data_confidence: { label: "high" },
};

const server = {
  plans: [] as unknown[],
  plansStatus: 200,
  open: null as null | (() => Response),
  review: null as null | (() => Response),
};
const calls: { path: string; body: unknown }[] = [];
const reply = (data: unknown, status = 200, code = "") =>
  new Response(
    JSON.stringify({
      data: status === 200 ? data : null,
      error: status === 200 ? null : { code, message: "x" },
      meta: { request_id: "t" },
    }),
    { status, headers: { "Content-Type": "application/json" } },
  );

pinClock("2026-12-21T12:00:00Z");

beforeEach(() => {
  Object.assign(server, { plans: [], plansStatus: 200, open: null, review: null });
  calls.length = 0;
  vi.mocked(track).mockClear();
  vi.stubGlobal("fetch", async (input: string, init?: RequestInit) => {
    const path = new URL(String(input), "http://t.local").pathname;
    calls.push({ path, body: init?.body ? JSON.parse(String(init.body)) : null });
    if (path.endsWith("/review")) return server.review!();
    if (path.startsWith("/api/v1/account/plans/")) return server.open?.() ?? reply(saved);
    return reply({ plans: server.plans }, server.plansStatus);
  });
});
const onRunAgain = vi.fn();
const show = () => renderWithQuery(<RiskPlansPanel portfolioId={BOOK.id} onRunAgain={onRunAgain} />);
const openPlan = async () => userEvent.click(await screen.findByRole("button", { name: "Open" }));
const compareToday = async () => {
  await openPlan();
  await userEvent.click(await screen.findByRole("button", { name: "Compare with today" }));
};

describe("where the figures came from", () => {
  it("says so from the server's word only, never from what the plan says about itself", async () => {
    server.plans = [
      verified,
      older,
      { ...verified, id: "a", title: "Claims to be signed", provenance: undefined, data_confidence: { label: "high", calculation_id: "a" }, proposed_changes: {} },
      { ...verified, id: "b", title: "No answer", provenance: "unknown" },
    ];
    show();
    const item = async (name: string) => within((await screen.findByText(name)).closest("li")!);
    expect((await item("Sell $2,000 of AAA")).getByText("Checked when opened")).toBeVisible();
    expect((await item("Trim NVDA")).getByText("Source not verified")).toBeVisible();
    expect((await item("Claims to be signed")).getByText("Source not verified")).toBeVisible();
    expect((await item("No answer")).getByText("Source could not be checked")).toBeVisible();
    expect(screen.queryByText("Verified calculation")).not.toBeInTheDocument();
  });

  it("calls a plan verified only once the server has opened it", async () => {
    server.plans = [verified];
    show();
    await openPlan();
    expect(await screen.findByText("Verified calculation")).toBeVisible();
    expect(screen.queryByText("Checked when opened")).not.toBeInTheDocument();
    const row = screen.getByRole("rowheader", { name: /fell 10%/ }).parentElement!;
    expect(row).toHaveTextContent("−$2,000 (8.0%)");
    expect(calls.some((c) => c.path.endsWith("/review"))).toBe(false);
  });

  it("shows no figures from a plan whose signature does not hold", async () => {
    server.plans = [verified];
    server.open = () => reply(null, 409, "untrusted_account_plan");
    show();
    await openPlan();
    expect(await screen.findByRole("alert")).toHaveTextContent("We could not verify this plan's figures, so they are not shown.");
    expect(screen.getByText("Could not be verified")).toBeVisible();
    expect(screen.queryByText("Verified calculation")).not.toBeInTheDocument();
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
  });

  it("shows an older plan as it was saved, with no verdict, and can run its change again", async () => {
    server.plans = [older];
    const { container } = show();
    await userEvent.click(await screen.findByText("What was saved"));
    expect(screen.getByText(/We cannot confirm where these numbers came from/)).toBeVisible();
    const row = screen.getByRole("rowheader", { name: /Health score/ }).parentElement!;
    expect(row).toHaveTextContent("705");
    expect(row).toHaveTextContent("470");
    expect(container.textContent).not.toMatch(/improved|worse|better|−235/i);
    expect(container.querySelector(".text-success, .text-destructive")).toBeNull();
    expect(screen.queryByRole("button", { name: "Open" })).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Run this change again" }));
    expect(onRunAgain).toHaveBeenCalledWith({
      mode: "account",
      option: { rows: [{ side: "sell", ticker: "NVDA", amount: "500", other: false }], funding: null },
    });
  });

  it("sends a plan saved in Copilot back to Copilot", async () => {
    server.plans = [
      { ...verified, proposed_changes: {}, data_confidence: { calculation_id: verified.id, kind: "funding_scenarios" } },
    ];
    show();
    expect(await screen.findByRole("link", { name: "Open Copilot to read it" })).toHaveAttribute(
      "href",
      `/copilot?funding_plan=${verified.id}`,
    );
    expect(screen.queryByRole("button", { name: "Open" })).not.toBeInTheDocument();
  });
});

describe("then and now", () => {
  it("keeps hidden amounts hidden, in plan names and in sentences from the server too", async () => {
    sessionStorage.setItem("mm:account:hide-amounts", "true");
    try {
      server.plans = [{ ...verified, title: "What if: Sell $2,000 of AAA" }];
      server.review = () =>
        reply(review(saved, { stale_assumptions: ["Your recorded cash was $5,000 and is now $7,700.50."] }));
      show();
      await compareToday();
      await screen.findByText(/Your recorded cash was Hidden and is now Hidden\./);
      expect(screen.getByText("What if: Sell Hidden of AAA")).toBeInTheDocument();
      expect(document.body.textContent).not.toContain("$");
    } finally {
      sessionStorage.clear();
    }
  });

  it("names one date when both sides use the same prices", async () => {
    server.plans = [verified];
    server.review = () => reply(review(saved, { now_price_as_of: saved.snapshot.price_as_of }));
    show();
    await compareToday();
    expect(await screen.findByText(/Both sides use prices from Dec 14/)).toBeInTheDocument();
  });

  it("shows both sides in the same terms, and splits why net equity changed", async () => {
    server.plans = [verified];
    server.review = () => 
      reply(
        review(saved, {
          execution_evidence: "ledger_matches_direction",
          net_equity_change: { price_effect_usd: null, holdings_effect_usd: 0, cash_and_loan_effect_usd: 0, unexplained_usd: 1000 },
        }),
      );
    show();
    await compareToday();
    const table = await screen.findByRole("table", { name: "Side by side" });
    const cells = (name: RegExp) =>
      within(within(table).getByRole("rowheader", { name }).parentElement!).getAllByRole("cell").map((c) => c.textContent);
    // AAA went from 10,000 to 11,000: 21,000 of stock, 26,000 net equity.
    expect(cells(/fell 10%/)).toEqual(["−$2,000 (8.0%)", "−$2,100 (8.1%)$100 bigger loss"]);
    expect(cells(/Net equity/)).toEqual(["$25,000", "$26,000+$1,000"]);
    const text = document.body.textContent!;
    expect(text).toContain("you expected −$1,800 with the change instead of −$2,000.");
    expect(text).toContain("The loss in your scenario was $2,000 and is now $2,100.");
    expect(text).toContain("Prices from Dec 14 and Jan 14, 2027");
    expect(text).toContain("What moved net equity (+$1,000)");
    const why = screen.getByRole("region", { name: "What moved net equity" });
    expect(why).toHaveTextContent("Prices movedNot known"); // null, not $0
    expect(why).toHaveTextContent("You changed what you hold$0");
    expect(why).toHaveTextContent("Not explained+$1,000");
    expect(text).toContain("AAA is up 10.0% since the plan.");
    expect(text).toContain("Holdings changes do not prove this plan was carried out.");
    expect(calls.find((c) => c.path.endsWith("/review"))).toEqual({
      path: `/api/v1/account/plans/${verified.id}/review`,
      body: { expected_portfolio_id: BOOK.id },
    });
    expect(track).toHaveBeenCalledWith("journey_step_completed", { step: "review" });
    expect(JSON.stringify(vi.mocked(track).mock.calls)).not.toMatch(/AAA|2000|0000/);
    await waitFor(() => expect(calls.filter((c) => c.path.endsWith("/risk/plans")).length).toBe(2));

    await userEvent.click(screen.getByRole("button", { name: "Run it again" }));
    expect(onRunAgain).toHaveBeenLastCalledWith({
      mode: "account",
      option: { rows: [{ side: "sell", ticker: "AAA", amount: "2000", other: false }], funding: "cash" },
    });
  });

  it.each([
    ["version_changed", /We now work these figures out in a different way/],
    ["account_incomplete", /Some holdings have no usable value today/],
  ])("with %s shows only what was saved, even if the answer carries more", async (status, words) => {
    server.plans = [verified];
    server.review = () => reply(review(saved, { status, status_detail: null }));
    show();
    await compareToday();
    expect(await screen.findByText(words)).toBeVisible();
    expect(screen.getAllByRole("columnheader")).toHaveLength(2); // the labels and the saved side
    expect(screen.queryByText(/bigger loss|\+\$1,000/)).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "What moved net equity" })).not.toBeInTheDocument();
    expect(screen.getByText(/Holdings changes do not prove/)).toBeVisible();
    expect(track).not.toHaveBeenCalledWith("journey_step_completed", expect.anything());
  });

  it.each([
    ["untrusted_account_plan", 409, "We could not verify this plan's figures", 0],
    ["brand_new_code", 500, "That did not work just now. Nothing was changed. Try again.", 1],
  ])("says plainly what %s means", async (code, status, words, tables) => {
    server.plans = [verified];
    server.review = () => reply(null, status, code);
    show();
    await compareToday();
    expect(await screen.findByRole("alert")).toHaveTextContent(words);
    expect(screen.queryAllByRole("table")).toHaveLength(tables);
  });
});

describe("the list", () => {
  it("puts a plan due for review first", async () => {
    server.plans = [verified, { ...older, review_at: "2026-01-02T00:00:00Z" }];
    show();
    expect(await screen.findByText("1 plan due for review")).toBeVisible();
    expect(screen.getAllByRole("listitem")[0]).toHaveTextContent("Trim NVDA");
  });

  it("links to the test when there is nothing saved", async () => {
    show();
    expect(await screen.findByRole("link", { name: "Test a change" })).toHaveAttribute(
      "href",
      "/analyze?view=stress#test-a-change",
    );
  });

  it("does not pass a failed read off as having no plans", async () => {
    server.plansStatus = 500;
    show();
    expect(await screen.findByText("We could not load your saved plans.", {}, { timeout: 5000 })).toBeVisible();
    expect(screen.queryByText(/No saved plans yet/)).not.toBeInTheDocument();
  });

  it("asks before deleting", async () => {
    server.plans = [verified];
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Delete" }));
    expect(calls.map((c) => c.path)).toEqual(["/api/v1/risk/plans"]);
    expect(screen.getByRole("button", { name: "Delete for good" })).toBeVisible();
  });
});

describe("a plan for an account with a coin", () => {
  const coinBook = { ...BOOK, stocks: { AAA: 10000, "BTC-USD": 6000, CCC: 4000 } };
  const coinSaved = savedPlan(
    compare(coinBook, {
      expected_portfolio_id: BOOK.id,
      plans: [{ changes: [{ ticker: "BTC-USD", amount_usd: -2000 }], funding: "cash" }],
      shock_pct: -0.1,
      loss_limit_usd: 1800,
      risk_preference: null,
    }),
  );

  it("names the coin and says the move covers coins too", async () => {
    server.plans = [savedPlanRow(coinSaved)];
    server.open = () => reply(coinSaved);
    show();
    await openPlan();
    expect(await screen.findByText(/Sell \$2,000 of Bitcoin \(BTC\)\./)).toBeInTheDocument();
    expect(document.body.textContent).toContain(
      "If every stock, fund and coin fell 10%, you expected −$1,800 with the change instead of −$2,000.",
    );
  });

  it("keeps the stock-and-fund wording for an account without one", async () => {
    server.plans = [verified];
    show();
    await openPlan();
    expect(await screen.findByText(/Sell \$2,000 of AAA\./)).toBeInTheDocument();
    expect(document.body.textContent).toContain(
      "If every stock and fund fell 10%, you expected −$1,800 with the change instead of −$2,000.",
    );
  });
});
