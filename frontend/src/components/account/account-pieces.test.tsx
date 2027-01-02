/** The shared account pieces, checked against Book 1 worked out by hand:
 *  AAA 10,000 + BBB 6,000 + CCC 4,000 + cash 5,000 = 25,000; a 10% fall loses
 *  1,000 + 600 + 400 = 2,000, which is 8% of 25,000. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { fromOlderServer, historyOf, mixedOverview, overviewOf, staleOverview } from "../../../e2e/support/account-book";
import { type AccountOverview, type AccountValueHistory, accountOverviewSchema } from "@/lib/account-schemas";
import { useScenario } from "@/lib/account-session";
import { pinClock } from "@/test-utils";

import { AccountHeadline } from "./account-headline";
import { KeepCurrent } from "@/components/simulate/test-a-change";
import { HoldingRows } from "./holding-rows";
import { PriceDays } from "./price-days";
import { ScenarioCheck } from "./scenario-check";
import { splitScenario } from "./scenario-split";
import { ValueChart } from "./value-chart";
import { coveredRanges, toPoints, toSegments } from "./value-series";

/** The section as a page shows it: with the move of the size the user chose. */
function Move({
  portfolioId = "pf1",
  answer = (id, shock) => overviewOf(id, shock),
}: {
  portfolioId?: string;
  answer?: (id: string, shock: number) => unknown;
}) {
  const { shockPct } = useScenario(portfolioId);
  const overview = accountOverviewSchema.parse(answer(portfolioId, shockPct));
  return (
    <ScenarioCheck portfolioId={portfolioId} overview={overview} failed={false} busy={false} onRetry={vi.fn()} />
  );
}
const limitOf = (limitUsd: number) =>
  sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd }));

const book1 = (shock = -0.1) => overviewOf("pf1", shock) as unknown as AccountOverview;
/** jsdom opens a <details> on click but leaves out its toggle event. */
function expand(summary: HTMLElement) {
  const details = summary.closest("details")!;
  details.open = true;
  fireEvent(details, new Event("toggle"));
}
const headline = (overview: AccountOverview) =>
  render(<AccountHeadline overview={overview} onRecheck={vi.fn()} rechecking={false} />);

pinClock("2026-12-21T12:00:00Z");

beforeEach(() => {
  sessionStorage.clear();
});

describe("the account value", () => {
  it("labels the price change with what it covers and its two dates", () => {
    headline(book1());
    const value = screen.getByRole("region", { name: "Account value" });
    expect(value).toHaveTextContent("Net equity");
    // 120 - 30 + 10 = 100, on 19,900 at the previous close.
    expect(value).toHaveTextContent("+$100 (+0.50%) since the Dec 16 close");
    expect(within(value).getByText(/Closing prices from Dec 17/)).toBeVisible();
    // The explanation is there, but it does not take the first screen.
    const how = within(value).getByText(/^The price change is for the holdings you have now/);
    expect(how).not.toBeVisible();
    fireEvent.click(within(value).getByText("How this is calculated"));
    expect(how).toBeVisible();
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
    expect(screen.queryByText(/since the/)).not.toBeInTheDocument();
    expect(screen.queryByText(/The price change is from/)).not.toBeInTheDocument();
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

describe("prices that are not all from one day", () => {
  const parse = (o: unknown) => accountOverviewSchema.parse(o);
  const value = () => screen.getByRole("region", { name: "Account value" });

  it("names the largest first, three at most, and all of them in the explanation", () => {
    const o = mixedOverview("pf1", -0.1, "latest");
    const off_session = [["EEE", 900], ["DDD", 800], ["CCC", 700], ["BBB", 600], ["AAA", 500]].map(
      ([ticker, market_value]) => ({ ticker, market_value, session: "2026-12-16" }),
    );
    headline(parse({ ...o, valuation: { ...o.valuation, timing: { ...o.valuation.timing, off_session } } }));
    expect(screen.getByText(/From another day/)).toHaveTextContent(
      "From another day: EEE (Dec 16), DDD (Dec 16), CCC (Dec 16) and 2 more.",
    );
    expect(screen.getByText(/^Priced on another day/)).toHaveTextContent("BBB (Dec 16), AAA (Dec 16).");
    // The server says it too, and once is enough.
    expect(value()).not.toHaveTextContent(/Prices are not all from|Read these figures as an estimate/);
    expect(value()).toHaveTextContent("The price change is for the holdings you have now.");
    expect(value()).not.toHaveTextContent("Closing prices from");
  });

  it("calls old prices old, and the amount an estimate", () => {
    headline(parse(staleOverview("pf1", -0.1)));
    expect(value()).toHaveTextContent("Estimated net equity");
    expect(value()).toHaveTextContent("The newest prices are from Dec 15, 2 market days ago.");
  });

  it("one common close is a value of that day, not an estimate", () => {
    headline(parse(mixedOverview("pf1", -0.1, "close")));
    expect(value()).toHaveTextContent("Net equity at the Dec 16 close");
    expect(value()).not.toHaveTextContent(/Estimated|different days/);
  });

  it("an older server that does not say which days gets no claim either way", () => {
    headline(parse(fromOlderServer(mixedOverview("pf1", -0.1, "latest"))));
    expect(value()).toHaveTextContent("Net equity$25,000");
    expect(value()).not.toHaveTextContent(/different days|Estimated/);
  });

  it("the Analyze summary says the same: an estimate, and no limit verdict", () => {
    const o = parse(mixedOverview("pf1", -0.1, "latest"));
    render(
      <>
        <PriceDays overview={o} />
        <KeepCurrent overview={o} limitUsd={1500} />
      </>,
    );
    expect(screen.getByText(/different days, Dec 16 to Dec 17/)).toBeInTheDocument();
    const keep = screen.getByTestId("keep-current");
    expect(keep).toHaveTextContent("you would lose $2,000. An estimate, because prices are from different days.");
    expect(keep).toHaveTextContent("Not checked against your $1,500 limit.");
    expect(keep).not.toHaveTextContent(/inside|over your|net equity/);
  });

  it("gives the count alone while the share is not known", () => {
    const o = mixedOverview("pf1", -0.1, "latest");
    headline(parse({
      ...o,
      valuation: {
        ...o.valuation, status: "partial", net_equity: null, valued_count: 3, holdings_count: 4,
        timing: { ...o.valuation.timing, same_session_share: null },
      },
    }));
    expect(value()).toHaveTextContent("Known value");
    expect(value()).toHaveTextContent("2 of 3 stocks and funds are from Dec 17.");
    expect(value()).not.toHaveTextContent("of their value");
  });

  it.each([
    ["mixed", (id: string, shock: number) => mixedOverview(id, shock, "latest"), "prices are from different days"],
    ["old", staleOverview, "the prices are old"],
  ])("with %s prices the loss is an estimate and the limit is not checked", (_, answer, why) => {
    limitOf(1500);
    render(<Move answer={answer} />);
    const move = screen.getByRole("region", { name: /If all your stocks/ });
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$2,000");
    expect(move).toHaveTextContent(`An estimate, because ${why}.`);
    expect(move).toHaveTextContent("Not checked against your limit of $1,500.");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
    expect(move).not.toHaveTextContent(/whole account|of net equity/);
    expect(screen.queryByLabelText(/accept losing/)).not.toBeInTheDocument();
  });

  it("a trade time is the oldest one used, so it is never given as the time of all", () => {
    const o = overviewOf("pf1", -0.1);
    headline(parse({
      ...o,
      valuation: { ...o.valuation, price_basis: "intraday", quote_time: "2026-12-18T15:05:00Z" },
    }));
    expect(value()).toHaveTextContent("Prices from Dec 18, 10:05 AM ET or later");
  });
});

describe("if all your stocks fell", () => {
  const limitInput = () => screen.getByLabelText(/most you could accept losing/);
  const setLimit = (amount: string) => {
    fireEvent.change(limitInput(), { target: { value: amount } });
    fireEvent.click(screen.getByRole("button", { name: "Set limit" }));
  };

  it("shows the loss, its share, and parts that add up to it", () => {
    render(<Move />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("If all your stocks fell 10%");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$2,000");
    expect(screen.getByText("8.0% of net equity")).toBeInTheDocument();
    const why = screen.getByText("Why");
    expect(why).toHaveTextContent("AAA is the largest part, −$1,000");
    expand(why);
    const rows = screen.getAllByRole("term").map((t) => `${t.textContent} ${t.nextElementSibling!.textContent}`);
    expect(rows).toEqual(["AAA −$1,000", "BBB −$600", "CCC −$400", "Cash and loan $0", "Total −$2,000"]);
    expect(screen.getByRole("link", { name: "Test a change" })).toHaveAttribute(
      "href", "/analyze?view=stress#test-a-change",
    );
  });

  it("says over or under in words when amounts are hidden", () => {
    sessionStorage.setItem("mm:account:hide-amounts", "true");
    limitOf(1800);
    const { unmount } = render(<Move />);
    expect(screen.getByTestId("limit-status").textContent).toBe("Over your limit");
    unmount();
    limitOf(2500);
    render(<Move />);
    expect(screen.getByTestId("limit-status").textContent).toBe("Under your limit");
  });

  it("gives no verdict and suggests no number until the user sets a limit", () => {
    render(<Move />);
    expect(limitInput()).toHaveValue("");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it.each([
    ["1800", "$200 over your limit of $1,800"],
    ["2,000", "Exactly at your limit of $2,000"],
    ["$2,500", "$500 left under your limit of $2,500"],
  ])("compares the loss with the user's own limit of %s", (typed, words) => {
    render(<Move />);
    setLimit(typed);
    expect(screen.getByTestId("limit-status")).toHaveTextContent(words);
    expect(screen.getByRole("button", { name: "Change your loss limit" })).toHaveFocus();
  });

  it.each(["", "0", "-5", "abc"])("refuses %j as a limit", (typed) => {
    render(<Move />);
    setLimit(typed);
    expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount above zero.");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it("a limit belongs to one move and one portfolio", () => {
    const { unmount } = render(<Move />);
    setLimit("1800");
    unmount();
    const other = render(<Move portfolioId="pf2" />);
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
    other.unmount();
    render(<Move />);
    expect(screen.getByTestId("limit-status")).toBeInTheDocument();
    fireEvent.change(screen.getByLabelText("Size of the move"), { target: { value: "-0.2" } });
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("−$4,000");
    expect(screen.queryByTestId("limit-status")).not.toBeInTheDocument();
  });

  it("keeps a move chosen elsewhere, and asks for no loss limit on a rise", () => {
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: 0.1, limitUsd: null }));
    render(<Move />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("If all your stocks rose 10%");
    expect(screen.getByTestId("scenario-pnl")).toHaveTextContent("+$2,000");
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
        <Move />
        <HoldingRows overview={o} scenarioFailed={false} />
      </>,
    );
    screen.getAllByRole("button", { expanded: false }).forEach((b) => fireEvent.click(b));
    expand(screen.getByText("Why"));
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

  it("says when nothing was recorded, and why", () => {
    render(<ValueChart history={points(
      ["2026-09-01", 1], ["2026-10-01", 1], ["2026-11-01", 2], ["2026-11-03", 3], ["2026-12-01", 4], ["2026-12-17", 5],
    )} />);
    expect(screen.getByText(/so it is not your return/)).toHaveTextContent(
      "No values were recorded between Nov 3 and Dec 1 or between Dec 1 and Dec 17, or in 2 earlier stretches. " +
        "We record one when you visit and every holding has a price.",
    );
  });

  it("says nothing about gaps when there are none", () => {
    render(<ValueChart history={points(["2026-12-15", 1], ["2026-12-17", 2])} />);
    expect(screen.queryByText(/No values were recorded/)).not.toBeInTheDocument();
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
    render(<HoldingRows overview={o} scenarioFailed={false} />);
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
    render(<HoldingRows overview={o} scenarioFailed={false} />);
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
    render(<HoldingRows overview={partial} scenarioFailed={false} />);
    const rows = screen.getAllByRole("button", { expanded: false }).map((b) => b.textContent!);
    expect(rows.at(-1)).toMatch(/^DDDNo price foundNot known/);
    expect(rows.at(-1)).not.toContain("$0");
  });
});
