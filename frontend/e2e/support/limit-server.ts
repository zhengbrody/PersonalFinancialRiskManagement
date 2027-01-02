/**
 * The watched limit of one portfolio, kept the way the service keeps it: one
 * rule with a version, checks that only the job adds, notices that stay unread
 * until they are read. Nothing here decides a figure; specs give the checks.
 */

import type { Page } from "@playwright/test";

type Check = {
  state: "ok" | "at_limit" | "over" | "unknown";
  change: string;
  session: string;
  loss_usd: number | null;
  is_notice?: boolean;
  message?: string;
};
type Rule = { version: number; shock_pct: number; max_loss_usd: number; status: "active" | "paused" };

const reply = (data: unknown, status = 200) => ({
  status,
  contentType: "application/json",
  body: JSON.stringify({
    data: status === 200 ? data : null,
    error: status === 200 ? null : data,
    meta: { request_id: "e2e-stub", elapsed_ms: 0 },
  }),
});

export async function limitServer(page: Page) {
  let rule: Rule | null = null;
  let checks: (Required<Omit<Check, "message">> & { id: string; message: string | null; read: boolean; limit_usd: number })[] = [];
  const calls: { method: string; path: string; body: unknown }[] = [];

  const shown = (c: (typeof checks)[number]) => ({
    ...c, remaining_usd: c.loss_usd === null ? null : c.limit_usd - c.loss_usd,
    shock_pct: rule!.shock_pct, rule_version: rule!.version, method_version: "account-value-v2",
    account_saved: false, reason: c.state === "unknown" ? "no_price" : null, blocked_by: [],
    checked_at: `${c.session}T22:30:00Z`,
  }); // prettier-ignore
  const status = (portfolioId: string) => {
    const why = !rule ? "no_limit" : rule.status === "paused" ? "paused" : null;
    return {
      portfolio_id: portfolioId,
      limit: rule && {
        ...rule, currency: "USD", scope: "whole_account", frequency: "each_close",
        consented_at: "2026-12-16T15:00:00Z", updated_at: "2026-12-16T15:00:00Z",
      },
      watching: why === null, not_watching: why,
      message: why === "paused" ? "Paused. Nothing is checked until you resume." : why && "No limit is set for this portfolio.",
      job_reported_at: "2026-12-17T22:30:00Z",
      last_check: checks.length ? shown(checks[0]) : null, account_saved_since: false,
      history: checks.map(shown), unread: checks.filter((c) => c.is_notice && !c.read).map(shown),
    }; // prettier-ignore
  };

  await page.route("**/api/v1/risk/limits/**", (route) => {
    const method = route.request().method();
    const path = new URL(route.request().url()).pathname.split("/risk/limits/")[1];
    const [portfolioId, what, checkId] = path.split("/");
    const body = route.request().postDataJSON() as (Rule & { confirmed: boolean }) | null;
    if (method !== "GET") calls.push({ method, path, body });
    if (method === "PUT") {
      if (!body!.confirmed || body!.version !== (rule?.version ?? 0)) {
        return route.fulfill(reply({ code: "limit_changed", message: "Changed." }, 409));
      }
      rule = { version: body!.version + 1, shock_pct: body!.shock_pct, max_loss_usd: body!.max_loss_usd, status: "active" };
    } else if (method === "DELETE") {
      [rule, checks] = [null, []];
    } else if (what === "pause" || what === "resume") {
      rule!.status = what === "pause" ? "paused" : "active";
    } else if (what === "notices") {
      checks.find((c) => c.id === checkId)!.read = true;
    }
    return route.fulfill(reply(status(portfolioId)));
  });

  return {
    /** What was asked for besides reading. */
    calls,
    /** One run of the job after a close, with nobody looking. */
    checked(check: Check) {
      if (rule?.status !== "active") return;
      checks = [
        { is_notice: false, message: null, ...check, id: `c${checks.length + 1}`, read: false, limit_usd: rule.max_loss_usd },
        ...checks,
      ];
    },
  };
}
