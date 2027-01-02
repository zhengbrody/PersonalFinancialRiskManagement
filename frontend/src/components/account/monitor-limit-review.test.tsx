/** Found by the independent review of 1 January 2027: four places where the
 *  watched-limit card says more, or less, than is true. */

import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, expect, it, vi } from "vitest";
import type { LimitCheck, RiskLimitStatus } from "@/lib/risk-limit-queries";
import { pinClock } from "@/test-utils";
import { MonitorLimit } from "./monitor-limit";

vi.mock("@/lib/auth-context", () => ({ useAuth: () => ({ user: { id: "u1" }, accessToken: "t" }) }));

const RULE: NonNullable<RiskLimitStatus["limit"]> = {
  status: "active", version: 3, shock_pct: -0.1, max_loss_usd: 2000, currency: "USD",
  scope: "whole_account", frequency: "each_close",
  consented_at: "2026-12-10T15:00:00Z", updated_at: "2026-12-10T15:00:00Z",
}; // prettier-ignore
const OVER: LimitCheck = {
  id: "c1", state: "over", change: "first_check", session: "2026-12-17", loss_usd: 2500, limit_usd: 2000,
  remaining_usd: -500, shock_pct: -0.1, is_notice: true, account_saved: false, message: null,
  checked_at: "2026-12-18T02:00:00Z",
}; // prettier-ignore
const status = (over: Partial<RiskLimitStatus> = {}): RiskLimitStatus => ({
  portfolio_id: "pf1", limit: RULE, watching: true, not_watching: null, message: null,
  last_check: OVER, account_saved_since: false, history: [OVER], unread: [], ...over,
}); // prettier-ignore

let stored: RiskLimitStatus;
let outage: boolean;
let calls: { method: string; body: { version?: number } | null }[];

pinClock("2026-12-18T17:00:00Z");
beforeEach(() => {
  sessionStorage.clear();
  vi.stubEnv("NEXT_PUBLIC_RISK_MONITOR_ENABLED", "true");
  stored = status();
  outage = false;
  calls = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (_, init) => {
    calls.push({ method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : null });
    // The answer of every route while the sign-in service can't be reached.
    const error = outage ? { code: "service_unavailable", message: "Please retry." } : null;
    return new Response(
      JSON.stringify({ data: outage ? null : stored, error, meta: { request_id: "r" } }),
      { status: outage ? 503 : 200, headers: { "Content-Type": "application/json" } },
    );
  });
});

const user = userEvent.setup();
const settle = () => act(() => new Promise<void>((resolve) => setTimeout(resolve, 50)));
const show = () =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MonitorLimit portfolioId="pf1" portfolioName="Book A" shockPct={-0.1} limitUsd={null} />
    </QueryClientProvider>,
  );

it("does not promise checks when a paused limit is edited, because it stays paused", async () => {
  stored = status({
    limit: { ...RULE, status: "paused" }, watching: false, not_watching: "paused", message: "Paused.",
  }); // prettier-ignore
  show();
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  expect(screen.getByRole("form", { name: "The limit to check" })).toBeInTheDocument();
  expect(screen.queryByRole("button", { name: /start checking/i })).toBeNull();
});

it("says in the notice that the limit was passed, also on a first check", async () => {
  stored = status({ unread: [OVER] });
  show();
  expect(await screen.findByRole("list", { name: "New since you last looked" })).toHaveTextContent(/over/i);
});

it("says it does not know when the sign-in service is down, instead of disappearing", async () => {
  outage = true;
  show();
  await waitFor(() => expect(calls).toHaveLength(1));
  await settle();
  expect(screen.getByText(/we do not know if it is being checked/)).toBeInTheDocument();
});

it("sends the version the form was opened on, so another device's change is not overwritten", async () => {
  show();
  await user.click(await screen.findByRole("button", { name: "Edit" }));
  // Changed on a phone to $500; then this computer wakes up and reads it again.
  stored = status({ limit: { ...RULE, version: 4, max_loss_usd: 500 } });
  vi.setSystemTime(new Date("2026-12-18T17:10:00Z"));
  act(() => void window.dispatchEvent(new Event("offline")));
  act(() => void window.dispatchEvent(new Event("online")));
  await settle();
  expect(calls.filter((c) => c.method === "GET")).toHaveLength(2);

  expect(screen.getByLabelText(/most you could accept losing/)).toHaveValue("2000");
  await user.click(screen.getByRole("button", { name: /^(Confirm|Save)/ }));
  expect(calls.find((c) => c.method === "PUT")?.body?.version).toBe(3);
});
