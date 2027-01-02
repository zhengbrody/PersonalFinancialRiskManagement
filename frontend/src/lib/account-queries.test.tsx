/** The value and the price move always come from one answer, and choosing
 *  another size asks nothing when that answer carries it. */

import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { fromOlderServer, overviewOf } from "../../e2e/support/account-book";
import { pinClock } from "@/test-utils";
import { useAccountOverview } from "./account-queries";

vi.mock("@/lib/auth-context", () => ({ useAuth: () => ({ user: { id: "u1" }, accessToken: "t" }) }));

const asked: number[] = [];
let answer: (shockPct: number) => object | null;

pinClock("2026-12-18T17:00:00Z");
beforeEach(() => {
  asked.length = 0;
  answer = (shockPct) => overviewOf("pf1", shockPct);
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
    const shockPct = Number(new URL(String(input), "http://test.local").searchParams.get("shock_pct"));
    asked.push(shockPct);
    const data = answer(shockPct);
    return new Response(
      JSON.stringify({ data, error: data ? null : { code: "x", message: "down" }, meta: { request_id: "r" } }),
      { status: data ? 200 : 503, headers: { "Content-Type": "application/json" } },
    );
  });
});

function show() {
  // The app's own default, which the overview alone opts out of.
  const client = new QueryClient({ defaultOptions: { queries: { refetchOnWindowFocus: false } } });
  return renderHook(({ shockPct }) => useAccountOverview("pf1", shockPct), {
    initialProps: { shockPct: -0.1 },
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={client}>{children}</QueryClientProvider>
    ),
  });
}

describe("useAccountOverview", () => {
  it("reads every usual size from the first answer", async () => {
    const { result, rerender } = show();
    await waitFor(() => expect(result.current.data).toBeDefined());
    const first = result.current.data!.snapshot_id;
    for (const [shockPct, loss] of [[-0.05, -1000], [-0.2, -4000], [-0.5, -10000], [-0.1, -2000]]) {
      rerender({ shockPct });
      expect(result.current.data!.scenario).toMatchObject({ shock_pct: shockPct, pnl_usd: loss });
      expect(result.current.data!.snapshot_id).toBe(first);
    }
    expect(asked).toEqual([-0.1]);
  });

  it("asks for a size the answer lacks, and then shows that answer for everything", async () => {
    // The account changed in between: 10,000 more in AAA.
    const later = { values: { AAA: 20_000, BBB: 6_000, CCC: 4_000 }, cash: 5_000, loan: 0 };
    answer = (shockPct) =>
      fromOlderServer(shockPct === -0.1 ? overviewOf("pf1", shockPct) : overviewOf("pf1", shockPct, later));
    const { result, rerender } = show();
    await waitFor(() => expect(result.current.data).toBeDefined());
    rerender({ shockPct: -0.2 });
    // On its way: the value stays, and no other size stands in for the move.
    expect(result.current.data).toMatchObject({ valuation: { net_equity: 25_000 } });
    expect(result.current.data!.scenario).toBeUndefined();
    await waitFor(() => expect(result.current.data!.scenario).toBeTruthy());
    expect(result.current.data).toMatchObject({ valuation: { net_equity: 35_000 }, scenario: { pnl_usd: -6000 } });
    expect(asked).toEqual([-0.1, -0.2]);
  });

  it("keeps the value when that size fails, and retries only it", async () => {
    answer = (shockPct) => (shockPct === -0.1 ? fromOlderServer(overviewOf("pf1", shockPct)) : null);
    const { result, rerender } = show();
    await waitFor(() => expect(result.current.data).toBeDefined());
    rerender({ shockPct: -0.33 });
    await waitFor(() => expect(result.current.scenarioFailed).toBe(true));
    expect(result.current.isError).toBe(false);
    expect(result.current.data!.valuation.net_equity).toBe(25_000);
    act(() => result.current.refetch());
    await waitFor(() => expect(asked).toEqual([-0.1, -0.33, -0.33]));
  });

  it("with nothing a price move would change, the move is null, not missing", async () => {
    answer = (shockPct) => ({ ...overviewOf("pf1", shockPct), scenario: undefined, scenarios: [] });
    const { result } = show();
    await waitFor(() => expect(result.current.data).toBeDefined());
    expect(result.current.data!.scenario).toBeNull();
  });

  it("checks prices again when the tab is back, only once they are five minutes old", async () => {
    const { result } = show();
    await waitFor(() => expect(result.current.data).toBeDefined());
    const back = () => act(async () => void window.dispatchEvent(new Event("visibilitychange")));
    vi.setSystemTime(new Date("2026-12-18T17:04:00Z"));
    await back();
    expect(asked).toHaveLength(1);
    vi.setSystemTime(new Date("2026-12-18T17:06:00Z"));
    await back();
    expect(asked).toHaveLength(2);
  });
});
