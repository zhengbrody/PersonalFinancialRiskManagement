/**
 * Delete button + confirm flow in the list of portfolios on Holdings.
 *
 *   1. Initial: Edit link + Delete button, no confirm panel.
 *   2. Click Delete → confirm panel; original buttons hidden.
 *   3. Click Cancel → back to initial state, no DELETE issued.
 *   4. Click Delete forever → DELETE /api/v1/portfolios/<id>; row vanishes
 *      from the cache (handled by mutation onSuccess invalidate).
 *
 * The row lives inside the /portfolios page; we test the page so the
 * mutation hook gets a real QueryClient via the test-utils wrapper.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ replace: vi.fn(), push: vi.fn() }),
}));

const useAuthMock = vi.fn(() => ({
  user: { id: "u-1", email: "owner@mindmarket.test" },
  accessToken: "jwt-here",
  loading: false,
  configured: true,
  signIn: vi.fn(),
  signUp: vi.fn(),
  signOut: vi.fn(),
}));
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => useAuthMock(),
}));

import PortfoliosPage from "@/app/portfolios/page";

function mockJson(body: unknown, init: { status?: number } = {}) {
  return new Response(JSON.stringify(body), {
    status: init.status ?? 200,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.clearAllMocks();
  vi.restoreAllMocks();
});

const SAMPLE_LIST = {
  data: {
    user_id: "u-1",
    email: "owner@mindmarket.test",
    portfolios: [
      {
        id: "p-1",
        user_id: "u-1",
        name: "Sample",
        holdings: { SPY: { shares: 100 } },
        margin_loan: 0,
        contributed_capital: 0,
        cash_balance: 0,
        is_default: false,
        created_at: null,
        updated_at: null,
      },
    ],
  },
  error: null,
  meta: { request_id: "r" },
};

/** The list, and no prices: these tests are about the actions. */
function answer(url: unknown) {
  return String(url).includes("/portfolios/me")
    ? mockJson(SAMPLE_LIST)
    : mockJson({ data: null, error: { code: "down", message: "" }, meta: { request_id: "r" } }, { status: 503 });
}

describe("Portfolio actions", () => {
  it("offers Edit and Delete by default", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (url) => answer(url));
    renderWithQuery(<PortfoliosPage />);
    expect(await screen.findByRole("link", { name: "Edit Sample" }))
      .toHaveAttribute("href", "/portfolios/p-1/edit");
    expect(screen.getByRole("button", { name: /^delete sample$/i }))
      .toBeInTheDocument();
    expect(screen.queryByText(/delete forever/i)).not.toBeInTheDocument();
  });

  it("Delete → Cancel returns to initial state without DELETE", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url) => answer(url));
    const user = userEvent.setup();
    renderWithQuery(<PortfoliosPage />);

    await user.click(
      await screen.findByRole("button", { name: /^delete sample$/i }),
    );
    expect(await screen.findByText(/delete forever/i)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /cancel/i }));
    expect(screen.queryByText(/delete forever/i)).not.toBeInTheDocument();
    expect(fetchSpy.mock.calls.some((c) => c[1]?.method === "DELETE")).toBe(false);
  });

  it("Delete → confirm issues DELETE with the bearer token", async () => {
    const fetchSpy = vi
      .spyOn(globalThis, "fetch")
      .mockImplementation(async (url, init) =>
        init?.method === "DELETE"
          ? mockJson({ data: { deleted: true, id: "p-1" }, error: null, meta: { request_id: "r" } })
          : answer(url),
      );
    const user = userEvent.setup();
    renderWithQuery(<PortfoliosPage />);

    await user.click(
      await screen.findByRole("button", { name: /^delete sample$/i }),
    );
    await user.click(screen.getByRole("button", { name: /delete forever/i }));

    await waitFor(() => {
      const deleteCall = fetchSpy.mock.calls.find(
        (c) => (c[1] as RequestInit)?.method === "DELETE",
      );
      expect(deleteCall).toBeDefined();
      const [url, init] = deleteCall as [string, RequestInit];
      expect(String(url)).toMatch(/\/api\/v1\/portfolios\/p-1$/);
      const headers = init.headers as Record<string, string>;
      expect(headers.Authorization).toBe("Bearer jwt-here");
    });
  });
});
