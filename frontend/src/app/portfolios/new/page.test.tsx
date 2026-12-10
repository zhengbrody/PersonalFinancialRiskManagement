/**
 * /portfolios/new contract.
 *
 *   1. Redirect to /login with the safe create-flow intent when signed out.
 *   2. Submit → POST /api/v1/portfolios with the entered values.
 *   3. Post-create navigation is driven by the create RESPONSE, not the form:
 *        - is_default:true  (first/only book, or explicit default) → its score in Analyze
 *        - is_default:false (existing user's extra book)           → /portfolios
 *      so a second non-default book never lands on the OLD default's score.
 *   4. Cancel is context-aware: onboarding (0 portfolios) → /, existing → /portfolios.
 *   5. Envelope error → message surfaced inline (no redirect).
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

const replaceMock = vi.fn();
const pushMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: pushMock }),
}));

const useAuthMock = vi.fn();
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => useAuthMock(),
}));

const importBrokerFile = vi.hoisted(() => vi.fn());
vi.mock("@/lib/broker-import", () => ({ importBrokerFile }));

import NewPortfolioPage from "./page";
import { PortfolioProvider } from "@/lib/portfolio-context";
import { saveAnonHoldings } from "@/lib/public-risk";

function authed() {
  useAuthMock.mockReturnValue({
    user: { id: "u-1", email: "owner@mindmarket.test" },
    accessToken: "jwt-here",
    loading: false,
    configured: true,
    signIn: vi.fn(),
    signUp: vi.fn(),
    signOut: vi.fn(),
  });
}

/**
 * Render with a fresh client whose `portfolios/me` cache is PRE-SEEDED, so the
 * user's existing-portfolio count is deterministic on first render (no async
 * race) — that's what the context-aware Cancel reads. staleTime:Infinity keeps
 * the seeded value fresh so it isn't refetched out from under the test.
 */
function renderNew(existing: unknown[] = [], seed?: (client: QueryClient) => void) {
  const client = new QueryClient({
    defaultOptions: {
      queries: { retry: false, gcTime: 0, staleTime: Infinity },
      mutations: { retry: false },
    },
  });
  // key = ["portfolios","me", user.id] — see useMyPortfolios()
  client.setQueryData(["portfolios", "me", "u-1"], { portfolios: existing } as never);
  seed?.(client);
  return render(<NewPortfolioPage />, {
    wrapper: ({ children }) => (
      <QueryClientProvider client={client}>
        <PortfolioProvider>{children}</PortfolioProvider>
      </QueryClientProvider>
    ),
  });
}

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
  vi.unstubAllEnvs();
  vi.unstubAllGlobals();
});

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

/** Route by URL: the form fetches /market/prices for the implied-P&L hint, and
 * the page reads /portfolios/me for the Cancel target — answer both, and only
 * let the POST to /api/v1/portfolios consume the create mock. */
function routeFetch(create: { body: unknown; status?: number }, existing: unknown[] = []) {
  return vi.spyOn(globalThis, "fetch").mockImplementation((input: RequestInfo | URL) => {
    const url = String(input);
    if (url.includes("/market/prices"))
      return Promise.resolve(json({ data: { prices: [], requested: [] }, error: null, meta: { request_id: "p" } }));
    if (url.includes("/api/v1/portfolios/me"))
      return Promise.resolve(json({ data: { portfolios: existing }, error: null, meta: { request_id: "m" } }));
    if (url.match(/\/api\/v1\/portfolios$/))
      return Promise.resolve(json(create.body, create.status ?? 200));
    return Promise.resolve(json({ data: {}, error: null, meta: { request_id: "x" } }));
  });
}

/** A create-endpoint envelope for a PortfolioRow with the given default flag. */
function createdRow(is_default: boolean, name = "Beta") {
  return {
    data: {
      id: "p-new",
      user_id: "u-1",
      name,
      holdings: { SPY: { shares: 10 } },
      margin_loan: 0,
      contributed_capital: 0,
      cash_balance: 0,
      is_default,
      created_at: null,
      updated_at: null,
    },
    error: null,
    meta: { request_id: "r" },
  };
}

async function fillAndSubmit(user: ReturnType<typeof userEvent.setup>, name = "Beta") {
  await user.clear(screen.getByLabelText(/portfolio name/i));
  await user.type(screen.getByLabelText(/portfolio name/i), name);
  await user.clear(screen.getByLabelText("Ticker 1"));
  await user.type(screen.getByLabelText("Ticker 1"), "SPY");
  await user.type(screen.getByLabelText("Shares 1"), "10");
  await user.click(screen.getByRole("button", { name: /create portfolio/i }));
}

describe("NewPortfolioPage", () => {
  it("redirects to /login when signed out", () => {
    useAuthMock.mockReturnValue({
      user: null,
      accessToken: null,
      loading: false,
      configured: true,
      signIn: vi.fn(),
      signUp: vi.fn(),
      signOut: vi.fn(),
    });
    renderNew();
    expect(replaceMock).toHaveBeenCalledWith("/login?next=%2Fportfolios%2Fnew");
  });

  it("posts to /api/v1/portfolios with the form values + bearer token", async () => {
    authed();
    const fetchSpy = routeFetch({ body: createdRow(false) });
    const user = userEvent.setup();
    renderNew();
    await fillAndSubmit(user);

    const createCall = await waitFor(() => {
      const c = fetchSpy.mock.calls.find(
        (call) => String(call[0]).match(/\/api\/v1\/portfolios$/) && (call[1] as RequestInit)?.method === "POST",
      );
      expect(c).toBeDefined();
      return c!;
    });
    const init = createCall[1] as RequestInit;
    expect(init.method).toBe("POST");
    const body = JSON.parse(init.body as string);
    expect(body.name).toBe("Beta");
    expect(body.holdings.SPY).toEqual({ shares: 10 });
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer jwt-here");
  });

  it("first portfolio (auto-promoted to default) → its score", async () => {
    authed();
    // Backend auto-promotes a user's first portfolio → the response is default.
    routeFetch({ body: createdRow(true) }, []);
    const user = userEvent.setup();
    renderNew([]); // no existing portfolios
    await fillAndSubmit(user);
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/analyze?view=overview"));
  });

  it("second non-default portfolio → /portfolios, never the previous default's score", async () => {
    authed();
    routeFetch({ body: createdRow(false) }, [{ id: "p-old" }]);
    const user = userEvent.setup();
    renderNew([{ id: "p-old" }]); // user already has a (default) portfolio
    await fillAndSubmit(user);
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/portfolios"));
    expect(replaceMock).not.toHaveBeenCalledWith("/analyze?view=overview");
  });

  it("portfolio created explicitly as default → its score", async () => {
    authed();
    routeFetch({ body: createdRow(true) }, [{ id: "p-old" }]);
    const user = userEvent.setup();
    renderNew([{ id: "p-old" }]);
    await fillAndSubmit(user);
    await waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/analyze?view=overview"));
    expect(replaceMock).not.toHaveBeenCalledWith("/portfolios");
  });

  it.each([
    [true, undefined],
    [false, { overall_score: 111 }],
  ])(
    "a new book that is active (%s) decides whether the previous book's score is dropped",
    async (isDefault, expected) => {
      authed();
      routeFetch({ body: createdRow(isDefault) }, [{ id: "p-old" }]);
      let client!: QueryClient;
      const user = userEvent.setup();
      renderNew([{ id: "p-old" }], (c) => {
        client = c;
        c.setQueryDefaults(["risk"], { gcTime: Infinity });
        c.setQueryData(["risk", "score_active", "u-1"], { overall_score: 111 });
      });
      await fillAndSubmit(user);
      await waitFor(() => expect(replaceMock).toHaveBeenCalled());
      expect(client.getQueryData(["risk", "score_active", "u-1"])).toEqual(expected);
    },
  );

  it("a new active book is the active one at once, here and in other tabs", async () => {
    authed();
    const posted: unknown[] = [];
    vi.spyOn(BroadcastChannel.prototype, "postMessage").mockImplementation((m) => void posted.push(m));
    const fetchSpy = routeFetch({ body: createdRow(true) });
    const answer = fetchSpy.getMockImplementation()!;
    // The list does not come back: the page must not need it to.
    fetchSpy.mockImplementation((input, init) =>
      String(input).includes("/portfolios/me") ? new Promise(() => {}) : answer(input, init),
    );
    let client!: QueryClient;
    const user = userEvent.setup();
    renderNew([{ id: "p-old", name: "Old", is_default: true }], (c) => (client = c));
    await fillAndSubmit(user);
    await waitFor(() => expect(replaceMock).toHaveBeenCalled());
    expect(client.getQueryData(["portfolios", "me", "u-1"])).toMatchObject({
      portfolios: [
        { id: "p-new", is_default: true },
        { id: "p-old", is_default: false },
      ],
    });
    expect(posted).toEqual([{ type: "switch", userId: "u-1", portfolioId: "p-new" }]);
  });

  it("keeps the form, and says the history was not saved, when the list could not be read", async () => {
    authed();
    vi.stubEnv("NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED", "true");
    importBrokerFile.mockReturnValue({
      format: "robinhood_activity",
      broker: "Robinhood",
      positions: [
        { ticker: "ZETA", shares: 10, avg_cost: 100, cost_method: "diluted", invested: 1000,
          first_trade: "2026-01-05", last_trade: "2026-01-05", trades: 1, realized_pnl: 0 },
      ],
      options: [],
      summary: null,
      events: [
        { occurred_on: "2026-01-05", kind: "buy", ticker: "ZETA", quantity: 10, price: 100,
          amount: -1000, option_type: null, strike: null, expiry: null },
      ],
      warnings: [],
    });
    const fetchSpy = routeFetch({ body: createdRow(true) });
    const answer = fetchSpy.getMockImplementation()!;
    const refused = { data: null, error: { code: "server_error", message: "x" }, meta: { request_id: "r" } };
    let reads = 0;
    let creates = 0;
    fetchSpy.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes("/portfolios/me")) {
        reads += 1;
        // A refetch takes a moment, as it does on a network.
        if (reads > 1) await new Promise((r) => setTimeout(r, 30));
        return json(refused, 500);
      }
      if (url.includes("/transactions/import")) return json(refused, 500);
      if (/\/api\/v1\/portfolios$/.test(url)) creates += 1;
      return answer(input, init);
    });
    const user = userEvent.setup();
    renderNew(undefined, (c) => c.removeQueries({ queryKey: ["portfolios"] }));
    await user.type(await screen.findByLabelText(/portfolio name/i), "Mine");
    await user.upload(
      screen.getByLabelText("Broker export file"),
      new File(["synthetic"], "activity.csv", { type: "text/csv" }),
    );
    await user.click(await screen.findByRole("checkbox", { name: /Also save this file's 1 transaction/ }));
    await user.click(screen.getByRole("button", { name: /Add 1 position/ }));
    await user.click(screen.getByRole("button", { name: /create portfolio/i }));

    await waitFor(() => expect(reads).toBeGreaterThan(1)); // the list was read again after the create
    await new Promise((r) => setTimeout(r, 80)); // … and failed again
    expect(screen.getByTestId("history-not-saved")).toHaveTextContent("Your holdings were saved.");
    expect(screen.getByLabelText(/portfolio name/i)).toHaveValue("Mine");
    expect(creates).toBe(1);
    expect(replaceMock).not.toHaveBeenCalled();
  });

  it("brings over the holdings from the no-signup check, as the active book", async () => {
    authed();
    const fetchSpy = routeFetch({ body: createdRow(true) }, [{ id: "p-old" }]);
    // This jsdom has no working web storage.
    for (const name of ["localStorage", "sessionStorage"]) {
      const store = new Map<string, string>();
      vi.stubGlobal(name, {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => void store.set(k, v),
        removeItem: (k: string) => void store.delete(k),
      });
    }
    saveAnonHoldings([
      { ticker: "ZETA", shares: "7" },
      { ticker: "QQXB", shares: "2" },
    ]);
    const user = userEvent.setup();
    renderNew([{ id: "p-old" }]);
    expect(await screen.findByText(/Prefilled from your no-signup risk check/)).toBeInTheDocument();
    expect(screen.getByLabelText("Ticker 1")).toHaveValue("ZETA");
    expect(screen.getByLabelText("Shares 2")).toHaveValue(2);
    await user.type(screen.getByLabelText(/portfolio name/i), "Mine");
    await user.click(screen.getByRole("button", { name: /create portfolio/i }));
    await waitFor(() => expect(replaceMock).toHaveBeenCalled());
    const post = fetchSpy.mock.calls.find(([url]) => /\/api\/v1\/portfolios$/.test(String(url)))!;
    expect(JSON.parse(post[1]!.body as string)).toMatchObject({
      is_default: true,
      holdings: { ZETA: { shares: 7 }, QQXB: { shares: 2 } },
    });
  });

  it("first portfolio: names it, offers two ways in, and leaves out what a first score does not need", () => {
    authed();
    routeFetch({ body: createdRow(true) }, []);
    renderNew([]);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Add your holdings");
    expect(screen.getByLabelText(/portfolio name/i)).toHaveValue("My portfolio");
    expect(screen.getByRole("button", { name: "Choose a file" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Type them in" })).toBeInTheDocument();
    // No sample tickers in a real account.
    expect(screen.getByLabelText("Ticker 1")).toHaveValue("");
    expect(screen.getByLabelText("Margin loan")).not.toBeVisible();
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Financing role 1")).not.toBeInTheDocument();
  });

  it("keeps the first-run page in place when the saved portfolio joins the list", async () => {
    authed();
    routeFetch({ body: createdRow(true) }, []);
    let client!: QueryClient;
    renderNew([], (c) => (client = c));
    await act(async () => {
      client.setQueryData(["portfolios", "me", "u-1"], { portfolios: [{ id: "p-new" }] } as never);
      await new Promise((done) => setTimeout(done)); // the query cache notifies on the next tick
    });
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("Add your holdings");
  });

  it("a further portfolio: no suggested name, and the active choice is theirs", () => {
    authed();
    routeFetch({ body: createdRow(false) }, [{ id: "p-old" }]);
    renderNew([{ id: "p-old" }]);
    expect(screen.getByRole("heading", { level: 1 })).toHaveTextContent("New portfolio");
    expect(screen.getByLabelText(/portfolio name/i)).toHaveValue("");
    expect(screen.getByLabelText("Margin loan")).toBeVisible();
    expect(screen.getByRole("checkbox", { name: /Make this my active portfolio/ })).not.toBeChecked();
  });

  it("does not guess which form to show before the portfolio list is known", async () => {
    authed();
    vi.spyOn(globalThis, "fetch").mockReturnValue(new Promise(() => {}));
    renderNew(undefined, (c) => c.removeQueries({ queryKey: ["portfolios"] }));
    expect(screen.queryByLabelText(/portfolio name/i)).not.toBeInTheDocument();
  });

  it("Cancel: onboarding user (0 portfolios) → /", async () => {
    authed();
    routeFetch({ body: createdRow(false) }, []);
    const user = userEvent.setup();
    renderNew([]); // no portfolios yet
    await user.click(screen.getByRole("button", { name: /cancel/i }));
    expect(pushMock).toHaveBeenCalledWith("/");
    expect(pushMock).not.toHaveBeenCalledWith("/portfolios");
  });

  it("Cancel: existing user (≥1 portfolio) → /portfolios", async () => {
    authed();
    routeFetch({ body: createdRow(false) }, [{ id: "p-old" }]);
    const user = userEvent.setup();
    renderNew([{ id: "p-old" }]); // already has a portfolio
    await user.click(screen.getByRole("button", { name: /cancel/i }));
    expect(pushMock).toHaveBeenCalledWith("/portfolios");
    expect(pushMock).not.toHaveBeenCalledWith("/");
  });

  it("surfaces an envelope error inline without redirect", async () => {
    authed();
    routeFetch({
      body: {
        data: null,
        error: { code: "portfolio_create_failed", message: "RLS blocked." },
        meta: { request_id: "r" },
      },
      status: 422,
    });
    const user = userEvent.setup();
    renderNew();
    await fillAndSubmit(user, "X");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent(/rls blocked/i);
    expect(replaceMock).not.toHaveBeenCalled();
  });
});
