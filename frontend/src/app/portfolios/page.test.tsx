/** Holdings: the active book's rows, every portfolio's actions, and the states
 *  around them. Figures are Book 1 (see e2e/support/account-book.ts). */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";
import { overviewOf } from "../../../e2e/support/account-book";

const replaceMock = vi.fn();
vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: replaceMock, push: vi.fn() }),
}));
const auth = vi.hoisted(() => ({
  user: null as { id: string; email: string } | null,
  accessToken: null as string | null,
  loading: false,
  configured: true,
}));
vi.mock("@/lib/auth-context", () => ({ useAuth: () => auth }));

import PortfoliosPage from "./page";

const book = (id: string, name: string, is_default: boolean, holdings: object = { AAA: { shares: 100 } }) => ({
  id, user_id: "u-1", name, holdings, is_default, margin_loan: 0, contributed_capital: 23000,
  cash_balance: 5000, created_at: null, updated_at: null,
});
const reply = (data: unknown, status = 200) =>
  new Response(
    JSON.stringify({
      data: status === 200 ? data : null,
      error: status === 200 ? null : { code: "server_error", message: "x" },
      meta: { request_id: "r" },
    }),
    { status, headers: { "Content-Type": "application/json" } },
  );

/** `books: null` and `overviewStatus` make that request fail. */
function open(books: ReturnType<typeof book>[] | null, overviewStatus = 200) {
  auth.user = { id: "u-1", email: "owner@mindmarket.test" };
  auth.accessToken = "jwt";
  const state = { books, overviewStatus };
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const url = new URL(String(input), "http://localhost");
    if (url.pathname.endsWith("/portfolios/me")) {
      return reply({ user_id: "u-1", email: null, portfolios: state.books }, state.books ? 200 : 500);
    }
    const asked = url.searchParams.get("expected_portfolio_id")!;
    return reply(overviewOf(asked, Number(url.searchParams.get("shock_pct"))), state.overviewStatus);
  });
  renderWithQuery(<PortfoliosPage />);
  return state;
}

afterEach(() => {
  auth.user = null;
  auth.accessToken = null;
  sessionStorage.clear();
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

describe("Holdings", () => {
  it("sends a signed-out visitor to /login and back", () => {
    renderWithQuery(<PortfoliosPage />);
    expect(replaceMock).toHaveBeenCalledWith("/login?next=%2Fportfolios");
  });

  it("takes an account without portfolios straight to adding one", async () => {
    open([]);
    await vi.waitFor(() => expect(replaceMock).toHaveBeenCalledWith("/portfolios/new"));
  });

  it("shows the active book's value and rows, and every portfolio below", async () => {
    open([book("p-1", "Everyday", true), book("p-2", "Second", false)]);
    expect(await screen.findByTestId("today-net-equity")).toHaveTextContent("$25,000");
    const rows = screen.getByRole("region", { name: "What you hold" });
    expect(within(rows).getByRole("button", { name: /^AAA/ })).toHaveTextContent("$10,000");
    const all = screen.getByRole("region", { name: "Your portfolios" });
    expect(within(all).getByText(/^Active · 1 holding · Cash \$5,000 · Loan \$0 · Paid in \$23,000$/)).toBeInTheDocument();
    expect(within(all).getByRole("button", { name: "Switch to Second" })).toBeInTheDocument();
    expect(within(all).queryByRole("button", { name: "Switch to Everyday" })).not.toBeInTheDocument();
  });

  it("tests every holding with the move chosen on Today", async () => {
    sessionStorage.setItem("mm:account:scenario:p-1", JSON.stringify({ shockPct: -0.2, limitUsd: null }));
    open([book("p-1", "Everyday", true)]);
    await userEvent.setup().click(await screen.findByRole("button", { name: "If stocks fell 20%" }));
    expect(screen.getByRole("button", { name: /^AAA/ })).toHaveTextContent("−$2,000");
  });

  it("missing prices can be retried, and the portfolios stay editable", async () => {
    const server = open([book("p-1", "Everyday", true)], 503);
    expect(await screen.findByText("We could not load the prices of your holdings.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Edit Everyday" })).toBeInTheDocument();
    server.overviewStatus = 200;
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByTestId("today-net-equity")).toHaveTextContent("$25,000");
  });

  it("a portfolio without holdings asks for them instead of showing $0", async () => {
    open([book("p-1", "Everyday", true, {})]);
    expect(await screen.findByRole("link", { name: "Add holdings" })).toHaveAttribute("href", "/portfolios/p-1/edit");
    expect(screen.queryByTestId("today-net-equity")).not.toBeInTheDocument();
  });

  it("a list that failed to load is not an empty account", async () => {
    const server = open(null);
    expect(await screen.findByText("We could not load your portfolios.")).toBeInTheDocument();
    expect(replaceMock).not.toHaveBeenCalled();
    server.books = [book("p-1", "Everyday", true)];
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Everyday" })).toBeInTheDocument();
  });
});
