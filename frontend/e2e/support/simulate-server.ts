/** The account endpoints for one or more made-up books, as page routes. */

import type { Page, Route } from "@playwright/test";
import {
  type Book,
  type CompareBody,
  compare,
  incompleteError,
  overview,
  portfolioRow,
  review,
  savedPlan,
  savedPlanRow,
} from "./simulate-fixtures";

type Failure = { status: number; error: { code: string; message: string; details?: object } };

export async function mockAccount(page: Page, books: Book[]) {
  const server = {
    requests: [] as string[],
    /** Set to answer the next saves with this instead. The plan is stored anyway. */
    saveAnswer: null as Failure | null,
    /** Set to hold comparisons until it resolves. */
    hold: null as Promise<void> | null,
    reviewOver: {} as Record<string, unknown>,
    plans: [] as ReturnType<typeof savedPlan>[],
  };
  let active = books[0];
  let last: ReturnType<typeof compare>;

  page.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (pathname.startsWith("/api/v1/")) server.requests.push(pathname.slice("/api/v1".length));
  });
  const send = (route: Route, data: unknown, failure?: Failure | null) =>
    route.fulfill({
      status: failure?.status ?? 200,
      contentType: "application/json",
      body: JSON.stringify({ data: failure ? null : data, error: failure?.error ?? null, meta: { request_id: "e2e" } }),
    });
  const book = (id: string | null) => books.find((b) => b.id === id) ?? active;

  await page.route("**/api/v1/portfolios/me", (route) =>
    send(route, { user_id: "e2e", email: null, portfolios: books.map((b) => portfolioRow(b, b === active)) }),
  );
  await page.route("**/api/v1/portfolios/*/activate", (route) => {
    active = book(new URL(route.request().url()).pathname.split("/").at(-2)!);
    return send(route, portfolioRow(active));
  });
  await page.route("**/api/v1/account/overview?**", (route) => {
    const query = new URL(route.request().url()).searchParams;
    return send(route, overview(book(query.get("expected_portfolio_id")), Number(query.get("shock_pct"))));
  });
  await page.route("**/api/v1/account/compare", async (route) => {
    const body = route.request().postDataJSON() as CompareBody;
    const of = book(body.expected_portfolio_id);
    if (of.gaps) return send(route, null, { status: 422, error: incompleteError(of) });
    if (server.hold) await server.hold;
    last = compare(of, body);
    return send(route, last);
  });
  await page.route("**/api/v1/account/compare/*/save", (route) => {
    const id = route.request().url().split("/").at(-2);
    const index = last.plans.findIndex((p) => p.result_id === id);
    const saved = savedPlan(last, index, (route.request().postDataJSON() as { review_at: string | null }).review_at);
    if (!server.plans.some((p) => p.plan_id === saved.plan_id)) server.plans.push(saved);
    return send(route, saved, server.saveAnswer);
  });
  await page.route("**/api/v1/account/plans/**", (route) => {
    const url = new URL(route.request().url());
    const reviewing = url.pathname.endsWith("/review");
    const id = url.pathname.split("/").at(reviewing ? -2 : -1);
    const saved = server.plans.find((p) => p.plan_id === id);
    if (!saved) return send(route, null, { status: 404, error: { code: "account_plan_missing", message: "Not found." } });
    return send(route, reviewing ? review(saved, server.reviewOver) : saved);
  });
  await page.route("**/api/v1/risk/plans?**", (route) => send(route, { plans: server.plans.map(savedPlanRow) }));
  return server;
}
