/**
 * The shortest path a new user takes: no portfolio → add holdings → see a
 * score → answer Risk Fit next to it. Plus where /score goes now: signed-in
 * visitors to their own score, everyone else to the public sandbox.
 */

import { test, expect } from "./support/fixtures";
import { E2E_USER, seedSession } from "./support/auth";
import type { Page } from "@playwright/test";

const ok = (data: unknown) => ({
  status: 200,
  contentType: "application/json",
  body: JSON.stringify({ data, error: null, meta: { request_id: "e2e" } }),
});
const fail = (status: number, code: string) => ({
  status,
  contentType: "application/json",
  body: JSON.stringify({ data: null, error: { code, message: code }, meta: { request_id: "e2e" } }),
});

async function expectNoSidewaysScroll(page: Page) {
  const extra = await page.evaluate(
    () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
  expect(extra).toBeLessThanOrEqual(1);
}

/** An account that owns nothing until it creates its first portfolio. */
async function emptyAccount(page: Page) {
  const created: Record<string, unknown>[] = [];
  await page.route("**/api/v1/portfolios/me", (route) =>
    route.fulfill(ok({ user_id: E2E_USER.id, email: E2E_USER.email, portfolios: created })),
  );
  await page.route("**/api/v1/portfolios", (route) => {
    if (route.request().method() !== "POST") return route.fallback();
    const sent = route.request().postDataJSON();
    // The backend makes a first portfolio the active one.
    created.push({
      id: "pf-first", user_id: E2E_USER.id, margin_loan: 0, contributed_capital: 0,
      cash_balance: 0, created_at: null, updated_at: null, ...sent, is_default: true,
    });
    return route.fulfill(ok(created[0]));
  });
  await page.route("**/api/v1/risk/score_from_active", (route) =>
    created.length === 0
      ? route.fulfill(fail(422, "no_active_portfolio"))
      : route.fallback(),
  );
  return created;
}

test.describe("first run", () => {
  test.beforeEach(async ({ page }) => {
    await seedSession(page);
  });

  test("empty account → add holdings → score → Risk Fit, without leaving the score", async ({ page }) => {
    const created = await emptyAccount(page);
    await page.goto("/");
    await page.getByRole("link", { name: "Create a portfolio" }).click();

    await expect(page.getByRole("heading", { name: "Add your holdings", level: 1 })).toBeVisible();
    await expect(page.getByLabel("Portfolio name")).toHaveValue("My portfolio");
    await expect(page.getByText("Import from your broker")).toBeVisible();
    await expect(page.getByLabel("Ticker 1")).toHaveValue("");
    await expectNoSidewaysScroll(page);

    const create = page.getByRole("button", { name: "Create portfolio" });
    await expect(create).toBeDisabled();
    await page.getByRole("button", { name: "Type them in" }).click();
    await expect(page.getByLabel("Ticker 1")).toBeFocused();
    await page.keyboard.type("SPY");
    await page.keyboard.press("Tab");
    await page.keyboard.type("10");
    await create.click();

    await expect(page).toHaveURL(/\/analyze\?view=overview$/);
    await expect(page.getByTestId("analyze-overall-score")).toHaveText("782");
    expect(created).toHaveLength(1);
    expect(created[0]).toMatchObject({ name: "My portfolio", holdings: { SPY: { shares: 10 } } });
    // The details are there, folded.
    await expect(page.getByText("All score details")).toBeVisible();
    await expect(page.getByText("The figures behind the score")).toBeHidden();
    await expectNoSidewaysScroll(page);

    const prompt = page.getByTestId("risk-fit-prompt");
    await expect(prompt).toContainText("assumes a balanced risk level");
    await prompt.getByLabel("Risk tolerance").selectOption("2");
    const rescored = page.waitForRequest("**/api/v1/risk/score_from_active");
    await prompt.getByRole("button", { name: "Confirm preferences" }).click();
    await rescored;
    await expect(page.getByText("Risk Fit saved.")).toBeFocused();
    await expect(prompt).toHaveCount(0);
    await expect(page).toHaveURL(/\/analyze\?view=overview$/);

    await page.getByText("All score details").click();
    await expect(page.getByText("The figures behind the score")).toBeVisible();
    await expectNoSidewaysScroll(page);
  });

  test("Analyze invites an empty account to add a portfolio", async ({ page }) => {
    await emptyAccount(page);
    await page.goto("/analyze?view=overview");
    await expect(page.getByText("No portfolio yet", { exact: true })).toBeVisible();
    await page.getByRole("link", { name: /Create your first portfolio/ }).click();
    await expect(page).toHaveURL(/\/portfolios\/new$/);
  });

  test("the Risk Fit question stays away when preferences are unavailable", async ({ page }) => {
    await page.route("**/api/v1/copilot/preferences", (route) =>
      route.fulfill(fail(503, "service_unavailable")),
    );
    await page.goto("/analyze?view=overview");
    await expect(page.getByTestId("analyze-overall-score")).toBeVisible();
    await expect(page.getByTestId("risk-fit-prompt")).toHaveCount(0);
  });

  test("Today's Risk Fit step opens on the question itself", async ({ page }) => {
    await page.route("**/api/v1/journey", (route) =>
      route.fulfill(ok({ first_portfolio_at: "2026-01-01", first_score_at: "2026-01-01" })),
    );
    await page.goto("/");
    await page.getByRole("link", { name: "Set Risk Fit" }).click();
    await expect(page).toHaveURL(/\/analyze\?view=overview#risk-fit$/);
    await expect(page.getByTestId("analyze-overall-score")).toBeVisible();
    const question = page.getByTestId("risk-fit-prompt").getByLabel("Risk tolerance");
    await expect(question).toBeFocused();
    await expect(question).toBeInViewport();
  });

  test("a score that cannot be refreshed after Risk Fit stays on screen, and says so", async ({ page }) => {
    await page.goto("/analyze?view=overview");
    await expect(page.getByTestId("analyze-overall-score")).toHaveText("782");
    let down = true;
    await page.route("**/api/v1/risk/score_from_active", (route) =>
      down ? route.fulfill(fail(500, "server_error")) : route.fallback(),
    );
    const prompt = page.getByTestId("risk-fit-prompt");
    await prompt.getByLabel("Risk tolerance").selectOption("4");
    await prompt.getByRole("button", { name: "Confirm preferences" }).click();
    await expect(page.getByText("We could not update your score just now.")).toBeVisible();
    await expect(page.getByTestId("analyze-overall-score")).toHaveText("782");
    down = false;
    await page.getByRole("button", { name: "Try again" }).click();
    await expect(page.getByText("We could not update your score just now.")).toHaveCount(0);
  });

  test("/score sends a signed-in user to their own score", async ({ page }) => {
    await page.goto("/score");
    await expect(page).toHaveURL(/\/analyze\?view=overview$/);
    await expect(page.getByTestId("analyze-overall-score")).toHaveText("782");
  });
});

test.describe("the public /score sandbox", () => {
  test("still scores for an anonymous visitor, labelled as illustrative", async ({ page }) => {
    const sent: unknown[] = [];
    await page.route("**/api/v1/risk/score", (route) => {
      sent.push(route.request().postDataJSON());
      return route.fulfill(
        ok({
          overall_score: 611,
          analysis_mode: "synthetic_demo",
          risk_preference: 3,
          risk_target: {},
          metrics: {
            annual_return: 0.05, annual_volatility: 0.12, sharpe_ratio: 0.4, max_drawdown: 0.1,
            var_95_daily: 0.012, cvar_95_daily: 0.02, beta_to_benchmark: 0.7, total_value: 100000,
            cash_weight: 0, data_coverage: 1, observations: 252,
            data_quality_notes: ["returns matrix synthesised for the illustrative sandbox"],
          },
          dimensions: {
            risk_match: { name: "Risk Match", score: 7, status: "good", detail: "" },
          },
        }),
      );
    });
    await page.goto("/score");
    await expect(page.getByRole("heading", { name: "Score any portfolio" })).toBeVisible();
    await page.getByRole("button", { name: "Run score" }).click();
    await expect(page.getByTestId("score-page-overall")).toHaveText("611");
    await expect(page.getByText("Illustrative Portfolio Health Score")).toBeVisible();
    await expect(page.getByText(/not live history for the tickers/)).toBeVisible();
    for (const tab of ["Overview", "Drivers"]) {
      await expect(page.getByRole("tab", { name: tab })).toBeVisible();
    }
    await expect(page).toHaveURL(/\/score$/);
    expect(sent).toHaveLength(1);
    await expectNoSidewaysScroll(page);
  });
});
