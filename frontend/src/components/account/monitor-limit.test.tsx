/** The card for a limit checked after each close. Only fetch is replaced; the
 *  answers have the shape of backend/app/schemas/risk_limits.py. */

import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LimitCheck, RiskLimitStatus } from "@/lib/risk-limit-queries";
import { pinClock } from "@/test-utils";
import { MonitorLimit } from "./monitor-limit";

vi.mock("@/lib/auth-context", () => ({ useAuth: () => ({ user: { id: "u1" }, accessToken: "t" }) }));

const RULE: NonNullable<RiskLimitStatus["limit"]> = {
  status: "active", version: 3, shock_pct: -0.1, max_loss_usd: 2000, currency: "USD",
  scope: "whole_account", frequency: "each_close",
  consented_at: "2026-12-10T15:00:00Z", updated_at: "2026-12-10T15:00:00Z",
}; // prettier-ignore
const check = (over: Partial<LimitCheck> = {}): LimitCheck => ({
  id: "c1", state: "ok", change: "no_change", session: "2026-12-17", loss_usd: 1900, limit_usd: 2000,
  remaining_usd: 100, shock_pct: -0.1, rule_version: 3, method_version: "m1", is_notice: false,
  account_saved: false, reason: null, blocked_by: [], message: null, checked_at: "2026-12-18T02:00:00Z",
  ...over,
}); // prettier-ignore
const status = (over: Partial<RiskLimitStatus> = {}): RiskLimitStatus => ({
  portfolio_id: "pf1", limit: RULE, watching: true, not_watching: null, message: null,
  job_reported_at: "2026-12-18T02:00:00Z", last_check: check(), account_saved_since: false,
  history: [check()], unread: [], ...over,
}); // prettier-ignore
const NONE = status({
  limit: null, watching: false, not_watching: "no_limit", message: "No limit is set for this portfolio.",
  last_check: null, history: [],
}); // prettier-ignore

let stored: RiskLimitStatus;
let calls: { method: string; path: string; body: unknown }[];
/** Set to answer the next change with this failure. */
let fail: { status: number; code: string } | null;
/** Set to answer reads with this failure. */
let unavailable: { status: number; code: string } | null;
/** What the server holds after a change. */
let after: ((method: string, path: string) => RiskLimitStatus) | null;

pinClock("2026-12-18T17:00:00Z");
beforeEach(() => {
  sessionStorage.clear();
  vi.stubEnv("NEXT_PUBLIC_RISK_MONITOR_ENABLED", "true");
  stored = status();
  calls = [];
  fail = null;
  unavailable = null;
  after = null;
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const method = init?.method ?? "GET";
    const path = new URL(String(input), "http://test.local").pathname;
    calls.push({ method, path, body: init?.body ? JSON.parse(String(init.body)) : null });
    const failing = method === "GET" ? unavailable : fail;
    if (method !== "GET" && after) stored = after(method, path);
    return new Response(
      JSON.stringify({
        data: failing ? null : stored,
        error: failing ? { code: failing.code, message: "x" } : null,
        meta: { request_id: "r" },
      }),
      { status: failing?.status ?? 200, headers: { "Content-Type": "application/json" } },
    );
  });
});

const user = userEvent.setup();
const show = (props: Partial<Parameters<typeof MonitorLimit>[0]> = {}) =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MonitorLimit portfolioId="pf1" portfolioName="Book A" shockPct={-0.1} limitUsd={null} {...props} />
    </QueryClientProvider>,
  );
const press = async (name: string | RegExp) => user.click(await screen.findByRole("button", { name }));
const changes = () => calls.filter((c) => c.method !== "GET");

describe("the card", () => {
  it("does not exist, and asks nothing, while the switch is off", () => {
    vi.stubEnv("NEXT_PUBLIC_RISK_MONITOR_ENABLED", "");
    const { container } = show();
    expect(container).toBeEmptyDOMElement();
    expect(calls).toEqual([]);
  });

  it("starts nothing until the user confirms every part", async () => {
    stored = NONE;
    after = () => status({ last_check: null, history: [], limit: { ...RULE, version: 1, max_loss_usd: 1500.5 } });
    show();
    await press("Set it up");
    const form = screen.getByRole("form", { name: "The limit to check" });
    expect(within(form).getByLabelText("If everything you hold")).toHaveFocus();
    // No amount is suggested.
    const amount = within(form).getByLabelText(/most you could accept losing, in US dollars/);
    expect(amount).toHaveValue("");
    expect(form).toHaveTextContent("Portfolio: Book A, the whole account.");
    expect(form).toHaveTextContent("One check after each market close");
    await press("Confirm and start checking");
    expect(within(form).getByRole("alert")).toHaveTextContent("Enter an amount.");
    expect(changes()).toEqual([]);

    await user.type(amount, "1,500.50");
    await press("Confirm and start checking");
    expect(changes()).toEqual([
      {
        method: "PUT", path: "/api/v1/risk/limits/pf1",
        body: {
          confirmed: true, version: 0, shock_pct: -0.1, max_loss_usd: 1500.5, currency: "USD",
          scope: "whole_account", frequency: "each_close",
        },
      },
    ]);
    expect(await screen.findByText("Watching")).toBeInTheDocument();
    expect(screen.getByText(/at most \$1,500.50 lost/)).toBeInTheDocument();
    expect(screen.getByText(/Not checked yet. The first check is after the next market close/)).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Your watched limit" })).toHaveFocus();
  });

  it("starts from the user's own move and limit, and never sends them by itself", async () => {
    stored = NONE;
    show({ shockPct: -0.2, limitUsd: 1800 });
    await press("Set it up");
    expect(screen.getByLabelText("If everything you hold")).toHaveValue("-0.2");
    expect(screen.getByLabelText(/most you could accept losing/)).toHaveValue("1800");
    await press("Cancel");
    expect(changes()).toEqual([]);
  });

  it.each([
    ["the switch is off and there is no limit", { ...NONE, not_watching: "off" as const, message: "Off." }, null],
    ["the server has no place for limits", NONE, { status: 503, code: "not_provisioned" }],
  ])("is not offered when %s", async (_, answer, failing) => {
    stored = answer;
    unavailable = failing;
    const { container } = show();
    await waitFor(() => expect(container).toBeEmptyDOMElement());
    expect(calls).toHaveLength(1);
  });

  it("keeps showing a limit that is no longer checked, and says so", async () => {
    stored = status({ watching: false, not_watching: "off", message: "Nothing is being checked." });
    show();
    expect(await screen.findByText("Nothing is being checked.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Delete" })).toBeInTheDocument();
  });

  it("calls nothing watched when the server says checks do not happen", async () => {
    stored = status({
      watching: false, not_watching: "job_not_reporting",
      message: "The daily check has not run since the last close, so this limit is not being watched right now.",
    });
    show();
    expect(await screen.findByText("Not watching")).toBeInTheDocument();
    expect(screen.queryByText("Watching")).not.toBeInTheDocument();
    expect(screen.getByText(/has not run since the last close/)).toBeInTheDocument();
  });
});

describe("a check", () => {
  it.each([
    [check(), "$100 under your limit. The loss would be $1,900, your limit was $2,000."],
    [check({ state: "at_limit", loss_usd: 2000, remaining_usd: 0 }), "Exactly at your limit."],
    [check({ state: "over", loss_usd: 2100.5, remaining_usd: -100.5 }), "$100.50 over your limit."],
  ])("says where the loss stands against the limit", async (last_check, words) => {
    stored = status({ last_check });
    show();
    expect(await screen.findByText(/Last check, Dec 17 close/)).toBeInTheDocument();
    expect(screen.getByText(/Last check/).closest("p")).toHaveTextContent(words);
  });

  it("without enough data is no result: no amount, and not under the limit", async () => {
    stored = status({
      last_check: check({
        state: "unknown", change: "not_enough_data", loss_usd: null, remaining_usd: null,
        reason: "no_price", blocked_by: ["BBB"], message: "No price was found for BBB.",
      }),
    });
    show();
    const last = (await screen.findByText(/Last check/)).closest("p")!;
    expect(last).toHaveTextContent("Could not be checked. No price was found for BBB.");
    expect(last).not.toHaveTextContent(/under|\$/);
  });

  it("says when the portfolio was saved after it", async () => {
    stored = status({ account_saved_since: true });
    show();
    expect(await screen.findByText(/You saved this portfolio after that check/)).toBeInTheDocument();
  });

  it("shows no amount when amounts are hidden, in words or in the form", async () => {
    sessionStorage.setItem("mm:account:hide-amounts", "true");
    stored = status({ last_check: check({ state: "over", remaining_usd: -100, loss_usd: 2100 }) });
    const { container } = show();
    expect(await screen.findByText("Over your limit.")).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/\$\s?\d|2,?[01]00/);
    await press("Edit");
    expect(screen.getByLabelText(/most you could accept losing/)).toHaveValue("");
  });
});

describe("keeping it", () => {
  it("marks one notice as read", async () => {
    const notice = check({ id: "n1", state: "over", change: "went_over", is_notice: true });
    stored = status({ unread: [notice] });
    after = () => status();
    show();
    expect(await screen.findByText("Went over your limit")).toBeInTheDocument();
    await press("Mark as read: Went over your limit, Dec 17");
    expect(changes()).toMatchObject([{ method: "POST", path: "/api/v1/risk/limits/pf1/notices/n1/read" }]);
    await waitFor(() => expect(screen.queryByText("Went over your limit")).not.toBeInTheDocument());
  });

  it("says in the notice how a first check ended, and lists checks once there are two", async () => {
    const first = check({ id: "n1", state: "over", change: "first_check", loss_usd: 2200, remaining_usd: -200, is_notice: true });
    stored = status({ unread: [first], last_check: first, history: [first] });
    const view = show();
    expect(await screen.findByText("First check: over your limit")).toBeInTheDocument();
    expect(screen.queryByText("All checks")).not.toBeInTheDocument();
    view.unmount();
    stored = status({ history: [check({ id: "c2" }), first] });
    show();
    expect(await screen.findByText("All checks")).toBeInTheDocument();
  });

  it("pauses, resumes, and changes the version that is on screen", async () => {
    after = () => status({
      limit: { ...RULE, status: "paused" }, watching: false, not_watching: "paused",
      message: "Paused. Nothing is checked until you resume.",
    });
    show();
    await press("Pause");
    expect(await screen.findByText("Paused")).toBeInTheDocument();
    await press("Resume");
    await press("Edit");
    await press("Confirm and keep it paused"); // it still is, in this stand-in
    expect(changes().map((c) => `${c.method} ${c.path}`)).toEqual([
      "POST /api/v1/risk/limits/pf1/pause", "POST /api/v1/risk/limits/pf1/resume", "PUT /api/v1/risk/limits/pf1",
    ]);
    expect(changes()[2].body).toMatchObject({ version: 3, max_loss_usd: 2000 });
  });

  it("asks before it deletes, with keeping it as the first choice", async () => {
    after = () => NONE;
    show();
    await press("Delete");
    expect(screen.getByRole("button", { name: "Keep it" })).toHaveFocus();
    expect(changes()).toEqual([]);
    await press("Delete this limit");
    expect(changes()).toMatchObject([{ method: "DELETE", path: "/api/v1/risk/limits/pf1" }]);
    expect(await screen.findByRole("button", { name: "Set it up" })).toBeInTheDocument();
  });

  it("after a lost answer shows what is stored instead of saying it failed", async () => {
    fail = { status: 500, code: "server_error" };
    after = () => status({ limit: { ...RULE, version: 4, max_loss_usd: 900 } });
    show();
    await press("Edit");
    await user.clear(screen.getByLabelText(/most you could accept losing/));
    await user.type(screen.getByLabelText(/most you could accept losing/), "900");
    await press("Confirm and start checking");
    expect(await screen.findByRole("alert")).toHaveTextContent("We do not know if that went through.");
    expect(await screen.findByText(/at most \$900 lost/)).toBeInTheDocument();
  });

  it("names a change made somewhere else", async () => {
    fail = { status: 409, code: "limit_changed" };
    show();
    await press("Pause");
    expect(await screen.findByRole("alert")).toHaveTextContent("changed somewhere else");
  });

  it("an answer for another portfolio is a failure, never this one's limit", async () => {
    stored = status({ portfolio_id: "pf2" });
    show();
    expect(await screen.findByText(/we do not know if it is being checked/)).toBeInTheDocument();
    expect(screen.queryByText(/\$2,000/)).not.toBeInTheDocument();
  });
});
