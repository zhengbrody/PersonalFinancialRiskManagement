/**
 * The unified /analyze workspace: signed-in → 5 URL-tabbed stages, tab drives
 * ?view=, and the Action Plan stage surfaces saved plans. Driven end-to-end
 * against the mocked backend (the deep useActiveScore / report / plans trees
 * are painful to unit-test).
 */

import { test, expect } from "./support/fixtures";
import { seedSession } from "./support/auth";
import { SCORE } from "./support/mock-api";

test.describe("analyze workspace", () => {
  test.beforeEach(async ({ page }) => {
    await seedSession(page);
  });

  test("renders the 5 stages", async ({ page }) => {
    await page.goto("/analyze");
    for (const label of ["Overview", "Drivers", "Stress Test", "Action Plan", "History"]) {
      await expect(page.getByRole("tab", { name: label })).toBeVisible();
    }
  });

  test("switching a tab updates ?view= and shows the stage", async ({ page }) => {
    await page.goto("/analyze?view=overview");
    await page.getByRole("tab", { name: "Action Plan" }).click();
    await expect(page).toHaveURL(/view=plan/);
    // The Action Plan stage's saved-plans card is visible (empty state here).
    await expect(page.getByText("Saved risk plans")).toBeVisible();
    await expect(page.getByText(/No saved plans yet/)).toBeVisible();
  });

  test("deep-links straight to a stage via ?view=", async ({ page }) => {
    await page.goto("/analyze?view=stress");
    await expect(page.getByRole("heading", { name: "Test a change", exact: true })).toBeVisible();
  });

  test("the market-move sweep and the frontier run only when opened", async ({ page }) => {
    const envelope = (data: unknown) =>
      JSON.stringify({ data, error: null, meta: { request_id: "e2e" } });
    let frontierCalls = 0;
    let sweepCalls = 0;
    await page.route("**/api/v1/risk/scenarios", (route) => {
      sweepCalls += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: envelope({
          total_value: 100000,
          scenarios: [
            { shock_pct: -0.3, pnl_pct: -0.27, portfolio_value: 73000 },
            { shock_pct: 0, pnl_pct: 0, portfolio_value: 100000 },
            { shock_pct: 0.3, pnl_pct: 0.27, portfolio_value: 127000 },
          ],
        }),
      });
    });
    await page.route("**/api/v1/risk/efficient_frontier", (route) => {
      frontierCalls += 1;
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: envelope({
          frontier: [
            { vol: 0.08, ret: 0.04 },
            { vol: 0.12, ret: 0.07 },
            { vol: 0.18, ret: 0.1 },
          ],
          current: { vol: 0.14, ret: 0.06 },
          risk_free_rate: 0.045,
        }),
      });
    });

    await page.goto("/analyze?view=stress");
    const sweep = page.getByRole("button", { name: /If the market index moves/ });
    await expect(sweep).toBeVisible();
    expect(sweepCalls).toBe(0);
    await sweep.click();
    await expect(page.getByTestId("scenario-chart")).toBeVisible();
    await expect(page.getByText(/−30% market crash/)).toBeVisible();

    expect(frontierCalls).toBe(0);
    const frontier = page.getByRole("button", { name: /Your mix and the efficient frontier/ });
    await frontier.click();
    await expect(page.getByTestId("frontier-chart")).toBeVisible();
    await sweep.click();
    await frontier.click();
    expect([sweepCalls, frontierCalls]).toEqual([1, 1]);

    // Nothing on the stage is wider than the screen.
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
  });

  test("saved transactions show the account's real return and can be downloaded", async ({ page }) => {
    const json = (data: unknown) => ({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({ data, error: null, meta: { request_id: "e2e" } }),
    });
    const year = { year: 2025, deposits: 10000, withdrawals: 0, net_contributions: 10000,
      dividends: 12, interest: 0, margin_interest: 0, bonuses: 0, fees: 0, events: 3 }; // prettier-ignore
    await page.route("**/api/v1/portfolios/*/transactions", (route) =>
      route.fulfill(json({
        batches: [{ id: "b1", source: "robinhood_activity", date_from: "2025-01-02",
          date_to: "2025-11-01", rows_received: 3, rows_stored: 3, created_at: "2025-11-02T00:00:00Z" }],
        years: [year], events: 3, first_on: "2025-01-02", last_on: "2025-11-01",
      })),
    ); // prettier-ignore
    await page.route("**/api/v1/portfolios/*/transactions/performance", (route) =>
      route.fulfill(json({
        realized: { years: [{ year: 2025, stocks: 420, options: -80, total: 340 }],
          excluded: [{ name: "ZETA", reason: "cost_unknown" }] },
        account: { available: true, reasons: [], mismatched: [], ledger_cash: 0, saved_cash: 0,
          since: "2025-01-02", deposited: 10000, withdrawn: 0, includes_free_shares: false, gain: 1234, return_on_deposits: 0.1234,
          annualized_return: null },
      })),
    ); // prettier-ignore
    await page.route("**/api/v1/portfolios/*/transactions/events", (route) =>
      route.fulfill(json({ events: [{ occurred_on: "2025-01-02", kind: "deposit", amount: 10000 }] })),
    );

    await page.goto("/analyze?view=history");
    const card = page.getByTestId("ledger-performance");
    await expect(card.getByText("+$1,234")).toBeVisible();
    await expect(card.getByText(/Not included/)).toContainText("ZETA");

    // The layout viewport grows to fit overflowing content on mobile, so
    // compare with the device's own width.
    const width = page.viewportSize()!.width;
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(width + 1);

    const download = page.waitForEvent("download");
    await page.getByRole("button", { name: "Download as CSV" }).click();
    expect((await download).suggestedFilename()).toBe("mindmarket-transactions.csv");
  });

  test("stress tools open on request; backtest and attribution live in History", async ({ page }) => {
    let factorCalls = 0;
    await page.route("**/api/v1/risk/factor_stress", (route) => {
      factorCalls += 1;
      return route.fulfill({ status: 503, contentType: "application/json",
        body: JSON.stringify({ data: null, error: { code: "service_unavailable", message: "x" }, meta: { request_id: "e2e" } }) });
    });
    await page.goto("/analyze?view=stress");
    await expect(page.getByText("Deeper stress tools")).toBeVisible();
    const lab = page.getByRole("button", { name: /Factor stress lab/ });
    await expect(lab).toHaveAttribute("aria-pressed", "false");
    expect(factorCalls).toBe(0);
    await lab.click();
    await expect(lab).toHaveAttribute("aria-pressed", "true");
    await expect.poll(() => factorCalls).toBeGreaterThan(0);

    await page.getByRole("tab", { name: "History" }).click();
    await expect(page).toHaveURL(/view=history/);
    await expect(page.getByRole("button", { name: "Run backtest" })).toBeVisible();
    await expect(page.getByRole("button", { name: "Run attribution" })).toBeVisible();
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
  });

  for (const [from, view, landmark] of [
    ["/risk", "drivers", "See what is driving risk"],
    ["/scenarios", "stress", "Test a change"],
    ["/quant", "stress", "Deeper stress tools"],
  ] as const) {
    test(`the retired ${from} page lands on the ${view} stage`, async ({ page }) => {
      await page.goto(from);
      await expect(page).toHaveURL(new RegExp(`/analyze\\?view=${view}$`));
      await expect(page.getByText(landmark).first()).toBeVisible();
    });
  }

  test("overview shows the risk outlook in dollars, with the margin distance", async ({ page }) => {
    await page.route("**/api/v1/risk/score_from_active", (route) => {
      const score = {
        ...SCORE,
        risk_outlook: {
          basis_value: 100000,
          swings: [
            { horizon_days: 1, typical_pct: 0.01, typical_usd: 1000, bad_pct: 0.01645, bad_usd: 1645 },
            { horizon_days: 5, typical_pct: 0.0224, typical_usd: 2236, bad_pct: 0.0368, bad_usd: 3678 },
            { horizon_days: 21, typical_pct: 0.0458, typical_usd: 1234583, bad_pct: 0.0754, bad_usd: 12345678 },
          ],
          swings_unavailable_reason: null,
          excludes_options: true,
          margin: {
            status: "comfortable",
            decline_to_call_pct: 0.5556,
            bad_month_decline_pct: 0.0503,
            bad_month_reaches_line: false,
          },
          notes: ["Real markets have fatter tails, so the worst periods can be worse than this."],
        },
      };
      return route.fulfill({
        status: 200,
        contentType: "application/json",
        body: JSON.stringify({ data: score, error: null, meta: { request_id: "e2e" } }),
      });
    });

    await page.goto("/analyze?view=overview");
    const card = page.getByTestId("risk-outlook");
    await expect(card.getByText("−$1,645")).toBeVisible();
    await expect(card.getByText("−$12,345,678")).toBeVisible();
    await expect(card.getByText(/could fall about 55.6% together/)).toBeVisible();
    await expect(card.getByText(/would not reach that point/)).toBeVisible();
    await expect(card.getByText(/options are not included/)).toBeVisible();
    await expect(card.getByText(/fatter tails/)).toBeVisible();
    // document.documentElement.clientWidth grows with an overflowing page on mobile, so compare with the
    // device's own width instead.
    const rightEdge = await card.evaluate((el) =>
      Math.max(...[el, ...el.querySelectorAll("*")].map((n) => n.getBoundingClientRect().right)),
    );
    expect(rightEdge).toBeLessThanOrEqual(page.viewportSize()!.width);
    const clippedText = await card.evaluate((el) =>
      [...el.querySelectorAll("p")].some((n) => n.scrollWidth > n.clientWidth + 1),
    );
    expect(clippedText).toBe(false);
  });

  test("overview still works when the backend sends no risk outlook", async ({ page }) => {
    await page.goto("/analyze?view=overview");
    await expect(page.getByTestId("analyze-overall-score")).toBeVisible();
    await expect(page.getByTestId("risk-outlook")).toHaveCount(0);
  });
});
