/**
 * Testing a change on one account, from opening the form to looking at the
 * saved plan later. Amounts are worked out by hand from AAA $10,000,
 * BBB $6,000, CCC $4,000 and $5,000 cash.
 */

import type { Page } from "@playwright/test";
import research from "./fixtures/research-aaa.json";
import { seedSession } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { BOOK, GAP_BOOK, LOAN_BOOK } from "./support/simulate-fixtures";
import { mockAccount } from "./support/simulate-server";

const STRESS = "/analyze?view=stress#test-a-change";
const heading = (page: Page) => page.getByRole("heading", { name: "Test a change", exact: true });
const result = (page: Page) => page.getByRole("region", { name: "Result" });
const cells = (page: Page, label: RegExp) =>
  page
    .getByRole("table", { name: "Side by side" })
    .getByRole("row")
    .filter({ has: page.getByRole("rowheader", { name: label }) })
    .getByRole("cell");
const run = (page: Page) => page.getByRole("button", { name: "Run", exact: true }).click();

async function sell(page: Page, amount: string, funding: string, option = "Your change") {
  const box = page.getByRole("region", { name: option });
  await box.getByRole("radio", { name: "Sell" }).check();
  await box.getByLabel("Holding").selectOption("AAA");
  await box.getByLabel("Amount in dollars").fill(amount);
  await box.getByRole("radio", { name: funding }).check();
}

/** Nothing is wider than the screen, and nothing inside `main` sticks out of it. */
async function expectFits(page: Page) {
  const width = page.viewportSize()!.width;
  const widest = await page.locator("main").evaluate((main) =>
    Math.max(...[...main.querySelectorAll("*")].map((n) => n.getBoundingClientRect().right)),
  );
  expect(widest).toBeLessThanOrEqual(width + 1);
}

test.beforeEach(async ({ page }) => {
  await seedSession(page);
  // The fixed dates read the same on any day this runs. Each test has its own
  // page, so nothing else keeps this clock.
  await page.clock.setFixedTime(new Date("2026-12-18T17:00:00Z"));
});

test("a link lands on the test, with nothing filled in and nothing heavy started", async ({ page }) => {
  const server = await mockAccount(page, [BOOK]);
  await page.goto(STRESS);
  await expect(heading(page)).toBeInViewport();
  await expect(heading(page)).toBeFocused();
  await expect(page.getByTestId("keep-current")).toContainText("you would lose $2,000 (8.0% of your net equity)");
  for (const radio of await page.getByRole("region", { name: "Your change" }).getByRole("radio").all()) {
    await expect(radio).not.toBeChecked();
  }
  await expect(page.getByLabel("Amount in dollars")).toHaveValue("");
  await page.waitForLoadState("networkidle");
  expect(server.requests.filter((r) => r === "/account/overview")).toHaveLength(1);
  expect(server.requests.filter((r) => /^\/(risk|quant)\/(?!plans|journey)|account\/compare/.test(r))).toEqual([]);
});

test("keeps the account next to the change, saves it, and looks at it again later", async ({ page }) => {
  const server = await mockAccount(page, [BOOK]);
  await page.goto(STRESS);
  await page.getByLabel(/The most you would accept losing/).fill("1800");
  await expect(page.getByTestId("keep-current")).toContainText("That is $200 over your $1,800 limit.");
  await sell(page, "2000", "Keep it as cash");
  expect(server.requests.filter((r) => r === "/account/compare")).toHaveLength(0);
  await run(page);

  await expect(result(page).getByRole("heading").first()).toBeFocused();
  await expect(cells(page, /fell 10%/)).toHaveText(["−$2,000 (8.0%)", "−$1,800 (7.2%)$200 smaller loss"]);
  await expect(cells(page, /Room under your limit/)).toHaveText(["$200 over", "Exactly at it"]);
  await expect(cells(page, /rose 10% instead/)).toHaveText(["+$2,000", "+$1,800$200 smaller gain"]);
  await expect(cells(page, /^Cash/)).toHaveText(["$5,000", "$7,000+$2,000"]);
  await expect(cells(page, /^Net equity/)).toHaveText(["$25,000", "$25,000No change"]);
  expect(server.requests.filter((r) => r === "/account/compare")).toHaveLength(1);
  expect(server.requests).not.toContain("/risk/score");
  await expectFits(page);

  await page.getByRole("button", { name: "Save as a plan" }).click();
  const form = page.getByRole("form", { name: "Save as a plan" });
  await expect(form).toContainText("This saves an analysis. It does not change your holdings.");
  await expectFits(page);
  await form.getByRole("button", { name: "Save plan" }).click();
  await expect(page.getByText("Saved. Your holdings did not change.")).toBeVisible();

  await page.getByRole("tab", { name: "Action Plan" }).click();
  await expect(page.getByText("Checked when opened")).toBeVisible();
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await expect(page.getByText("Verified calculation")).toBeVisible();
  await expect(cells(page, /fell 10%/)).toHaveText(["−$2,000 (8.0%)"]);
  await page.getByRole("button", { name: "Compare with today" }).click();
  await expect(cells(page, /fell 10%/)).toHaveText(["−$2,000 (8.0%)", "−$2,100 (8.1%)$100 bigger loss"]);
  await expect(page.getByRole("region", { name: "What moved net equity" })).toContainText("Prices moved+$1,000");
  await expect(page.getByText("Holdings changes do not prove this plan was carried out.")).toBeVisible();
  await expectFits(page);

  await page.getByRole("button", { name: "Run it again" }).click();
  await expect(page).toHaveURL(/view=stress/);
  await expect(page.getByLabel("Amount in dollars")).toHaveValue("2000");
  await expect(result(page)).toHaveCount(0);
});

test("the whole side-by-side fits one phone screen after Run", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await mockAccount(page, [BOOK]);
  await page.goto(STRESS);
  await page.getByLabel(/The most you would accept losing/).fill("1800");
  await sell(page, "2000", "Keep it as cash");
  await run(page);
  await expect(result(page).getByRole("columnheader")).toContainText(["Measure", "Keep current", "Your change"]);
  const header = (await page.locator("header").first().boundingBox())!;
  const bar = (await page.getByRole("navigation", { name: "Mobile primary navigation" }).boundingBox())!;
  for (const label of [/fell 10%/, /Room under your limit/, /rose 10% instead/, /^Cash/, /^Loan/]) {
    for (const cell of await cells(page, label).all()) {
      const box = (await cell.boundingBox())!;
      expect(box.y).toBeGreaterThanOrEqual(header.y + header.height);
      expect(box.y + box.height).toBeLessThanOrEqual(bar.y);
    }
  }
});

test("with a loan, two options sit side by side and keep the same net equity", async ({ page }) => {
  const server = await mockAccount(page, [LOAN_BOOK]);
  await page.goto(STRESS);
  await sell(page, "2000", "Keep it as cash");
  await page.getByRole("button", { name: "Compare a second option" }).click();
  await sell(page, "2000", "Repay the loan", "Option 2");
  await run(page);
  await expect(cells(page, /^Cash/)).toHaveText(["$5,000", "$7,000+$2,000", "$5,000No change"]);
  await expect(cells(page, /^Loan/)).toHaveText(["$3,000", "$3,000No change", "$1,000−$2,000"]);
  await expect(cells(page, /^Net equity/)).toHaveText(["$22,000", "$22,000No change", "$22,000No change"]);
  await expect(result(page)).toContainText("Your borrowing rate is unknown");
  expect(server.requests.filter((r) => r === "/account/compare")).toHaveLength(1);
  await expectFits(page);
});

test("an edit makes the result out of date, and a late answer is dropped", async ({ page }) => {
  const server = await mockAccount(page, [BOOK]);
  await page.goto(STRESS);
  await sell(page, "2000", "Keep it as cash");
  await run(page);
  await expect(page.getByRole("button", { name: "Save as a plan" })).toBeVisible();
  await page.getByLabel("Amount in dollars").fill("2500");
  await expect(page.getByText(/These figures are out of date/)).toBeVisible();
  await expect(page.getByRole("button", { name: "Save as a plan" })).toHaveCount(0);

  let release!: () => void;
  server.hold = new Promise<void>((r) => (release = r));
  const answer = page.waitForResponse("**/api/v1/account/compare");
  await run(page);
  await page.getByLabel("Amount in dollars").fill("3000");
  release();
  await answer;
  await expect(page.getByRole("button", { name: "Run", exact: true })).toBeEnabled();
  await expect(page.getByText(/These figures are out of date/)).toBeVisible();
  await expect(result(page)).not.toContainText("$2,500");
});

test("a lost save answer is called unknown until a check finds it", async ({ page }) => {
  const server = await mockAccount(page, [BOOK]);
  server.saveAnswer = { status: 503, error: { code: "comparison_save_unconfirmed", message: "x" } };
  await page.goto(STRESS);
  await sell(page, "2000", "Keep it as cash");
  await run(page);
  await page.getByRole("button", { name: "Save as a plan" }).click();
  await page.getByRole("button", { name: "Save plan" }).click();
  await expect(page.getByText(/We do not know if this was saved/)).toBeVisible();
  await page.getByRole("button", { name: "Check", exact: true }).click();
  await expect(page.getByText("Saved. Your holdings did not change.")).toBeVisible();
});

test("an account with gaps shows what is known and names what is missing", async ({ page }) => {
  await mockAccount(page, [GAP_BOOK]);
  await page.goto(STRESS);
  const known = page.getByRole("status").filter({ hasText: "Known so far" });
  await expect(known).toContainText("ZZZ: We found no price.");
  await expect(known).toContainText("AAA $90 put, Jan 15, 2027: We have no price for this option.");
  await expect(known.getByRole("link", { name: "Fix this in Holdings" })).toHaveAttribute("href", "/portfolios");
  await expect(page.getByRole("button", { name: "Run", exact: true })).toBeDisabled();
  await expect(page.getByTestId("keep-current")).toHaveCount(0);
  await expectFits(page);
});

test("Research opens the same test with only the ticker filled in", async ({ page }) => {
  const server = await mockAccount(page, [BOOK]);
  await page.route("**/api/v1/research/AAA/bundle**", (route) =>
    route.fulfill({
      contentType: "application/json",
      body: JSON.stringify({ data: { bundle: research }, error: null, meta: { request_id: "e2e" } }),
    }),
  );
  await page.goto("/research?ticker=AAA");
  await page.getByRole("button", { name: "Test AAA in my portfolio" }).click();
  const drawer = page.getByRole("dialog");
  expect((await drawer.boundingBox())!.y).toBe(0);
  const box = drawer.getByRole("region", { name: "Your change" });
  await expect(box.getByLabel("Holding")).toHaveValue("AAA");
  await expect(box.getByLabel("Amount in dollars")).toHaveValue("");
  await box.getByRole("radio", { name: "Sell" }).check();
  await box.getByLabel("Amount in dollars").fill("2000");
  await box.getByRole("radio", { name: "Keep it as cash" }).check();
  await drawer.getByRole("button", { name: "Run", exact: true }).click();
  await expect(cells(page, /fell 10%/)).toHaveText(["−$2,000 (8.0%)", "−$1,800 (7.2%)$200 smaller loss"]);
  expect(server.requests).not.toContain("/risk/score");
  expect(await drawer.evaluate((el) => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});
