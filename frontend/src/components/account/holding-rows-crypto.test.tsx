/** A coin in the account: named by the server's coin name, labelled Crypto,
 *  its fraction of a coin and fraction-of-a-cent price shown in full, inside
 *  the price move, and with no company research link. */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen, within } from "@testing-library/react";
import { overviewOf, partialOverview } from "../../../e2e/support/account-book";
import { accountOverviewSchema, type AccountOverview } from "@/lib/account-schemas";

vi.mock("@/lib/account-queries", async (original) => ({
  ...(await original<typeof import("@/lib/account-queries")>()),
  useAccountOverview: (id: string, shock: number) => ({
    data: (reshape ?? withCoins)(overviewOf(id, shock) as unknown as AccountOverview),
    isPending: false,
    isError: false,
    isFetching: false,
  }),
}));

import { HoldingRows } from "./holding-rows";
import { AccountSummary } from "@/components/simulate/account-summary";
import { holdingName, positionName } from "./names";
import { ScenarioCheck } from "./scenario-check";
import { KeepCurrent } from "@/components/simulate/test-a-change";
import { KnownParts } from "@/components/simulate/known-parts";

type Position = AccountOverview["positions"][number];

const coin = (over: Partial<Position>): Position => ({
  ticker: "BTC-USD",
  kind: "equity",
  asset_class: "crypto",
  display_name: "Bitcoin",
  display_symbol: "BTC",
  quantity: 0.00012345,
  price: 97123.45,
  price_as_of: "2026-12-17",
  source: "yfinance",
  market_value: 11.99,
  weight: 0.0005,
  price_change_usd: 0.2,
  price_change_pct: 0.017,
  scenario_pnl_usd: -1.2,
  gap: null,
  ...over,
});

const SHIB = coin({
  ticker: "SHIB-USD", display_name: "Shiba Inu", display_symbol: "SHIB",
  quantity: 15_000_000, price: 0.0000123, market_value: 184.5,
});

function withCoins(o: AccountOverview, coins: Position[] = [coin({}), SHIB]): AccountOverview {
  return { ...o, positions: [...o.positions, ...coins] };
}

const plain = () => overviewOf("pf1", -0.1) as unknown as AccountOverview;

/** Set by a test to shape the account differently; cleared before each test. */
let reshape: ((o: AccountOverview) => AccountOverview) | null = null;

beforeEach(() => {
  sessionStorage.clear();
  reshape = null;
});

function openRow(name: RegExp) {
  const button = screen.getByRole("button", { name });
  fireEvent.click(button);
  return button.closest("li")!;
}

describe("a coin holding", () => {
  it("is named by the server's coin name and labelled Crypto", () => {
    const o = withCoins(plain());
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    const btc = screen.getByRole("button", { name: /^Bitcoin \(BTC\) Crypto/ });
    expect(within(btc).getByText("Crypto")).toBeInTheDocument();
    // A stock gets no label.
    expect(within(screen.getByRole("button", { name: /^AAA/ })).queryByText("Crypto")).toBeNull();
  });

  it("shows a fraction of a coin and a fraction-of-a-cent price in full", () => {
    const o = withCoins(plain());
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    expect(openRow(/^Bitcoin/)).toHaveTextContent("0.00012345 at $97,123.45");
    const shib = openRow(/^Shiba Inu/);
    expect(shib).toHaveTextContent("15,000,000 at $0.0000123");
    expect(shib).not.toHaveTextContent("$0.00 ");
    // A stock keeps its four decimals and cents.
    expect(openRow(/^AAA/)).toHaveTextContent("100 at $100.00");
  });

  it("has no company research link, while a stock keeps it", () => {
    const o = withCoins(plain());
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    const btc = openRow(/^Bitcoin/);
    expect(within(btc).queryByRole("link", { name: "Price history and facts" })).toBeNull();
    expect(within(btc).getByRole("link", { name: "Test a change" })).toBeInTheDocument();
    const aaa = openRow(/^AAA/);
    expect(within(aaa).getByRole("link", { name: "Price history and facts" })).toHaveAttribute(
      "href",
      "/research?ticker=AAA",
    );
  });

  it("is still a coin when an older server sends no asset class", () => {
    const o = withCoins(plain(), [coin({ asset_class: "security", display_name: null, display_symbol: null })]);
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    const btc = openRow(/^Bitcoin \(BTC\) Crypto/);
    expect(within(btc).queryByRole("link", { name: "Price history and facts" })).toBeNull();
  });

  it("says coins move with stocks in the price move", () => {
    const o = withCoins(plain());
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    expect(screen.getByRole("button", { name: "If stocks and coins fell 10%" })).toBeInTheDocument();
    expect(openRow(/^Bitcoin/)).toHaveTextContent("If all your stocks and coins fell 10%");
  });

  it("leaves a coin-free account's wording as it was", () => {
    const o = plain();
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    expect(screen.getByRole("button", { name: "If stocks fell 10%" })).toBeInTheDocument();
  });

  it("leaves out a coin that has no value, because it is not in the move", () => {
    const unsupported = coin({
      ticker: "FOO-USD", display_name: null, display_symbol: null, price: null,
      market_value: null, weight: null, price_change_usd: null, price_change_pct: null,
      scenario_pnl_usd: null, gap: "unsupported_asset",
    });
    const o = withCoins(plain(), [unsupported]);
    render(<HoldingRows overview={o} scenario={o} scenarioFailed={false} />);
    expect(screen.getByRole("button", { name: "If stocks fell 10%" })).toBeInTheDocument();
  });
});

describe("what is known when a holding has no value", () => {
  it("names coins among the valued holdings only when one is valued", () => {
    const o = withCoins(partialOverview("pf1", -0.1) as unknown as AccountOverview, [coin({})]);
    const gaps = o.valuation.gaps;
    const { unmount } = render(<KnownParts overview={o} gaps={gaps} />);
    expect(screen.getByRole("status")).toHaveTextContent("If only the valued stocks, funds and coins fell 10%");
    unmount();
    render(<KnownParts overview={partialOverview("pf1", -0.1) as unknown as AccountOverview} gaps={gaps} />);
    expect(screen.getByRole("status")).toHaveTextContent("If only the valued stocks and funds fell 10%");
  });
});

describe("the price move with coins", () => {
  it("asks about stocks and coins", () => {
    render(<ScenarioCheck portfolioId="pf1" />);
    expect(screen.getByRole("heading", { level: 2 })).toHaveTextContent("If all your stocks and coins fell 10%");
  });
});

describe("keep current, with coins", () => {
  it("names coins in the move, and leaves a coin-free account as it was", () => {
    const { unmount } = render(<KeepCurrent overview={withCoins(plain())} limitUsd={null} />);
    expect(screen.getByTestId("keep-current")).toHaveTextContent(
      /^Keep current: if every stock, fund and coin fell 10%, you would lose/,
    );
    unmount();
    render(<KeepCurrent overview={plain()} limitUsd={null} />);
    expect(screen.getByTestId("keep-current")).toHaveTextContent(/^Keep current: if every stock and fund fell 10%/);
  });
});

describe("names", () => {
  it("names a coin pair wherever only the ticker is known, and leaves the fund alone", () => {
    expect(holdingName("ETH-USD")).toBe("Ethereum (ETH)");
    expect(holdingName("ETH")).toBe("ETH");
    expect(holdingName("PEPE-USD")).toBe("PEPE-USD");
    expect(positionName(coin({ ticker: "XRP-USD", display_name: "XRP", display_symbol: "XRP" }))).toBe("XRP");
    // The server's name wins when it sends one.
    expect(positionName(coin({ ticker: "ABC-USD", display_name: "Alpha Coin", display_symbol: "ABC" }))).toBe(
      "Alpha Coin (ABC)",
    );
    expect(positionName(coin({ ticker: "ABC-USD", display_name: null, display_symbol: null }))).toBe("ABC-USD");
  });
});

describe("the overview schema", () => {
  it("reads the coin fields, and an older server's rows as securities", () => {
    const raw = overviewOf("pf1", -0.1) as unknown as Record<string, unknown>;
    const old = accountOverviewSchema.parse(raw);
    expect(old.positions[0].asset_class).toBe("security");
    expect(old.positions[0].display_name).toBeUndefined();
    const withCoin = accountOverviewSchema.parse({
      ...raw,
      positions: [{ ...(raw.positions as object[])[0], ticker: "BTC-USD", asset_class: "crypto", display_name: "Bitcoin", display_symbol: "BTC" }],
    });
    expect(withCoin.positions[0]).toMatchObject({ asset_class: "crypto", display_name: "Bitcoin", display_symbol: "BTC" });
    expect(() =>
      accountOverviewSchema.parse({ ...raw, positions: [{ ...(raw.positions as object[])[0], asset_class: "fund" }] }),
    ).toThrow();
  });
});

describe("the main driver on the account summary", () => {
  const leading = (ticker: string) => (o: AccountOverview): AccountOverview => {
    const w = withCoins(o);
    const scenario = w.scenario!;
    return { ...w, scenario: { ...scenario, contributions: [{ ticker, pnl_usd: -5000 }, ...scenario.contributions] } };
  };

  it("names a coin by name", () => {
    reshape = leading("BTC-USD");
    render(<AccountSummary portfolioId="pf1" />);
    expect(screen.getByText(/Bitcoin \(BTC\), −\$5,000 of it/)).toBeInTheDocument();
  });

  it("leaves a stock's ticker as it is", () => {
    reshape = leading("AAA");
    render(<AccountSummary portfolioId="pf1" />);
    expect(screen.getByText(/AAA, −\$5,000 of it/)).toBeInTheDocument();
  });
});
