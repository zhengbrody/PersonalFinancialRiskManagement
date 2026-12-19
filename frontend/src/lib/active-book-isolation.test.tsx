/**
 * Numbers from one portfolio must never appear under another: on a switch, an
 * edit, a change made in another tab, a new sign-in, or a late response. The
 * real provider and hooks run here; only the network is stubbed.
 */

import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useAccountOverview } from "@/lib/account-queries";
import { PortfolioProvider, usePortfolioContext } from "@/lib/portfolio-context";
import { type PortfolioRow, useActiveScore } from "@/lib/queries";
import { renderWithQuery } from "@/test-utils";

const auth = { user: { id: "u1" } as { id: string } | null, accessToken: "t1" as string | null };
vi.mock("@/lib/auth-context", () => ({ useAuth: () => auth }));
vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));

type Book = { id: string; name: string; is_default: boolean; equity: number };
let server: Book[];
let listFails = false;
/** When set, the next overview answer waits for it. */
let hold: Promise<void> | null = null;
let channels: { onmessage: ((e: MessageEvent) => void) | null }[];

const row = (b: Book): PortfolioRow => ({
  id: b.id, user_id: "u1", name: b.name, is_default: b.is_default, margin_loan: 0,
  contributed_capital: 0, cash_balance: 0, created_at: null, updated_at: null,
  holdings: { AAA: { shares: b.equity } },
});
const overview = (b: Book) => ({
  portfolio_id: b.id, currency: "USD", generated_at: "2026-12-15T00:00:00Z",
  valuation: {
    status: "complete", net_equity: b.equity, known_value: b.equity, cash: 0, margin_loan: 0,
    price_basis: "close", holdings_count: 1, valued_count: 1, gaps: [],
  },
  price_change: { covered_count: 0, total_count: 1, excluded: [] },
  positions: [], notes: [],
});
const score = (b: Book) => ({
  overall_score: b.equity, risk_preference: 3, risk_target: {}, dimensions: {},
  metrics: {
    annual_return: 0, annual_volatility: 0, sharpe_ratio: 0, max_drawdown: 0, var_95_daily: 0,
    cvar_95_daily: 0, beta_to_benchmark: null, total_value: 1, cash_weight: 0, data_coverage: 1, observations: 1,
    data_quality_notes: [],
  },
});
const reply = (data: unknown, status = 200) =>
  new Response(
    JSON.stringify({
      data: status === 200 ? data : null,
      error: status === 200 ? null : { code: "server_error", message: "down" },
      meta: { request_id: "r" },
    }),
    { status, headers: { "Content-Type": "application/json" } },
  );
const active = () => server.find((b) => b.is_default)!;

beforeEach(() => {
  auth.user = { id: "u1" };
  auth.accessToken = "t1";
  server = [
    { id: "p1", name: "Book A", is_default: true, equity: 111 },
    { id: "p2", name: "Book B", is_default: false, equity: 222 },
  ];
  listFails = false;
  hold = null;
  channels = [];
  vi.stubGlobal(
    "BroadcastChannel",
    class {
      onmessage = null;
      postMessage = vi.fn();
      close = vi.fn();
      constructor() {
        channels.push(this);
      }
    },
  );
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = String(input);
    if (url.includes("/portfolios/me"))
      return listFails
        ? reply(null, 500)
        : reply({ user_id: auth.user?.id, email: null, portfolios: server.map(row) });
    if (url.includes("/activate")) {
      const id = url.split("/").at(-2);
      server = server.map((b) => ({ ...b, is_default: b.id === id }));
      return reply(row(active()));
    }
    if (url.includes("/account/overview")) {
      const asked = server.find((b) => url.includes(`expected_portfolio_id=${b.id}`))!;
      const answer = overview(asked);
      const wait = hold;
      hold = null;
      await wait;
      return reply(answer);
    }
    return reply(score(active())); // the server scores whichever book is active
  });
});
afterEach(() => vi.unstubAllGlobals());

const seen: string[] = [];
function Screen() {
  const ctx = usePortfolioContext();
  const o = useAccountOverview(ctx.activePortfolioId);
  const s = useActiveScore();
  const line = `${ctx.current?.name ?? "none"} ${o.data?.valuation.net_equity ?? "-"} ${s.data?.overall_score ?? "-"}`;
  seen.push(line);
  return (
    <>
      <p data-testid="line">{line}</p>
      <p>{ctx.loadFailed ? "list failed" : ""}</p>
      <button onClick={() => void ctx.switchPortfolio("p2")}>switch</button>
      <button
        onClick={() => {
          server = server.map((b) => (b.id === "p1" ? { ...b, equity: 333 } : b));
          void ctx.adoptActivePortfolio(row(active()));
        }}
      >
        edit
      </button>
      <button onClick={ctx.reload}>reload list</button>
    </>
  );
}
const App = () => (
  <PortfolioProvider>
    <Screen />
  </PortfolioProvider>
);
const line = () => screen.getByTestId("line").textContent;
/** Every frame painted so far pairs a name only with that book's numbers. */
function expectNoMixedFrame() {
  expect(seen.filter((l) => /Book A.*222|Book B.*(111|333)/.test(l))).toEqual([]);
}

describe("one portfolio's numbers never show under another", () => {
  beforeEach(() => {
    seen.length = 0;
  });

  it("switching", async () => {
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    await userEvent.click(screen.getByText("switch"));
    await waitFor(() => expect(line()).toBe("Book B 222 222"));
    expectNoMixedFrame();
  });

  it("a late answer for the old book is dropped", async () => {
    let release = () => {};
    hold = new Promise((done) => (release = done));
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A - 111"));
    await userEvent.click(screen.getByText("switch"));
    await waitFor(() => expect(line()).toBe("Book B 222 222"));
    await act(async () => release());
    expect(line()).toBe("Book B 222 222");
    expectNoMixedFrame();
  });

  it("a switch made in another tab shows the new book before loading its numbers", async () => {
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    server = server.map((b) => ({ ...b, is_default: b.id === "p2" }));
    act(() =>
      channels.at(-1)!.onmessage!({
        data: { type: "switch", userId: "u1", portfolioId: "p2" },
      } as MessageEvent),
    );
    await waitFor(() => expect(line()).toBe("Book B 222 222"));
    expectNoMixedFrame();
  });

  it("a book created in another tab is listed first, then loaded", async () => {
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    server = [
      ...server.map((b) => ({ ...b, is_default: false })),
      { id: "p3", name: "Book C", is_default: true, equity: 444 },
    ];
    act(() =>
      channels.at(-1)!.onmessage!({
        data: { type: "switch", userId: "u1", portfolioId: "p3" },
      } as MessageEvent),
    );
    await waitFor(() => expect(line()).toBe("Book C 444 444"));
    expect(seen.filter((l) => /Book A.*444/.test(l))).toEqual([]);
  });

  it("editing the same book drops the figures of the old holdings", async () => {
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    let release = () => {};
    hold = new Promise((done) => (release = done));
    await userEvent.click(screen.getByText("edit"));
    await waitFor(() => expect(line()).toBe("Book A - 333")); // never the old 111
    await act(async () => release());
    await waitFor(() => expect(line()).toBe("Book A 333 333"));
  });

  it("deleting the active book never pairs the next one with its numbers", async () => {
    renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    server = [{ ...server[1], is_default: true }];
    await userEvent.click(screen.getByText("reload list"));
    await waitFor(() => expect(line()).toBe("Book B 222 222"));
    expectNoMixedFrame();
  });

  it("the next person to sign in starts empty", async () => {
    const { rerender } = renderWithQuery(<App />);
    await waitFor(() => expect(line()).toBe("Book A 111 111"));
    server = [{ id: "p9", name: "Book B", is_default: true, equity: 222 }];
    auth.user = { id: "u2" };
    auth.accessToken = "t2";
    rerender(<App />); // even if the cache was not cleared on sign-out
    expect(line()).toBe("none - -");
    await waitFor(() => expect(line()).toBe("Book B 222 222"));
    expectNoMixedFrame();
  });

  it("a list that could not be read is not an account without portfolios", async () => {
    listFails = true;
    renderWithQuery(<App />);
    expect(await screen.findByText("list failed")).toBeInTheDocument();
  });
});
