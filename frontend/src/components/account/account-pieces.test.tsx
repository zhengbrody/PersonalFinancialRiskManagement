/** The shared account pieces, checked against Book 1 worked out by hand:
 *  AAA 10,000 + BBB 6,000 + CCC 4,000 + cash 5,000 = 25,000; a 10% fall loses
 *  1,000 + 600 + 400 = 2,000, which is 8% of 25,000. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { historyOf, overviewOf } from "../../../e2e/support/account-book";
import type { AccountOverview, AccountValueHistory } from "@/lib/account-schemas";
import { pinClock } from "@/test-utils";

const asked: number[] = [];
vi.mock("@/lib/account-queries", async (original) => ({
  ...(await original<typeof import("@/lib/account-queries")>()),
  useAccountOverview: (id: string, shock: number) => {
    asked.push(shock);
    return { data: overviewOf(id, shock), isPending: false, isError: false, isFetching: false };
  },
}));

import { AccountHeadline } from "./account-headline";
import { HoldingRows } from "./holding-rows";
import { ScenarioCheck } from "./scenario-check";
import { splitScenario } from "./scenario-split";
import { ValueChart } from "./value-chart";
import { coveredRanges, toPoints, toSegments } from "./value-series";

const book1 = (shock = -0.1) => overviewOf("pf1", shock) as unknown as AccountOverview;
const headline = (overview: AccountOverview) =>
  render(<AccountHeadline overview={overview} onRecheck={vi.fn()} rechecking={false} />);

pinClock("2026-12-21T12:00:00Z");

beforeEach(() => {
  sessionStorage.clear();
  asked.length = 0;
});

describe("the account value", () => {
  it("labels the price change with what it covers and its two dates", () => {
    headline(book1());
    const value = screen.getByRole("region", { name: "Account value" });
    expect(value).toHaveTextContent("Net equity");
    // 120 - 30 + 10 = 100, on 19,900 at the previous close.
    expect(value).toHaveTextContent("+$100 (+0.50%)");
    expect(value).toHaveTextContent("Since previous close · current holdings · Dec 16 to Dec 17");
    expect(value).toHaveTextContent("Closing prices from Dec 17");
  });

  it("shows what the server says about the figures, for a whole and a partial value", () => {
    const coin =
      "Crypto trades every day. It is valued on the same date as your stocks, at its latest trade or its end-of-day price (UTC), so weekend moves show up on the next market day.";
    const o = { ...book1(), notes: [coin] };
    const { unmount } = headline(o);
    expect(screen.getByRole("list", { name: "About these figures" })).toHaveTextContent(coin);
    unmount();

    headline({
      ...o,
      valuation: { ...o.valuation, status: "partial", net_equity: null, valued_count: 2 },
    });
    expect(screen.getByRole("list", { name: "About these figures" })).toHaveTextContent(coin);
  });

  it("shows no price change when it could not be verified", () => {
    const o = book1();
    headline({ ...o, price_change: { ...o.price_change, amount_usd: null, pct: null } });
    expect(screen.queryByText(/previous close/)).not.toBeInTheDocument();
    expect(screen.queryByText(/\+\$0/)).not.toBeInTheDocument();
  });

  it("a partial value says the loan is still to come off", () => {
    const o = book1();
    headline({
      ...o,
      valuation: { ...o.valuation, status: "partial", net_equity: null, margin_loan: 3000, valued_count: 2 },
    });
    expect(screen.getByRole("region", { name: "Account value" })).toHaveTextContent(
      "It includes your cash and does not take off your loan.",
    );
  });
});

describe("if all your stocks fell", () => {
  const limitInput = () => screen.getByLabelText(/most you could accept losing/);
  const setLimit = (amount: string) => {
    fireEvent.change(limitInput(), { target: { value: amount } });
    fireEvent.click(screen.getByRole("button", { name: "Set limit" }));
  };

  it("shows the loss, its share, and parts that add up to it", () => {
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("If all your stocks fell 10%");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$2,000");
    expect(screen.getByText("8.0% of net equity")).toBeInTheDocument();
    const rows = within(screen.getByText("Why").parentElement!).getAllByRole("term")
      .map((t) => `${t.textContent} ${t.nextElementSibling!.textContent}`);
    expect(rows).toEqual([
      "AAA · largest drag −$1,000", "BBB −$600", "CCC −$400", "Cash and loan $0", "Total −$2,000",
    ]);
    expect(screen.getByRole("link", { name: "Test a change" })).toHaveAttribute(
      "href", "/analyze?view=stress#test-a-change",
    );
  });

  it("says over or under in words when amounts are hidden", () => {
    sessionStorage.setItem("mm:account:hide-amounts", "true");
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd: 1800 }));
    const { unmount } = render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByTestId("limit-status").textContent).toBe("Over your limit");
    unmount();
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd: 2500 }));
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByTestId("limit-status").textContent).toBe("Under your limit");
  });

  it("gives no verdict and suggests no number until the user sets a limit", () => {
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(limitInput()).toHaveValue("");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it.each([
    ["1800", "$200 over your limit of $1,800"],
    ["2,000", "Exactly at your limit of $2,000"],
    ["$2,500", "$500 left under your limit of $2,500"],
  ])("compares the loss with the user's own limit of %s", (typed, words) => {
    render(<ScenarioCheck portfolioId="pf1" />);
    setLimit(typed);
    expect(screen.getByTestId("limit-status")).toHaveTextContent(words);
    expect(screen.getByRole("button", { name: "Change your loss limit" })).toHaveFocus();
  });

  it.each(["", "0", "-5", "abc"])("refuses %j as a limit", (typed) => {
    render(<ScenarioCheck portfolioId="pf1" />);
    setLimit(typed);
    expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount above zero.");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it("a limit belongs to one move and one portfolio", () => {
    const { unmount } = render(<ScenarioCheck portfolioId="pf1" />);
    setLimit("1800");
    unmount();
    const other = render(<ScenarioCheck portfolioId="pf2" />);
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
    other.unmount();
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByTestId("limit-status")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Size of the move"), { target: { value: "-0.2" } });
    expect(asked.at(-1)).toBe(-0.2);
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$4,000");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it("keeps a move chosen elsewhere, and asks for no loss limit on a rise", () => {
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: 0.1, limitUsd: null }));
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("If all your stocks rose 10%");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("+$2,000");
    expect(screen.queryByText(/largest drag/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText(/accept losing/)).not.toBeInTheDocument();
  });

  it("explains nothing when the parts do not add up", () => {
    expect(splitScenario({ ...book1().scenario!, pnl_usd: -2100 })).toBeNull();
  });

  it("puts rounding differences in the rest, so the column still adds up", () => {
    const { rows, total } = splitScenario({
      ...book1().scenario!, pnl_usd: -1.5,
      contributions: [0, 1, 2].map((i) => ({ ticker: `T${i}`, pnl_usd: -0.5 })),
    })!;
    expect(rows.reduce((a, r) => a + r.usd, 0)).toBe(total);
  });
});

describe("hidden amounts", () => {
  it("leaves no dollar figure in text, labels, the chart or its readout", () => {
    sessionStorage.setItem("mm:account:hide-amounts", "true");
    const o = book1();
    const { container } = render(
      <>
        <AccountHeadline overview={o} onRecheck={vi.fn()} rechecking={false} />
        <ValueChart history={historyOf("pf1") as AccountValueHistory} />
        <ScenarioCheck portfolioId="pf1" />
        <HoldingRows overview={o} scenario={o} scenarioFailed={false} />
      </>,
    );
    screen.getAllByRole("button", { expanded: false }).forEach((b) => fireEvent.click(b));
    // A share's market price is public; everything else in dollars is the user's.
    const text = container.innerHTML.replaceAll("$100.00", "");
    expect(text).not.toMatch(/\$\s?\d/);
    expect(text).not.toMatch(/25,000|2,000|10,000/);
    expect(text).not.toMatch(/\d at /); // how many shares
    expect(screen.getByRole("slider")).toHaveAttribute("aria-valuetext", "Dec 17, amount hidden");
    expect(screen.getByRole("button", { name: "Hide amounts" })).toHaveAttribute("aria-pressed", "true");
  });
});

describe("the value chart", () => {
  const points = (...days: [string, number, number?][]) =>
    ({
      portfolio_id: "pf1", omitted_incomplete: 0,
      points: days.map(([d, net_equity, flow]) => ({ at: `${d}T12:00:00Z`, net_equity, net_flow_usd: flow ?? null })),
    }) as AccountValueHistory;

  it("one record is a start, not a line", () => {
    render(<ValueChart history={points(["2026-12-17", 25000])} />);
    expect(screen.getByText("Tracking started Dec 17")).toBeInTheDocument();
    expect(screen.queryByRole("slider")).not.toBeInTheDocument();
  });

  it("does not join records more than a week apart", () => {
    const runs = toSegments(toPoints(points(["2026-12-01", 1], ["2026-12-03", 2], ["2026-12-15", 3])));
    expect(runs.map((r) => r.length)).toEqual([2, 1]);
  });

  it("offers only ranges the records reach back to", () => {
    expect(coveredRanges(toPoints(points(["2026-12-15", 1], ["2026-12-17", 2])))).toEqual([]);
    // Nine days of records: a week, but not a month.
    expect(
      coveredRanges(toPoints(points(["2026-12-08", 1], ["2026-12-14", 2], ["2026-12-17", 3]))),
    ).toEqual(["1W", "All"]);
    expect(coveredRanges(toPoints(historyOf("pf1") as AccountValueHistory))).toEqual(["1W", "1M", "3M", "All"]);
  });

  it("moves by keyboard and reads out the date, the amount and a deposit", () => {
    render(<ValueChart history={points(["2026-12-10", 100], ["2026-12-14", 2300, 2000], ["2026-12-17", 2400])} />);
    const chart = screen.getByRole("slider");
    expect(chart).toHaveAttribute("aria-valuetext", "Dec 17, $2,400");
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(chart).toHaveAttribute("aria-valuetext", "Dec 14, $2,300, deposit of $2,000 recorded");
    fireEvent.keyDown(chart, { key: "Home" });
    fireEvent.keyDown(chart, { key: "ArrowLeft" });
    expect(chart).toHaveAttribute("aria-valuetext", "Dec 10, $100");
    expect(screen.getAllByTestId("flow-mark")).toHaveLength(1);
    expect(screen.getByText(/so it is not your return/)).toBeInTheDocument();
  });

  it("says when records were left out", () => {
    render(<ValueChart history={{ ...points(["2026-12-17", 1]), omitted_incomplete: 2 }} />);
    expect(screen.getByText(/2 records are left out because part of the account had no price/)).toBeInTheDocument();
  });
});

describe("holding rows", () => {
  it("switches between the price change and the part in the same move", () => {
    const o = book1();
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    const aaa = screen.getByRole("button", { name: /^AAA/ });
    expect(aaa).toHaveTextContent("40.0% of assets"); // 10,000 / 25,000
    expect(aaa).toHaveTextContent("$10,000");
    expect(aaa).toHaveTextContent("+$120 (+1.21%)"); // 120 / 9,880
    expect(screen.getByRole("button", { name: /^BBB/ })).toHaveTextContent("−$30 (−0.50%)");
    fireEvent.click(screen.getByRole("button", { name: "If stocks fell 10%" }));
    expect(aaa).toHaveTextContent("−$1,000");
    expect(screen.getByText("Cash").closest("li")).toHaveTextContent("20.0% of assets$5,000");
  });

  it("opens a row to its source, price date, risk and a way to test a change", () => {
    const o = book1();
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    fireEvent.click(screen.getByRole("button", { name: /^AAA/ }));
    const row = screen.getByRole("button", { name: /^AAA/ }).closest("li")!;
    expect(row).toHaveTextContent("100 at $100.00");
    expect(row).toHaveTextContent("Price fromMassive");
    expect(row).toHaveTextContent("Price dateDec 17");
    expect(row).toHaveTextContent("−$1,000, 50% of the total");
    expect(within(row).getByRole("link", { name: "Test a change" })).toBeVisible();
  });

  it("an unpriced holding is named as unknown, never zero", () => {
    const o = book1();
    const gap = {
      ...o.positions[0], ticker: "DDD", price: null, price_as_of: null, source: null, market_value: null,
      weight: null, price_change_usd: null, price_change_pct: null, scenario_pnl_usd: null, gap: "no_price" as const,
    };
    const partial = { ...o, positions: [gap, ...o.positions] };
    render(<HoldingRows overview={partial} scenario={partial} scenarioFailed={false} />);
    const rows = screen.getAllByRole("button", { expanded: false }).map((b) => b.textContent!);
    expect(rows.at(-1)).toMatch(/^DDDNo price foundNot known/);
    expect(rows.at(-1)).not.toContain("$0");
  });
});
