/**
 * The whole path a signed-in user takes: the real form, request builder, hooks
 * and result, with only fetch replaced. Expected figures are worked out by hand
 * from AAA $10,000, BBB $6,000, CCC $4,000 and $5,000 cash.
 */

import { beforeEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import {
  BOOK,
  type Book,
  type CompareBody,
  GAP_BOOK,
  LOAN_BOOK,
  compare,
  incompleteError,
  overview,
  portfolioRow,
  savedPlan,
} from "../../../e2e/support/simulate-fixtures";
import scoreWithoutReturns from "./__fixtures__/score-without-returns.json";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u1" }, accessToken: "t", configured: true }),
}));
vi.mock("@/lib/analytics", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/analytics")>()),
  track: vi.fn(),
}));

import { ResearchTestDrawer } from "@/components/research-test-drawer";
import { track } from "@/lib/analytics";
import { PortfolioProvider, usePortfolioContext } from "@/lib/portfolio-context";
import { pinClock } from "@/test-utils";
import { TestAChange } from "./test-a-change";

type Reply = { status?: number; data?: unknown; error?: { code: string; message: string; details?: object } };
const server = {
  books: [BOOK] as Book[],
  calls: [] as { method: string; path: string; query: string; body: CompareBody | null }[],
  compare: null as ((body: CompareBody) => Reply | Promise<Reply>) | null,
  save: null as (() => Reply) | null,
  check: null as (() => Reply) | null,
  overview: null as (() => Reply) | null,
};
const sent = (path: string) => server.calls.filter((c) => c.path.startsWith(path));
const ran = () => sent("/api/v1/account/compare").filter((c) => c.path.endsWith("/compare"));
let last: ReturnType<typeof compare>;

function answer(method: string, url: URL, body: CompareBody | null): Reply | Promise<Reply> {
  const path = url.pathname;
  if (path === "/api/v1/portfolios/me") {
    return { data: { user_id: "u1", email: null, portfolios: server.books.map((b, i) => portfolioRow(b, i === 0)) } };
  }
  const activate = /^\/api\/v1\/portfolios\/(.+)\/activate$/.exec(path);
  if (activate) {
    server.books = [...server.books].sort((a) => (a.id === activate[1] ? -1 : 1));
    return { data: portfolioRow(server.books[0]) };
  }
  const book = server.books.find((b) => b.id === (body?.expected_portfolio_id ?? url.searchParams.get("expected_portfolio_id")));
  if (path === "/api/v1/account/overview") {
    return server.overview?.() ?? { data: overview(book!, Number(url.searchParams.get("shock_pct"))) };
  }
  if (path === "/api/v1/account/compare") {
    if (server.compare) return server.compare(body!);
    if (book!.gaps) return { status: 422, error: incompleteError(book!) };
    last = compare(book!, body!);
    return { data: last };
  }
  if (path.endsWith("/save")) return server.save?.() ?? { data: savedPlan(last) };
  if (path.startsWith("/api/v1/account/plans/")) return server.check?.() ?? { data: savedPlan(last) };
  // What the score endpoint does with holdings and no returns: made-up history.
  if (path === "/api/v1/risk/score") return { data: scoreWithoutReturns };
  return { data: method === "GET" ? {} : { updated: true } };
}

const invalidated = () =>
  vi.mocked(QueryClient.prototype.invalidateQueries).mock.calls.map(([filters]) => filters?.queryKey);

pinClock("2026-12-21T12:00:00Z");

beforeEach(() => {
  vi.spyOn(QueryClient.prototype, "invalidateQueries");
  Object.assign(server, { books: [BOOK], calls: [], compare: null, save: null, check: null, overview: null });
  vi.mocked(track).mockClear();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (input: string, init?: RequestInit) => {
      const url = new URL(String(input), "http://test.local");
      const body = init?.body ? JSON.parse(String(init.body)) : null;
      server.calls.push({ method: init?.method ?? "GET", path: url.pathname, query: url.search, body });
      const r = await answer(init?.method ?? "GET", url, body);
      return new Response(
        JSON.stringify({ data: r.data ?? null, error: r.error ?? null, meta: { request_id: "t" } }),
        { status: r.status ?? 200, headers: { "Content-Type": "application/json" } },
      );
    }),
  );
});

function Switcher() {
  const { list, switchPortfolio, pendingSwitchId } = usePortfolioContext();
  return (
    <>
      {list.map((b) => (
        <button key={b.id} type="button" onClick={() => void switchPortfolio(b.id)}>
          Open {b.name}
        </button>
      ))}
      {pendingSwitchId && <p>You have an unsaved result</p>}
    </>
  );
}

function show(ui: React.ReactNode = <TestAChange />) {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <PortfolioProvider>
        <Switcher />
        {ui}
      </PortfolioProvider>
    </QueryClientProvider>,
  );
}

const user = userEvent.setup();
const limitBox = () => screen.findByLabelText(/The most you would accept losing/);

async function sellAAA(amount: string, funding: string | RegExp = "Keep it as cash", option = "Your change") {
  const box = within(await screen.findByRole("region", { name: option }));
  await user.click(box.getByRole("radio", { name: "Sell" }));
  await user.selectOptions(box.getByLabelText("Holding"), "AAA");
  await user.clear(box.getByLabelText("Amount in dollars"));
  await user.type(box.getByLabelText("Amount in dollars"), amount);
  await user.click(box.getByRole("radio", { name: funding }));
}
const run = () => user.click(screen.getByRole("button", { name: "Run" }));
const result = () => screen.findByRole("region", { name: "Result" });
/** The cells of one row, as "Keep current" then each option. */
async function row(label: RegExp) {
  const table = within(await result()).getByRole("table", { name: "Side by side" });
  const header = within(table).getByRole("rowheader", { name: label });
  return within(header.parentElement!).getAllByRole("cell").map((c) => c.textContent);
}

describe("the same account, kept or changed", () => {
  it("shows every figure of the first example, from one server call", async () => {
    show();
    await user.type(await limitBox(), "1800");
    expect(await screen.findByTestId("keep-current")).toHaveTextContent(
      "Keep current: if every stock and fund fell 10%, you would lose $2,000 (8.0% of your net equity). That is $200 over your $1,800 limit.",
    );
    await sellAAA("2000");
    expect(ran()).toHaveLength(0); // typing never runs anything
    await run();

    expect(await row(/fell 10%/)).toEqual(["−$2,000 (8.0%)", "−$1,800 (7.2%)$200 smaller loss"]);
    expect(await row(/Room under your limit/)).toEqual(["$200 over", "Exactly at it"]);
    expect(await row(/rose 10% instead/)).toEqual(["+$2,000", "+$1,800$200 smaller gain"]);
    expect(await row(/^Cash/)).toEqual(["$5,000", "$7,000+$2,000"]);
    expect(await row(/^Loan/)).toEqual(["$0", "$0No change"]);
    expect(await row(/Net equity/)).toEqual(["$25,000", "$25,000No change"]);
    const text = (await result()).textContent!;
    expect(text).toContain("you would lose $1,800 instead of $2,000. That is exactly at your $1,800 limit.");
    expect(text).toContain("you would be $200 worse off than by keeping it as it is");
    // The fixed order the page promises.
    const order = ["Keep current", "fell 10%", "Room under your limit", "rose 10% instead", "Loan", "Net equity",
      "you would lose $1,800", "a fine answer too", "same account, the same prices", "Save as a plan",
      "Prices from Dec 14", "Fees and tax are not included", "borrowing rate is unknown"]; // prettier-ignore
    const at = order.map((o) => text.indexOf(o));
    expect(at).toEqual([...at].sort((a, b) => a - b));
    expect(at.every((i) => i >= 0)).toBe(true);

    expect(ran()).toHaveLength(1);
    expect(ran()[0].body).toEqual({
      expected_portfolio_id: BOOK.id,
      plans: [{ changes: [{ ticker: "AAA", amount_usd: -2000 }], funding: "cash" }],
      shock_pct: -0.1,
      loss_limit_usd: 1800,
      risk_preference: null,
    });
    // Real history only, and it counts as the user's first stress test.
    expect(sent("/api/v1/risk/score")).toHaveLength(0);
    await waitFor(() => expect(sent("/api/v1/journey/record")).toHaveLength(1));
  });

  it("says which new listing the others stand in for, and which one every side starts at", async () => {
    let listed = { window_limited_by: ["NEW"], stood_in_for: ["NEW"] };
    server.compare = (body) => {
      const data = compare(BOOK, body);
      return { data: { ...data, snapshot: { ...data.snapshot, ...listed } } };
    };
    show();
    await sellAAA("2000");
    await run();
    const stands = "NEW was listed less than a year ago. For the days before, the rest of the account stands in.";
    expect(await result()).toHaveTextContent(stands);
    expect(await result()).not.toHaveTextContent("every side starts there");

    listed = { window_limited_by: ["LATE", "NEW", "NEXT"], stood_in_for: ["LATE"] };
    await user.click(screen.getByRole("radio", { name: /Buy/ }));
    await run();
    await waitFor(async () =>
      expect(await result()).toHaveTextContent(
        "NEW, NEXT were listed less than a year ago, so every side starts there. LATE was listed less than a year ago. For the days before",
      ),
    );
  });

  it("with a loan, cash or repayment changes the cash and the loan but not the loss", async () => {
    server.books = [LOAN_BOOK];
    show();
    await sellAAA("2000");
    await user.click(screen.getByRole("button", { name: "Compare a second option" }));
    await sellAAA("2000", "Repay the loan", "Option 2");
    await run();

    expect(await row(/Net equity/)).toEqual(["$22,000", "$22,000No change", "$22,000No change"]);
    expect(await row(/^Cash/)).toEqual(["$5,000", "$7,000+$2,000", "$5,000No change"]);
    expect(await row(/^Loan/)).toEqual(["$3,000", "$3,000No change", "$1,000−$2,000"]);
    const [, first, second] = await row(/fell 10%/);
    expect(first).toBe(second);
    expect(screen.getByRole("button", { name: "Save Option 2 as a plan" })).toBeEnabled();
    expect(await result()).toHaveTextContent("Your borrowing rate is unknown, so any difference in loan interest is not shown.");
    expect(ran()).toHaveLength(1);
  });

  it("says plainly when nothing improves or the loss grows", async () => {
    show();
    await user.type(await limitBox(), "2050");
    const box = within(await screen.findByRole("region", { name: "Your change" }));
    await user.click(box.getByRole("radio", { name: "Buy" }));
    await user.selectOptions(box.getByLabelText("Holding"), "BBB");
    await user.type(box.getByLabelText("Amount in dollars"), "1000");
    await user.click(box.getByRole("radio", { name: "Use my cash" }));
    await run();
    // 21,000 of stock at -10%.
    expect(await result()).toHaveTextContent("This makes the loss bigger, not smaller.");
    expect(await result()).toHaveTextContent("That is $50 over your $2,050 limit."); // it was inside before
    expect(await row(/fell 10%/)).toEqual(["−$2,000 (8.0%)", "−$2,100 (8.4%)$100 bigger loss"]);
  });

  it("keeps cents", async () => {
    show();
    await sellAAA("2000.55");
    await run();
    await result();
    expect(ran()[0].body!.plans[0].changes[0].amount_usd).toBe(-2000.55);
    expect(await row(/^Cash/)).toEqual(["$5,000", "$7,000.55+$2,000.55"]);
  });
});

describe("what is asked of the user", () => {
  it("fills in nothing, and names what is missing instead of guessing", async () => {
    show();
    const box = within(await screen.findByRole("region", { name: "Your change" }));
    for (const radio of box.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(box.getByLabelText("Holding")).toHaveValue("");
    expect(box.getByLabelText("Amount in dollars")).toHaveValue("");
    await run();
    expect(screen.getByRole("alert")).toHaveTextContent("Choose whether to sell or buy.");
    await sellAAA("0");
    await run();
    expect(screen.getByRole("alert")).toHaveTextContent("Enter an amount greater than zero.");
    expect(ran()).toHaveLength(0);
  });

  it("opens from Research with the ticker only, also one the account does not hold", async () => {
    show(<ResearchTestDrawer ticker="nvda" open onClose={() => {}} />);
    const box = within(await screen.findByRole("region", { name: "Your change" }));
    expect(box.getByLabelText("Ticker")).toHaveValue("NVDA");
    expect(box.getByLabelText("Amount in dollars")).toHaveValue("");
    for (const radio of box.getAllByRole("radio")) expect(radio).not.toBeChecked();
    expect(sent("/api/v1/risk/score")).toHaveLength(0);
  });

  it("shows the server's reason for a change that cannot be made, and a plain line for an unknown code", async () => {
    show();
    await sellAAA("20000");
    server.compare = () => ({ status: 422, error: { code: "sell_exceeds_holding", message: "You hold $10,000.00 of AAA, less than the $20,000.00 you want to sell." } });
    await run();
    expect(await screen.findByRole("alert")).toHaveTextContent("You hold $10,000.00 of AAA");
    for (const [code, status, words] of [
      ["risk_preference_unavailable", 503, "We could not read your risk tolerance just now."],
      ["no_active_portfolio", 422, "This portfolio has no holdings yet."],
      ["prices_unavailable", 503, "Prices are not available right now."],
    ] as const) {
      server.compare = () => ({ status, error: { code, message: "server words" } });
      await run();
      await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent(words));
    }
    server.compare = () => ({ status: 422, error: { code: "brand_new_code", message: "E_INTERNAL 0x42" } });
    await run();
    await waitFor(() => expect(screen.getByRole("alert")).toHaveTextContent("We could not run this just now. Nothing was saved or changed. Try again."));
  });
});

describe("the prices a change is tested on", () => {
  it("names the value it starts from, and that Today can show another", async () => {
    show();
    expect(await screen.findByTestId("starting-value")).toHaveTextContent(
      "It starts from $25,000, your net equity at the Dec 14 close. Today uses the latest price of each holding, so its amount can differ.",
    );
  });

  it("does not run without one closing day for every holding, and says who is missing", async () => {
    const o = overview(BOOK, -0.1);
    server.overview = () => ({
      data: { ...o, valuation: { ...o.valuation, common_close: { session: null, missing: ["CCC"] } } },
    });
    show();
    expect(await screen.findByText(/the past week has none. Missing: CCC\./)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
    expect(screen.queryByTestId("starting-value")).not.toBeInTheDocument();
    expect(screen.queryByTestId("keep-current")).not.toBeInTheDocument();
  });

  it("is out of date once there is a newer close, which coming back to the tab finds", async () => {
    show();
    await sellAAA("2000");
    await run();
    expect(within(await result()).getByRole("button", { name: "Save as a plan" })).toBeEnabled();

    server.overview = () => ({ data: overview(BOOK, -0.1, "2026-12-15") });
    vi.setSystemTime(new Date("2026-12-21T12:06:00Z"));
    act(() => void window.dispatchEvent(new Event("visibilitychange")));
    expect(await within(await result()).findByRole("status")).toHaveTextContent(
      "There are newer closing prices than the ones used here. Run it again.",
    );
    expect(within(await result()).queryByRole("button", { name: "Save as a plan" })).not.toBeInTheDocument();
  });

  it("is out of date, and cannot be saved, after the 15 minutes the server accepts it for", async () => {
    const timers = vi.spyOn(globalThis, "setTimeout");
    show();
    await sellAAA("2000");
    await run();
    await user.click(within(await result()).getByRole("button", { name: "Save as a plan" }));
    expect(screen.getByRole("button", { name: "Save plan" })).toBeEnabled();

    const expiry = timers.mock.calls.find(([, delay]) => delay === 15 * 60 * 1000)![0];
    act(() => expiry());
    expect(within(await result()).getByRole("status")).toHaveTextContent("more than 15 minutes ago");
    expect(screen.queryByRole("button", { name: "Save plan" })).not.toBeInTheDocument();
    await run();
    await waitFor(() => expect(screen.queryByText(/more than 15 minutes ago/)).not.toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Save as a plan" })).toBeEnabled();
  });
});

describe("a result belongs to the inputs it was run for", () => {
  async function ready() {
    show();
    await sellAAA("2000");
    await run();
    await result();
    expect(screen.getByRole("button", { name: "Save as a plan" })).toBeEnabled();
  }
  const expectOutdated = async () => {
    expect(await screen.findByText(/These figures are out of date/)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Save as a plan" })).not.toBeInTheDocument();
  };

  it.each([
    ["the amount", () => user.type(screen.getByLabelText("Amount in dollars"), "1")],
    ["where the money goes", () => user.click(screen.getByRole("radio", { name: "Take it out" }))],
    ["the price move", () => user.click(screen.getByRole("radio", { name: "−20%" }))],
    ["the limit", async () => user.type(await limitBox(), "500")],
    ["the kind of test", () => user.click(screen.getByRole("radio", { name: /Practice mix/ }))],
  ])("is outdated and cannot be saved once %s changes", async (_, change) => {
    await ready();
    await change();
    await expectOutdated();
    expect(ran()).toHaveLength(1);
  });

  it("is outdated when the saved portfolio itself changes", async () => {
    const client = new QueryClient();
    render(
      <QueryClientProvider client={client}>
        <PortfolioProvider>
          <TestAChange />
        </PortfolioProvider>
      </QueryClientProvider>,
    );
    await sellAAA("2000");
    await run();
    await result();
    server.books = [{ ...BOOK, cash: 100 }];
    await client.invalidateQueries();
    await expectOutdated();
  });

  it("drops an answer that arrives after the inputs changed", async () => {
    let release!: () => void;
    const held = new Promise<void>((r) => (release = r));
    server.compare = async (body) => {
      await held;
      return { data: compare(BOOK, body) };
    };
    show();
    await sellAAA("2000");
    await run();
    await user.type(screen.getByLabelText("Amount in dollars"), "5");
    release();
    await waitFor(() => expect(screen.getByRole("button", { name: "Run" })).toBeEnabled());
    expect(screen.queryByRole("region", { name: "Result" })).not.toBeInTheDocument();
    expect(sent("/api/v1/journey/record")).toHaveLength(0);
  });

  it("switching portfolio warns first, then starts from nothing", async () => {
    server.books = [BOOK, LOAN_BOOK];
    show();
    await sellAAA("2000");
    await user.click(screen.getByRole("button", { name: "Open With a loan" }));
    await waitFor(() => expect(screen.getByLabelText("Amount in dollars")).toHaveValue(""));
    await sellAAA("2000");
    await run();
    await result();
    await user.click(screen.getByRole("button", { name: "Open My Portfolio" }));
    expect(await screen.findByText("You have an unsaved result")).toBeInTheDocument();
  });
});

describe("sides that cannot be compared", () => {
  it("shows holdings at the closing prices the comparison uses", async () => {
    show();
    await limitBox();
    const asked = sent("/api/v1/account/overview").map((c) => new URLSearchParams(c.query).get("prices"));
    expect(asked).toEqual(["close"]);
  });

  it("does not run a practice mix before it knows what the account holds", async () => {
    // Without them, "AAA $5,000" would read as buying $5,000 more of it.
    server.overview = () => ({ status: 503, error: { code: "x", message: "x" } });
    show(<TestAChange seed={{ mode: "mix", rows: [{ ticker: "AAA", value: "5000" }] }} />);
    await screen.findByText(/could not load your account summary/);
    await run();
    expect(await screen.findByText(/We need your current holdings/)).toBeInTheDocument();
    expect(ran()).toHaveLength(0);
  });

  it("shows a practice mix without differences, colours, a milestone or saving", async () => {
    show();
    await user.click(await screen.findByRole("radio", { name: /Practice mix/ }));
    const load = screen.getByRole("button", { name: "Start from my holdings" });
    await waitFor(() => expect(load).toBeEnabled());
    await user.click(load);
    await user.clear(screen.getByLabelText("Dollars in AAA"));
    await user.type(screen.getByLabelText("Dollars in AAA"), "1000");
    await run();
    expect(await row(/fell 10%/)).toEqual(["−$2,000 (8.0%)", "−$1,100 (6.9%)"]); // 11,000 of stock, 16,000 equity
    expect(await result()).toHaveTextContent("This cannot be compared with your account, so no difference is shown.");
    expect((await result()).querySelector(".text-success, .text-destructive")).toBeNull();
    expect(screen.queryByText(/Save as a plan|Saving is not available/)).not.toBeInTheDocument();
    expect(sent("/api/v1/journey/record")).toHaveLength(0);
  });

  it("shows only the score when only the tolerance changed", async () => {
    show();
    await user.click(await screen.findByRole("radio", { name: /Risk tolerance only/ }));
    await user.click(screen.getByRole("radio", { name: "Very cautious" }));
    await run();
    expect(await result()).toHaveTextContent("Only the risk level your score is measured against changed");
    expect(ran()[0].body).toMatchObject({ plans: [{ changes: [], funding: "cash" }], risk_preference: 1 });
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByText(/Save as a plan/)).not.toBeInTheDocument();
    expect(sent("/api/v1/journey/record")).toHaveLength(0);
  });

  it("never shows, counts or saves an answer built on made-up returns", async () => {
    server.compare = (body) => ({ data: { ...compare(BOOK, body), analysis_mode: "synthetic_demo" } });
    show();
    await sellAAA("2000");
    await run();
    expect(await result()).toHaveTextContent("This answer used example prices, not your holdings, so it is not shown.");
    expect(screen.queryByRole("table")).not.toBeInTheDocument();
    expect(screen.queryByText(/Save as a plan/)).not.toBeInTheDocument();
    expect(sent("/api/v1/journey/record")).toHaveLength(0);
  });

  it("with gaps, shows the known parts, names the gaps and gives no verdict", async () => {
    server.books = [GAP_BOOK];
    show();
    await user.type(await limitBox(), "1800");
    const known = await screen.findByRole("status");
    // 16,000 of stock and 5,000 cash; -10% of the stock is -1,600.
    expect(known).toHaveTextContent("Known so far: $21,000 across 2 of 4 holdings");
    expect(known).toHaveTextContent("that part would change by −$1,600");
    expect(known).toHaveTextContent("AAA $90 put, Jan 15, 2027: We have no price for this option");
    expect(known).toHaveTextContent("ZZZ: We found no price. Check the ticker in Holdings. Last price: Nov 30");
    expect(within(known).getByRole("link", { name: "Fix this in Holdings" })).toHaveAttribute("href", "/portfolios");
    expect(screen.queryByText(/limit\./)).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Run" })).toBeDisabled();
    expect(screen.getByText(/Not changed here: your 1 option position/)).toBeInTheDocument();
  });

  it("names the gaps from the refusal too, when the summary did not load", async () => {
    server.books = [GAP_BOOK];
    server.overview = () => ({ status: 503, error: { code: "x", message: "x" } });
    show();
    await sellAAA("2000");
    await run();
    expect(await screen.findByRole("status")).toHaveTextContent("ZZZ: We found no price.");
    expect(screen.queryByRole("region", { name: "Result" })).not.toBeInTheDocument();
  });
});

describe("saving", () => {
  async function confirmStep() {
    show();
    await user.type(await limitBox(), "1800");
    await sellAAA("2000");
    await run();
    await user.click(await screen.findByRole("button", { name: "Save as a plan" }));
    return screen.findByRole("form", { name: "Save as a plan" });
  }
  const submit = () => user.click(screen.getByRole("button", { name: "Save plan" }));

  it("confirms the assumptions once, then saves the server's own record", async () => {
    const form = await confirmStep();
    for (const text of [
      "Sell $2,000 of AAA. The money stays in the account as cash.",
      "Every stock and fund fell 10% at once, from prices on Dec 14.",
      "The most you would accept losing is $1,800.",
      "If they fell 10%: −$2,000 now, −$1,800 with the change.",
      "If they rose 10%: +$2,000 now, +$1,800 with the change.",
      "This saves an analysis. It does not change your holdings.",
    ]) {
      expect(form).toHaveTextContent(text);
    }
    expect(server.calls.some((c) => c.path.endsWith("/save"))).toBe(false);
    await submit();
    expect(await screen.findByText(/Saved. Your holdings did not change./)).toBeInTheDocument();
    const call = server.calls.find((c) => c.path.endsWith("/save"))!;
    expect(call.path).toBe(`/api/v1/account/compare/${last.plans[0].result_id}/save`);
    expect(call.body).toEqual({
      expected_portfolio_id: BOOK.id,
      receipt: last.plans[0].receipt,
      confirmed: true,
      title: null,
      watch_metric: "scenario_loss",
      review_at: null,
    });
    expect(screen.queryByRole("button", { name: "Save as a plan" })).not.toBeInTheDocument();
  });

  it("says it does not know when the answer is lost, then checks or retries safely", async () => {
    await confirmStep();
    server.save = () => ({ status: 503, error: { code: "comparison_save_unconfirmed", message: "x" } });
    await submit();
    expect(await screen.findByText(/We do not know if this was saved/)).toBeInTheDocument();
    expect(screen.queryByText(/Saved\. Your/)).not.toBeInTheDocument();

    server.check = () => ({ status: 503, error: { code: "x", message: "x" } });
    await user.click(screen.getByRole("button", { name: "Check" }));
    expect(await screen.findByText(/We do not know if this was saved/)).toBeInTheDocument();

    server.save = null;
    await user.click(screen.getByRole("button", { name: "Try saving again" }));
    expect(await screen.findByText(/Saved. Your holdings did not change./)).toBeInTheDocument();
    const saves = server.calls.filter((c) => c.path.endsWith("/save"));
    expect(saves).toHaveLength(2);
    expect(saves[0]).toEqual(saves[1]);
  });

  it("puts a plan the check found into Action Plan", async () => {
    await confirmStep();
    server.save = () => ({ status: 503, error: { code: "comparison_save_unconfirmed", message: "x" } });
    await submit();
    await screen.findByText(/We do not know if this was saved/);
    vi.mocked(QueryClient.prototype.invalidateQueries).mockClear();
    await user.click(screen.getByRole("button", { name: "Check" }));
    await screen.findByText(/Saved. Your holdings did not change./);
    expect(invalidated()).toContainEqual(["risk", "plans"]);
  });

  it("offers saving again only once a check finds nothing was stored", async () => {
    await confirmStep();
    server.save = () => ({ status: 500, error: { code: "server_error", message: "x" } });
    await submit();
    server.check = () => ({ status: 404, error: { code: "account_plan_missing", message: "x" } });
    await user.click(await screen.findByRole("button", { name: "Check" }));
    expect(await screen.findByText("It was not saved. You can save it now.")).toBeInTheDocument();
    expect(invalidated()).not.toContainEqual(["risk", "plans"]);
    expect(screen.getByRole("button", { name: "Save as a plan" })).toBeEnabled();
  });

  it.each([
    ["comparison_expired", 409, "These prices are too old.", false],
    ["comparison_stale", 409, "Your portfolio changed since you ran this.", false],
    ["comparison_version_changed", 409, "The way we work this out changed.", false],
    ["untrusted_account_plan", 409, "We could not verify this result.", false],
    ["plan_snapshot_too_large", 422, "This result is too large to save.", false],
    ["plan_signing_unavailable", 503, "Saving is not available right now.", true],
    ["analysis_busy", 429, "Another calculation is running.", true],
  ])("says it was not saved after %s", async (code, status, words, again) => {
    await confirmStep();
    server.save = () => ({ status, error: { code, message: "server words" } });
    await submit();
    expect(await screen.findByText(new RegExp(`^It was not saved. ${words}`))).toBeInTheDocument();
    expect(screen.queryByText(/We do not know/)).not.toBeInTheDocument();
    expect(Boolean(screen.queryByRole("button", { name: "Save as a plan" }))).toBe(again);
  });

  it.each([
    ["comparison_save_unconfirmed", 503],
    ["comparison_conflict", 409],
    ["brand_new_code", 422],
  ])("does not claim to know after %s", async (code, status) => {
    await confirmStep();
    server.save = () => ({ status, error: { code, message: "x" } });
    await submit();
    expect(await screen.findByText(/We do not know if this was saved/)).toBeInTheDocument();
    expect(screen.queryByText(/not saved/)).not.toBeInTheDocument();
  });

  it("a retry that never got as far as looking for the first save leaves it unknown", async () => {
    await confirmStep();
    server.save = () => ({ status: 503, error: { code: "comparison_save_unconfirmed", message: "x" } });
    await submit();
    server.save = () => ({ status: 429, error: { code: "analysis_busy", message: "x" } });
    await user.click(await screen.findByRole("button", { name: "Try saving again" }));
    expect(await screen.findByRole("button", { name: "Try saving again" })).toBeEnabled();
    expect(screen.getByText(/We do not know if this was saved/)).toBeInTheDocument();
    // This one is only sent once no earlier save was found.
    server.save = () => ({ status: 409, error: { code: "comparison_expired", message: "x" } });
    await user.click(screen.getByRole("button", { name: "Try saving again" }));
    expect(await screen.findByText(/^It was not saved. These prices are too old./)).toBeInTheDocument();
  });

  it("keeps the result when saving is not available", async () => {
    server.compare = (body) => ({ data: compare(BOOK, body, false) });
    show();
    await sellAAA("2000");
    await run();
    expect(await screen.findByText(/Saving is not available right now/)).toBeInTheDocument();
    expect(await row(/^Cash/)).toEqual(["$5,000", "$7,000+$2,000"]);
  });
});

it("sends analytics without tickers or amounts", async () => {
  show();
  await sellAAA("2000");
  await run();
  await result();
  const events = JSON.stringify(vi.mocked(track).mock.calls);
  expect(events).toContain('"stress_test_completed",{"outcome":"comparable"}');
  expect(events).not.toMatch(/AAA|2000|1111/);
});

it("names coins in the move when the account holds one", async () => {
  server.overview = () => {
    const o = overview(BOOK, -0.1) as { positions: object[] };
    return {
      data: {
        ...o,
        positions: [
          ...o.positions,
          { ...o.positions[0], ticker: "BTC-USD", asset_class: "crypto", display_name: "Bitcoin", display_symbol: "BTC" },
        ],
      },
    };
  };
  show();
  expect(await screen.findByText("If every stock, fund and coin you hold moved at once by")).toBeInTheDocument();
});

it("keeps the stock-and-fund wording without a coin", async () => {
  show();
  expect(await screen.findByText("If every stock and fund you hold moved at once by")).toBeInTheDocument();
});

describe("a coin in the compared account", () => {
  const COIN_BOOK: Book = {
    ...BOOK,
    id: "44444444-4444-4444-8444-444444444444",
    name: "With a coin",
    stocks: { AAA: 10000, "BTC-USD": 6000, CCC: 4000 },
  };
  const lead = (words: string) => `${words} fell 10%, you would lose $1,800 instead of $2,000.`;

  it("names the coin wherever it is listed, and sends the pair", async () => {
    server.books = [COIN_BOOK];
    show();
    const box = within(await screen.findByRole("region", { name: "Your change" }));
    await user.click(box.getByRole("radio", { name: "Sell" }));
    const picker = box.getByLabelText("Holding");
    await waitFor(() => expect(within(picker).getByRole("option", { name: "Bitcoin (BTC), $6,000" })).toHaveValue("BTC-USD"));
    expect(within(picker).getByRole("option", { name: "AAA ($10,000)" })).toBeInTheDocument();
    await user.selectOptions(picker, "BTC-USD");
    await user.clear(box.getByLabelText("Amount in dollars"));
    await user.type(box.getByLabelText("Amount in dollars"), "2000");
    await user.click(box.getByRole("radio", { name: "Keep it as cash" }));
    await run();
    const shown = await result();
    expect(shown).toHaveTextContent("Sell $2,000 of Bitcoin (BTC). The money stays in the account as cash.");
    expect(shown).toHaveTextContent(lead("If every stock, fund and coin"));
    expect(within(shown).getByRole("rowheader", { name: /^If every stock, fund and coin fell 10%/ })).toBeInTheDocument();
    expect(ran().at(-1)!.body!.plans[0].changes).toEqual([{ ticker: "BTC-USD", amount_usd: -2000 }]);

    await user.click(await screen.findByRole("button", { name: "Save as a plan" }));
    const form = await screen.findByRole("form", { name: "Save as a plan" });
    expect(form).toHaveTextContent("Sell $2,000 of Bitcoin (BTC). The money stays in the account as cash.");
    expect(form).toHaveTextContent("Every stock, fund and coin fell 10% at once, from prices on Dec 14.");
    expect(JSON.stringify(vi.mocked(track).mock.calls)).not.toMatch(/BTC|Bitcoin|2000/);
  });

  it("says coin when only the priced symbols include one", async () => {
    server.compare = (body) => {
      last = compare(BOOK, body);
      return { data: { ...last, snapshot: { ...last.snapshot, sources: { ...last.snapshot.sources, "ETH-USD": "fixture" } } } };
    };
    show();
    await sellAAA("2000");
    await run();
    expect(await result()).toHaveTextContent(lead("If every stock, fund and coin"));
  });

  it("keeps the stock-and-fund wording for an account without a coin", async () => {
    show();
    await sellAAA("2000");
    await run();
    const shown = await result();
    expect(shown).toHaveTextContent(lead("If every stock and fund"));
    expect(within(shown).getByRole("rowheader", { name: /^If every stock and fund fell 10%/ })).toBeInTheDocument();
    expect(shown).not.toHaveTextContent(/coin/i);
  });
});
