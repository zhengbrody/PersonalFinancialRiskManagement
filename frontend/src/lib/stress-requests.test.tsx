/** Both stress reads tell the server which book they were computed for, so a
 * switch mid-flight gets a 409 instead of the other book's numbers stored
 * under this book's cache key. */

import { afterEach, describe, expect, it, vi } from "vitest";
import { renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ accessToken: "t", user: { id: "u1" } }),
}));

import { useFactorStress } from "./factor-stress";
import { useCrisisReplay } from "./crisis-replay";

function wrapper({ children }: { children: React.ReactNode }) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

function captureBody() {
  const bodies: unknown[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_url, init) => {
    bodies.push(JSON.parse(String((init as RequestInit).body)));
    return new Response(
      JSON.stringify({ data: null, error: { code: "x", message: "x" }, meta: { request_id: "r" } }),
      { status: 500, headers: { "Content-Type": "application/json" } },
    );
  });
  return bodies;
}

afterEach(() => vi.restoreAllMocks());

describe("stress requests", () => {
  it("factor stress sends the expected portfolio", async () => {
    const bodies = captureBody();
    renderHook(
      () =>
        useFactorStress(
          "pf-7",
          { horizon_weeks: 1, confidence: 0.95, fill_unspecified: true } as never,
          true,
        ),
      { wrapper },
    );
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toMatchObject({ expected_portfolio_id: "pf-7" });
  });

  it("crisis replay sends the expected portfolio", async () => {
    const bodies = captureBody();
    renderHook(() => useCrisisReplay("pf-7"), { wrapper });
    await waitFor(() => expect(bodies).toHaveLength(1));
    expect(bodies[0]).toEqual({ expected_portfolio_id: "pf-7" });
  });
});
