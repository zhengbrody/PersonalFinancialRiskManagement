/**
 * Background risk checks, played by a small local server. Only the event stream
 * really goes over a socket, because a mocked answer arrives in one piece; the
 * page still believes it talks to its own backend.
 */
import { createServer, type ServerResponse } from "node:http";
import type { AddressInfo } from "node:net";
import type { Page } from "@playwright/test";
import { E2E_USER } from "./auth";

export const BOOK = "33333333-3333-4333-8333-333333333333";
const AT = "2026-12-16T17:00:00+00:00";
export const RESULT = {
  portfolio_id: BOOK, result_id: "r1", methodology_version: "risk-check-v1", computed_at: AT,
  price_history_as_of: "2026-12-15", status: "limited", summary: "The finished check.",
  findings: [], metrics: [], strategies: [], limitations: [],
};

export async function serveChecks() {
  let run = { id: "", state: "queued", step: "queued", revision: 0, error_code: null as string | null };
  const open = new Set<ServerResponse>();
  const seen = { starts: 0, resumes: 0, cancels: 0, streams: [] as (string | undefined)[] };

  const frame = () => `id: ${run.revision}\nevent: status\ndata: ${JSON.stringify({
    v: 1, run_id: run.id, portfolio_id: BOOK, revision: run.revision, state: run.state, step: run.step, updated_at: AT,
  })}\n\n`;
  const ended = () => !["queued", "running"].includes(run.state);
  const http = createServer((request, response) => {
    const last = request.headers["last-event-id"] as string | undefined;
    seen.streams.push(last);
    response.writeHead(200, { "Content-Type": "text/event-stream", "Cache-Control": "no-store" });
    response.write(`: open\n\n${Number(last ?? -1) < run.revision ? frame() : ""}`);
    if (ended()) return void response.end('event: end\ndata: {"v":1,"reason":"finished"}\n\n');
    open.add(response);
    response.on("close", () => open.delete(response));
  });
  await new Promise<void>((ready) => http.listen(0, "127.0.0.1", ready));
  const port = (http.address() as AddressInfo).port;

  const body = () => ({ data: {
    ...run, portfolio_id: BOOK, created_at: AT, updated_at: AT, expires_at: "2026-12-17T17:00:00+00:00",
    result: run.state === "completed" ? RESULT : null,
  }, error: null, meta: { request_id: "e2e" } });

  return {
    seen,
    get watching() { return open.size; },
    /** The check has moved on; every open page hears of it. */
    step(state: string, step: string, error_code: string | null = null) {
      run = { ...run, state, step, error_code, revision: run.revision + 1 };
      for (const response of open) {
        response.write(frame());
        if (ended()) response.end('event: end\ndata: {"v":1,"reason":"finished"}\n\n');
      }
    },
    /** The network fails; the check does not. */
    drop() { for (const response of open) response.destroy(); },
    close: () => new Promise((done) => { http.close(done); http.closeAllConnections(); }),
    async mock(page: Page) {
      await page.route("**/api/v1/portfolios/me", (route) => route.fulfill({ json: { data: {
        user_id: E2E_USER.id, email: E2E_USER.email, portfolios: [{
          id: BOOK, user_id: E2E_USER.id, name: "My Portfolio", holdings: { AAA: { shares: 2 } }, is_default: true,
          margin_loan: 0, contributed_capital: 1000, cash_balance: 100, created_at: null, updated_at: null,
        }],
      }, error: null, meta: { request_id: "e2e" } } }));
      await page.route("**/api/v1/copilot/runs**", (route) => {
        seen.starts += 1;
        const asked = route.request().postDataJSON();
        run = { id: asked.id, state: "queued", step: "queued", revision: 0, error_code: null };
        return route.fulfill({ status: 202, json: body() });
      });
      await page.route("**/api/v1/copilot/runs/*", (route) => route.fulfill({ json: body() }));
      await page.route("**/api/v1/copilot/runs/*/resume", (route) => {
        seen.resumes += 1;
        run = { ...run, state: "queued", step: "queued", revision: run.revision + 1, error_code: null };
        return route.fulfill({ status: 202, json: body() });
      });
      await page.route("**/api/v1/copilot/runs/*/cancel", (route) => {
        seen.cancels += 1;
        this.step("cancelled", run.step);
        return route.fulfill({ json: body() });
      });
      await page.route("**/api/v1/copilot/runs/*/events?**", (route) =>
        route.continue({ url: `http://127.0.0.1:${port}${new URL(route.request().url()).pathname}` }),
      );
    },
  };
}
