/** Today: the account value comes first and alone; everything else loads, fails
 *  and is retried on its own, and a missing answer never turns into advice. */

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { ApiError } from "@/lib/api";
import { mixedOverview, overviewOf, partialOverview } from "../../e2e/support/account-book";

type Q = {
  data?: unknown; error?: unknown; isLoading: boolean; isPending: boolean; isError: boolean;
  isFetching: boolean; refetch: ReturnType<typeof vi.fn>;
};
const loaded = (data: unknown): Q => ({
  data, isLoading: false, isPending: false, isError: false, isFetching: false, refetch: vi.fn(),
});
const loading = (): Q => ({ ...loaded(undefined), isLoading: true, isPending: true, isFetching: true });
const failed = (error: unknown = new Error("down")): Q => ({ ...loaded(undefined), isError: true, error });

const SCORE = { overall_score: 782, metrics: { confidence: "high" }, data_confidence: null };
const DONE = {
  first_score_at: "x", first_stress_test_at: "x", first_plan_at: "x", first_driver_viewed_at: "x",
  first_plan_reviewed_at: "x",
};
const ctx = {
  hasPortfolios: true, isLoading: false, loadFailed: false, reload: vi.fn(),
  current: { id: "pf1", name: "Book A", holdings: { AAA: { shares: 1 } } } as unknown,
  activePortfolioId: "pf1" as string | null,
};
/** The common close, asked for only when the user picks it. */
let atClose: Q;
/** The limit checked after each close; null when that is not offered. */
let watched: Q;
let q: Record<
  "overview" | "history" | "score" | "journey" | "plans" | "insights" | "riskFit" | "changes", Q
>;

vi.mock("@/lib/portfolio-context", () => ({ usePortfolioContext: () => ctx }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/lib/risk-limit-queries", () => ({
  riskMonitorEnabled: () => true,
  useRiskLimit: () => watched,
  useChangeRiskLimit: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
}));
vi.mock("@/components/market-regime", () => ({ MarketRegime: () => null }));
vi.mock("@/lib/account-queries", async (original) => ({
  ...(await original<typeof import("@/lib/account-queries")>()),
  useAccountOverview: (id: string | null, _shock: number, prices = "latest") =>
    prices === "latest" ? q.overview : id ? atClose : loading(),
  useAccountValueHistory: () => q.history,
}));
vi.mock("@/lib/queries", () => ({
  useActiveScore: () => q.score,
  useJourney: () => q.journey,
  useRiskPlans: () => q.plans,
  useCopilotInsights: () => q.insights,
  useCopilotPreferences: () => q.riskFit,
  useScoreChanges: () => q.changes,
}));

import { Today } from "./today";

beforeEach(() => {
  sessionStorage.clear();
  Object.assign(ctx, {
    hasPortfolios: true, isLoading: false, loadFailed: false, activePortfolioId: "pf1",
    current: { id: "pf1", name: "Book A", holdings: { AAA: { shares: 1 } } },
  });
  atClose = loading();
  watched = loaded(null);
  q = {
    overview: loaded(overviewOf("pf1", -0.1)),
    history: loaded({ portfolio_id: "pf1", points: [], omitted_incomplete: 0 }),
    score: loaded(SCORE),
    journey: loaded(DONE),
    plans: loaded({ plans: [] }),
    insights: loaded({ portfolio_available: true, insights: [] }),
    riskFit: loaded({ confirmed: true, risk_tolerance: 3 }),
    changes: loaded({ available: true, comparable: true, score_delta: 0, summary: "" }),
  };
});
afterEach(() => vi.clearAllMocks());

const next = () => screen.getByRole("region", { name: "What to look at next" });

describe("Today: what shows while other answers are missing", () => {
  it("draws the account value and the price-fall check before anything else has loaded", () => {
    q = { ...q, history: loading(), score: loading(), journey: loading(), plans: loading(),
      insights: loading(), riskFit: loading(), changes: loading() };
    render(<Today />);
    expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$2,000");
    expect(next()).toHaveTextContent("Checking for anything that changed…");
  });

  it.each(["score", "journey", "plans", "insights", "riskFit", "changes"] as const)(
    "keeps the account value when %s fails, says so, and retries only that",
    (name) => {
      q[name] = failed();
      render(<Today />);
      expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
      expect(next()).toHaveTextContent(/We could not check/);
      expect(next()).not.toHaveTextContent(/No material change/);
      fireEvent.click(within(next()).getByRole("button", { name: "Try again" }));
      expect(q[name].refetch).toHaveBeenCalledTimes(1);
      for (const other of Object.keys(q) as (keyof typeof q)[]) {
        if (other !== name) expect(q[other].refetch).not.toHaveBeenCalled();
      }
    },
  );

  it("alerts the server could not work out are not 'no alerts'", () => {
    q.insights = loaded({ portfolio_available: false, insights: [] });
    render(<Today />);
    expect(next()).toHaveTextContent("We could not check portfolio alerts.");
  });

  it("a failed account value is one message with one retry, never an empty account", () => {
    q.overview = failed();
    render(<Today />);
    expect(screen.getByText("We could not load your account value.")).toBeInTheDocument();
    expect(screen.queryByTestId("today-net-equity")).not.toBeInTheDocument();
    expect(screen.queryByText(/If all your stocks/)).not.toBeInTheDocument();
    expect(screen.queryByText(/Add your first portfolio/)).not.toBeInTheDocument();
    expect(next()).not.toHaveTextContent(/No material change/);
  });

  it("a portfolio list that failed to load is not an account without portfolios", () => {
    Object.assign(ctx, { loadFailed: true, hasPortfolios: false, current: null, activePortfolioId: null });
    render(<Today />);
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(ctx.reload).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Add your first portfolio/)).not.toBeInTheDocument();
  });

  it("names why the score is missing, next to its own retry", () => {
    q.score = failed(new ApiError(422, "no_priced_holdings", "x"));
    render(<Today />);
    const facts = screen.getByRole("region", { name: "Your account" });
    expect(facts).toHaveTextContent("Health Score: None of the holdings could be priced.");
    fireEvent.click(within(facts).getByRole("button", { name: "Try again" }));
    expect(q.score.refetch).toHaveBeenCalledTimes(1);
  });
});

describe("Today: the watched limit", () => {
  const CHECK = {
    id: "c1", state: "over", change: "went_over", session: "2026-12-17", loss_usd: 2000, limit_usd: 1800,
    remaining_usd: -200, shock_pct: -0.1, is_notice: true, account_saved: false, message: null,
    checked_at: "2026-12-18T02:00:00Z",
  };
  const status = (over: object = {}) => loaded({
    portfolio_id: "pf1", watching: true, not_watching: null, message: null, last_check: CHECK,
    account_saved_since: false, history: [CHECK], unread: [],
    limit: { status: "active", version: 1, shock_pct: -0.1, max_loss_usd: 1800 }, ...over,
  });

  it.each([
    ["over", "Over your watched limit"],
    ["at_limit", "At your watched limit"],
    ["unknown", "Your watched limit could not be checked"],
  ])("an unread notice (%s) is the next thing to look at, and leads to the card", (state, title) => {
    watched = status({ unread: [{ ...CHECK, state }, CHECK] });
    q.plans = loaded({ plans: [{ status: "draft", review_at: "2020-01-01T00:00:00Z", title: "Old" }] });
    const { container } = render(<Today />);
    const link = within(next()).getByRole("link");
    expect(link).toHaveTextContent(`Needs attention: ${title}`);
    expect(container.querySelector(link.getAttribute("href")!)).toHaveTextContent("Your watched limit");
  });

  it.each([["read", []], ["good news", [{ ...CHECK, state: "ok", change: "back_under" }, CHECK]]])(
    "a notice that is %s asks for nothing",
    (_, unread) => {
      watched = status({ unread });
      render(<Today />);
      expect(next()).toHaveTextContent("No material change detected");
    },
  );

  it("a limit that could not be loaded is not 'nothing changed'", () => {
    watched = failed();
    render(<Today />);
    expect(next()).toHaveTextContent("We could not check your watched limit.");
    expect(next()).not.toHaveTextContent(/No material change/);
  });

  it("stands for the limit of this visit, for the move it was set for", () => {
    watched = status();
    const { unmount } = render(<Today />);
    expect(screen.getByTestId("limit-status")).toHaveTextContent("$200 over your limit of $1,800");
    expect(screen.queryByLabelText(/most you could accept losing in this move/)).not.toBeInTheDocument();
    unmount();
    watched = status({ limit: { status: "active", version: 1, shock_pct: -0.2, max_loss_usd: 1800 } });
    render(<Today />);
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
    expect(screen.getByLabelText(/most you could accept losing in this move/)).toBeInTheDocument();
  });

  it("is offered next to a limit typed for this visit, and only then", () => {
    const offer = () => screen.queryByRole("link", { name: "Have it checked after each close" });
    watched = status({ limit: null, watching: false, not_watching: "no_limit", last_check: null, history: [] });
    const { unmount } = render(<Today />);
    expect(offer()).not.toBeInTheDocument();
    unmount();
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd: 1500 }));
    const second = render(<Today />);
    expect(offer()).toHaveAttribute("href", "#watched-limit");
    expect(screen.getByTestId("limit-status")).toHaveTextContent("$500 over your limit of $1,500");
    second.unmount();
    watched = loaded(null);
    render(<Today />);
    expect(offer()).not.toBeInTheDocument();
    expect(screen.queryByText("Monitor this limit")).not.toBeInTheDocument();
  });
});

describe("Today: what to look at next", () => {
  it("says nothing changed only after every check passed, and what was checked", () => {
    render(<Today />);
    expect(next()).toHaveTextContent("No material change detected");
    expect(next()).toHaveTextContent(/prices, high risks, score drops and review dates/);
    expect(screen.queryByText("Getting started")).not.toBeInTheDocument();
  });

  it.each([
    ["no earlier score", { available: false }],
    ["an earlier score from other rules", { available: true, comparable: false, score_delta: null }],
  ])("with %s there is nothing to call unchanged", (_, report) => {
    q.changes = loaded(report);
    render(<Today />);
    expect(next()).toHaveTextContent("Nothing to compare with yet");
    expect(next()).not.toHaveTextContent("No material change");
  });

  it("a due plan comes before a setup step", () => {
    q.journey = loaded({});
    q.plans = loaded({
      plans: [{ id: "p1", status: "active", review_at: "2020-01-01T00:00:00Z", title: "T" }],
    });
    render(<Today />);
    expect(within(next()).getByRole("link")).toHaveAttribute("href", "/analyze?view=plan");
    expect(next()).toHaveTextContent("Needs attention: Review 1 saved plan");
  });

  it("a high risk shows even while the plans are missing", () => {
    q.plans = failed();
    q.insights = loaded({ portfolio_available: true, insights: [
      { severity: "watch", what_changed: "Minor." },
      { severity: "high", what_changed: "AAA is 50.0% of your invested money." },
    ] });
    render(<Today />);
    expect(next()).toHaveTextContent("A high risk to look at");
    expect(next()).toHaveTextContent("AAA is 50.0% of your invested money.");
    expect(next()).not.toHaveTextContent("Minor.");
    // A review may be due too, so the failed check is named next to the risk.
    expect(next()).toHaveTextContent("We could not check your saved plans.");
    fireEvent.click(within(next()).getByRole("button", { name: "Try again" }));
    expect(q.plans.refetch).toHaveBeenCalledTimes(1);
    expect(q.insights.refetch).not.toHaveBeenCalled();
  });

  it("does not name a failed check that could not have been more important", () => {
    q.journey = failed();
    q.insights = loaded({ portfolio_available: true, insights: [{ severity: "high", what_changed: "AAA." }] });
    render(<Today />);
    expect(next()).toHaveTextContent("A high risk to look at");
    expect(next()).not.toHaveTextContent("We could not check");
  });

  it("a score drop is shown once, not repeated beside the score", () => {
    q.changes = loaded({
      available: true, comparable: true, score_delta: -68, summary: "",
      top_negative_contributor: { label: "Concentration", points: -68 },
    });
    render(<Today />);
    expect(next()).toHaveTextContent("Your Health Score dropped");
    expect(screen.queryByText(/points since your last visit/)).not.toBeInTheDocument();
  });

  it("a small score move sits beside the score, in points", () => {
    q.changes = loaded({
      available: true, comparable: true, score_delta: 12, summary: "",
      top_positive_contributor: { label: "Diversification", points: 12 },
    });
    render(<Today />);
    expect(
      screen.getByText(/Up 12 points since your last visit, most from Diversification/),
    ).toBeInTheDocument();
    expect(next()).toHaveTextContent("No material change detected");
  });

  it("one point is one point", () => {
    q.changes = loaded({ available: true, comparable: true, score_delta: -1, summary: "", top_positive_contributor: null });
    render(<Today />);
    expect(screen.getByText(/Down 1 point since your last visit/)).toBeInTheDocument();
  });

  it("points a new user at their score, then at Risk Fit", () => {
    q.journey = loaded({});
    q.riskFit = loaded({ confirmed: true, risk_tolerance: null }); // an empty answer is no answer
    const { unmount } = render(<Today />);
    expect(within(next()).getByRole("link")).toHaveAttribute("href", "/analyze?view=overview");
    expect(screen.getByText("Getting started")).toBeInTheDocument();
    unmount();
    q.journey = loaded({ first_score_at: "x" });
    render(<Today />);
    expect(within(next()).getByRole("link", { name: /Set Risk Fit/ })).toHaveAttribute(
      "href", "/analyze?view=overview#risk-fit",
    );
  });
});

describe("Today: prices that are not all from one day", () => {
  beforeEach(() => {
    q.overview = loaded(mixedOverview("pf1", -0.1, "latest"));
  });
  const choose = (name: RegExp) => fireEvent.click(screen.getByRole("button", { name }));

  it("says so once, under the value, and calls nothing unchanged", () => {
    q.score = loaded({ ...SCORE, metrics: { confidence: "low" } });
    render(<Today />);
    expect(screen.getByRole("heading", { name: "Estimated net equity" })).toBeInTheDocument();
    expect(screen.queryByText(/Your data needs attention/)).not.toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "What to look at next" })).not.toBeInTheDocument();
  });

  it("still shows another real problem", () => {
    q.insights = loaded({ portfolio_available: true, insights: [{ severity: "high", what_changed: "AAA." }] });
    render(<Today />);
    expect(next()).toHaveTextContent("A high risk to look at");
  });

  it("keeps the latest figures on screen until the common close is there, then shows only that", () => {
    const { rerender } = render(<Today />);
    choose(/^Common close/);
    expect(screen.getByRole("status")).toHaveTextContent("Loading…");
    expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
    expect(screen.getByRole("button", { name: "Latest estimate" })).toHaveAttribute("aria-pressed", "true");

    atClose = loaded(mixedOverview("pf1", -0.1, "close"));
    rerender(<Today />);
    expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$24,870");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$1,987");
    expect(screen.queryByText("$25,000")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /^Common close/ })).toHaveAttribute("aria-pressed", "true");
    choose(/^Latest estimate/);
    expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
  });

  it("a common close that fails to load says so and can be asked for again", () => {
    render(<Today />);
    atClose = failed();
    choose(/^Common close/);
    expect(screen.getByText("We could not load those prices. Try again.")).toBeInTheDocument();
    expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
    choose(/^Common close/);
    expect(atClose.refetch).toHaveBeenCalledTimes(1);
  });
});

it("Today: a failed refresh keeps the last figures and says they are not new", () => {
  q.overview = { ...loaded(overviewOf("pf1", -0.1)), isError: true };
  render(<Today />);
  expect(screen.getByTestId("today-net-equity")).toHaveTextContent("$25,000");
  expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$2,000");
  expect(screen.getByText(/We could not check the prices again/)).toBeInTheDocument();
  fireEvent.click(screen.getByRole("button", { name: "Try again" }));
  expect(q.overview.refetch).toHaveBeenCalledTimes(1);
});

describe("Today: an account that is not complete", () => {
  it("shows the known part under its own name, the gaps, and the fix instead of a test", () => {
    q.overview = loaded(partialOverview("pf1", -0.1));
    render(<Today />);
    const value = screen.getByRole("region", { name: "Account value" });
    expect(value).toHaveTextContent("Known value");
    expect(within(value).getByTestId("today-net-equity")).toHaveTextContent("$25,000");
    expect(value).toHaveTextContent("3 of 5 holdings have a price, so this is not your net equity.");
    expect(value).toHaveTextContent("DDD No price found");
    expect(value).toHaveTextContent("AAA $90 put, Jan 15");
    expect(screen.getByRole("link", { name: "Fix in Holdings" })).toHaveAttribute(
      "href", "/portfolios/pf1/edit",
    );
    expect(screen.getAllByText("known part only")).toHaveLength(2); // the fall and the score
    expect(screen.getByRole("link", { name: /Health Score/ })).toHaveTextContent("known part only");
    expect(screen.queryByText(/of net equity/)).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Test a change" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/most you could accept losing/)).not.toBeInTheDocument();
    expect(screen.queryByText(/No material change/)).not.toBeInTheDocument();
  });

  it("hides the Health Score when its data is too thin, and says why", () => {
    q.score = loaded({ ...SCORE, metrics: { confidence: "low" } });
    render(<Today />);
    expect(screen.queryByTestId("dashboard-active-score")).not.toBeInTheDocument();
    expect(screen.getByText("Not enough data")).toBeInTheDocument();
    expect(next()).toHaveTextContent("Your data needs attention");
  });

  it("an old price is named beside the Health Score, which is there", () => {
    q.score = loaded({ ...SCORE, metrics: { confidence: "high" }, data_confidence: { stale: true } });
    render(<Today />);
    expect(screen.getByTestId("dashboard-active-score")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Health Score/ })).toHaveTextContent("uses an old price");
    expect(screen.queryByText("Not enough data")).not.toBeInTheDocument();
  });

  it("an account without a portfolio starts at the import page, with a labelled example", () => {
    Object.assign(ctx, { hasPortfolios: false, current: null, activePortfolioId: null });
    render(<Today />);
    expect(screen.getByRole("link", { name: "Create a portfolio" })).toHaveAttribute("href", "/portfolios/new");
    expect(screen.getByRole("link", { name: /example with made-up holdings/ })).toHaveAttribute(
      "href", "/demo-risk-check",
    );
  });

  it("a portfolio without holdings leads to its own edit page", () => {
    Object.assign(ctx, { current: { id: "pf1", name: "Book A", holdings: {} } });
    render(<Today />);
    expect(screen.getByRole("link", { name: "Add holdings" })).toHaveAttribute("href", "/portfolios/pf1/edit");
  });
});
