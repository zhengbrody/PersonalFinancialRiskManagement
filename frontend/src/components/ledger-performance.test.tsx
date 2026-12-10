import { beforeEach, describe, expect, it, vi } from "vitest";
import { render, screen, within } from "@testing-library/react";

const query: { data: unknown; isLoading: boolean } = { data: undefined, isLoading: false };
vi.mock("@/lib/ledger", () => ({ useLedgerPerformance: () => query }));

import { LedgerPerformanceCard } from "./ledger-performance";

const ACCOUNT = {
  available: true,
  reasons: [],
  mismatched: [],
  ledger_cash: 100,
  saved_cash: 100,
  since: "2024-01-05",
  net_contributions: 10000,
  gain: 1234,
  period_return: 0.1234,
  annualized_return: 0.061,
};
const REALIZED = {
  years: [
    { year: 2025, stocks: 500, options: -80, total: 420 },
    { year: 2024, stocks: 0, options: 30, total: 30 },
  ],
  excluded: [] as { name: string; reason: string }[],
};
const withheld = (over: object) => ({
  ...ACCOUNT, available: false, gain: null, period_return: null, annualized_return: null, ...over,
}); // prettier-ignore

function show(account: object = ACCOUNT, realized: object = REALIZED) {
  query.data = { account, realized };
  render(<LedgerPerformanceCard portfolioId="pf1" />);
}

beforeEach(() => {
  query.data = undefined;
  query.isLoading = false;
});

describe("LedgerPerformanceCard", () => {
  it("states the gain, since when, on how much, and what it assumes", () => {
    show();
    expect(screen.getByText("+$1,234")).toBeInTheDocument();
    expect(screen.getByText("(+12.3%)")).toBeInTheDocument();
    const line = screen.getByText(/since 2024-01-05/);
    expect(line).toHaveTextContent("after $10,000 of your own money put in · about +6.1% a year");
    expect(screen.getByText(/assumes your saved history covers the whole life/)).toBeInTheDocument();
  });

  it("shows a loss as a loss, and money taken out as that", () => {
    show({ ...ACCOUNT, gain: -50, period_return: -0.005, net_contributions: -200 });
    expect(screen.getByText("−$50")).toBeInTheDocument();
    expect(screen.getByText("(−0.5%)")).toBeInTheDocument();
    expect(screen.getByText(/since/)).toHaveTextContent("after $200 of your own money taken out");
  });

  it("does not give a yearly figure for a part year", () => {
    show({ ...ACCOUNT, annualized_return: null });
    expect(screen.queryByText(/a year/)).not.toBeInTheDocument();
  });

  it.each([
    ["no_deposits", /shows no deposits/],
    ["shares_transferred", /Shares were moved in or out/],
    ["cash_not_stated", /do not state an amount/],
    ["holdings_differ", /don't match for A, B, C, D, E and 1 more/],
    ["cash_differs", /ends with −\$40 in cash, but this portfolio says \$250/],
    ["not_priced", /could not be priced/],
    ["no_equity", /owes as much as it holds/],
    ["too_short", /less than a month/],
    ["no_single_answer", /one clear answer/],
  ])("%s: says why there is no return, and shows no number for it", (reason, text) => {
    show(
      withheld({
        reasons: [reason],
        mismatched: ["A", "B", "C", "D", "E", "F"],
        ledger_cash: -40,
        saved_cash: 250,
      }),
      { years: [], excluded: [] },
    );
    expect(screen.getByText(/can't be worked out yet/)).toBeInTheDocument();
    expect(screen.getByRole("listitem")).toHaveTextContent(text);
    expect(screen.queryByText(/%/)).not.toBeInTheDocument();
  });

  it("lists realized gains by year, signed, stocks apart from options", () => {
    show();
    const row = within(screen.getByRole("row", { name: /^2025/ }));
    expect(row.getAllByRole("cell").map((c) => c.textContent)).toEqual(["+$500", "−$80", "+$420"]);
    const old = within(screen.getByRole("row", { name: /^2024/ }));
    expect(old.getAllByRole("cell").map((c) => c.textContent)).toEqual(["$0", "+$30", "+$30"]);
    expect(screen.getByText(/not a tax figure/)).toBeInTheDocument();
  });

  it("names what was left out of the gains", () => {
    show(ACCOUNT, { ...REALIZED, excluded: [{ name: "TSLA", reason: "cost_unknown" }] });
    expect(screen.getByText(/Not included/)).toHaveTextContent("received: TSLA.");
  });

  it("tells nothing sold apart from sales that could not be worked out", () => {
    show(ACCOUNT, { years: [], excluded: [] });
    expect(screen.getByText(/has been sold yet/)).toBeInTheDocument();
    expect(screen.queryByText(/Not included/)).not.toBeInTheDocument();
  });

  it("does not say nothing was sold when a sale was left out", () => {
    show(ACCOUNT, { years: [], excluded: [{ name: "TSLA", reason: "cost_unknown" }] });
    expect(screen.queryByText(/has been sold yet/)).not.toBeInTheDocument();
    expect(screen.getByText(/None of your sales could be worked out/)).toBeInTheDocument();
  });

  it("says so when it could not be worked out, and nothing while loading", () => {
    render(<LedgerPerformanceCard portfolioId="pf1" />);
    expect(screen.getByRole("alert")).toHaveTextContent("could not be worked out right now");
    query.isLoading = true;
    render(<LedgerPerformanceCard portfolioId="pf1" />);
    expect(screen.getAllByRole("alert")).toHaveLength(1);
  });
});
