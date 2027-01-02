/**
 * Today and Holdings with a real browser: what is on the first phone screen,
 * that slow or failing extras never hold back the account value, and that one
 * book's figures never show under another's name. Figures are Book 1, worked out
 * by hand: 10,000 + 6,000 + 4,000 + 5,000 cash = 25,000; 10% off the stocks is
 * 2,000, which is 8% of 25,000.
 */

import type { Locator, Page } from "@playwright/test";
import { mixedOverview, partialOverview, overviewOf } from "./support/account-book";
import { E2E_USER, seedSession } from "./support/auth";
import { test, expect } from "./support/fixtures";
import { envelope } from "./support/mock-api";

const ok = (data: unknown) => ({ status: 200, contentType: "application/json", body: envelope(data) });
const down = {
  status: 503,
  contentType: "application/json",
  body: JSON.stringify({ data: null, error: { code: "service_unavailable", message: "" }, meta: { request_id: "e2e" } }),
};
const EXTRAS = /\/api\/v1\/(risk|journey|copilot)\b/;

test.beforeEach(async ({ page }) => {
  await seedSession(page);
  // The recorded dates read the same on any day this runs. Each test has its
  // own page, so nothing else keeps this clock.
  await page.clock.setFixedTime(new Date("2026-12-18T17:00:00Z"));
});

async function expectNoSidewaysScroll(page: Page) {
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    ),
  ).toBeLessThanOrEqual(1);
}

/** Fully on screen, between the header and the bottom bar. */
async function expectInFirstScreen(page: Page, what: Locator) {
  const box = (await what.boundingBox())!;
  const header = (await page.locator("header").first().boundingBox())!;
  const bar = (await page.getByRole("navigation", { name: "Mobile primary navigation" }).boundingBox())!;
  expect(box.y).toBeGreaterThanOrEqual(header.y + header.height);
  expect(box.y + box.height).toBeLessThanOrEqual(bar.y);
}

test("a phone shows the value, the main what-if and the next step without scrolling", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/");
  const value = page.getByTestId("today-net-equity");
  await expect(value).toHaveText("$25,000");
  await expect(page.getByText("+$100 (+0.50%)")).toBeVisible();
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  await expect(page.getByText("8.0% of net equity")).toBeVisible();
  const step = page.getByRole("region", { name: "What to look at next" });
  await expect(step.getByRole("link", { name: /See your Health Score/ })).toBeVisible();
  const test_ = page.getByRole("link", { name: "Test a change" });
  for (const part of [value, step, page.getByRole("slider"), page.getByTestId("scenario-pnl"), test_]) {
    await expectInFirstScreen(page, part);
  }
  await test_.click();
  await expect(page).toHaveURL(/\/analyze\?view=stress#test-a-change$/);
});

test("the user's own limit is compared in words and kept for the visit", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  await expect(page.getByTestId("limit-status")).toHaveCount(0);
  await page.getByLabel("The most you could accept losing in this move").fill("1800");
  await page.getByRole("button", { name: "Set limit" }).click();
  await expect(page.getByTestId("limit-status")).toHaveText("$200 over your limit of $1,800");
  await page.reload();
  await expect(page.getByTestId("limit-status")).toHaveText("$200 over your limit of $1,800");
  await page.getByLabel("Size of the move").selectOption({ label: "fell 20%" });
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$4,000");
  await expect(page.getByTestId("limit-status")).toHaveCount(0);
});

test("the account value does not wait for the score, plans, alerts or setup", async ({ page }) => {
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route(EXTRAS, async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto("/");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  const step = page.getByRole("region", { name: "What to look at next" });
  await expect(step).toContainText("Checking for anything that changed");
  const before = (await page.getByTestId("scenario-pnl").boundingBox())!.y;
  release();
  await expect(step.getByRole("link", { name: /See your Health Score/ })).toBeVisible();
  // The answer takes the place kept for it: nothing under a finger moves.
  expect(Math.abs((await page.getByTestId("scenario-pnl").boundingBox())!.y - before)).toBeLessThanOrEqual(1);
});

test("nothing moves when the account value arrives after the rest", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/v1/account/overview?**", async (route) => {
    await held;
    await route.fallback();
  });
  await page.goto("/");
  const chart = page.getByRole("slider");
  await expect(chart).toBeVisible();
  // The rest is there: the next step above the chart is one of several answers.
  await expect(page.getByRole("link", { name: "See your Health Score" })).toBeVisible();
  const before = (await chart.boundingBox())!.y;
  release();
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  // Only the closed "Why" line is new, and it is under everything you read first.
  expect(Math.abs((await chart.boundingBox())!.y - before)).toBeLessThanOrEqual(8);
});

test("a failed extra is named and retried in place", async ({ page }) => {
  let failing = true;
  await page.route("**/api/v1/risk/plans**", (route) =>
    failing ? route.fulfill(down) : route.fallback(),
  );
  await page.goto("/");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  const step = page.getByRole("region", { name: "What to look at next" });
  await expect(step).toContainText("We could not check your saved plans.");
  failing = false;
  await step.getByRole("button", { name: "Try again" }).click();
  await expect(step.getByRole("link", { name: /See your Health Score/ })).toBeVisible();
});

test("an account that could not be fully priced shows its gaps, not a net equity", async ({ page }) => {
  await page.route("**/api/v1/account/overview?**", (route) =>
    route.fulfill(ok(partialOverview("pf1", -0.1))),
  );
  for (const width of [320, 1280]) {
    await page.setViewportSize({ width, height: 800 });
    await page.goto("/");
    const value = page.getByRole("region", { name: "Account value" });
    await expect(value).toContainText("Known value");
    await expect(value).toContainText("3 of 5 holdings have a price, so this is not your net equity.");
    await expect(value.getByRole("link", { name: "Fix in Holdings" })).toBeVisible();
    await expect(page.getByRole("region", { name: /If all your stocks/ })).toContainText("known part only");
    await expect(page.getByRole("link", { name: /Health Score/ })).toContainText("known part only");
    await expect(page.getByRole("link", { name: "Test a change" })).toHaveCount(0);
    await expectNoSidewaysScroll(page);
  }
});

test("hiding amounts covers the page, the chart readout and the next visit to Holdings", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  await page.getByRole("button", { name: "Hide amounts" }).click();
  const main = page.locator("main");
  await expect(main).not.toContainText(/\$\s?\d/);
  await expect(page.getByRole("slider")).toHaveAttribute("aria-valuetext", /amount hidden/);
  await page
    .getByRole("navigation", { name: /primary navigation/i })
    .getByRole("link", { name: "Holdings", exact: true })
    .click();
  await expect(page.getByTestId("today-net-equity")).toHaveText("Hidden");
  // The list has to be there before its absence of amounts means anything. The
  // price of one share is public and says nothing about this account.
  await expect(page.getByRole("button", { name: /^AAA/ })).toBeVisible();
  const text = (await main.textContent())!;
  expect(text).toContain("Hidden at $100.00");
  expect(text.replace(/Hidden at \$[\d.,]+\d/g, "")).not.toMatch(/\$\s?\d/);
});

test("the chart is read with the keyboard, the mouse or a finger", async ({ page, isMobile }) => {
  await page.goto("/");
  const chart = page.getByRole("slider", { name: "Recorded account value by date" });
  await chart.focus();
  await expect(chart).toHaveAttribute("aria-valuetext", "Dec 17, $25,000");
  await page.keyboard.press("ArrowLeft");
  await expect(chart).toHaveAttribute("aria-valuetext", "Dec 16, $24,900");
  await page.keyboard.press("Home");
  await expect(chart).toHaveAttribute("aria-valuetext", "Sep 14, $21,480");
  const box = (await chart.boundingBox())!;
  const left = { x: 1, y: box.height / 2 };
  const right = { x: box.width - 1, y: box.height / 2 };
  await (isMobile ? chart.tap({ position: right }) : chart.hover({ position: right }));
  await expect(chart).toHaveAttribute("aria-valuetext", "Dec 17, $25,000");
  await (isMobile ? chart.tap({ position: left }) : chart.hover({ position: left }));
  await expect(chart).toHaveAttribute("aria-valuetext", "Sep 14, $21,480");
});

test("switching portfolios never shows one book's figures under the other's name", async ({ page }) => {
  const names = { pf1: "Everyday", pf2: "Second" } as const;
  const worth = { pf1: 25_000, pf2: 91_000 };
  let active: "pf1" | "pf2" = "pf1";
  let release = () => {};
  const held = new Promise<void>((resolve) => (release = resolve));
  await page.route("**/api/v1/portfolios/me", (route) =>
    route.fulfill(
      ok({
        user_id: E2E_USER.id,
        email: E2E_USER.email,
        portfolios: (["pf1", "pf2"] as const).map((id) => ({
          id, user_id: E2E_USER.id, name: names[id], holdings: { AAA: { shares: 100 } },
          is_default: id === active, margin_loan: 0, contributed_capital: 0, cash_balance: 0,
          created_at: null, updated_at: null,
        })),
      }),
    ),
  );
  await page.route("**/api/v1/portfolios/pf2/activate", (route) => {
    active = "pf2";
    return route.fulfill(
      ok({
        id: "pf2", user_id: E2E_USER.id, name: names.pf2, holdings: { AAA: { shares: 100 } },
        is_default: true, margin_loan: 0, contributed_capital: 0, cash_balance: 0,
        created_at: null, updated_at: null,
      }),
    );
  });
  await page.route("**/api/v1/account/overview?**", async (route) => {
    const asked = new URL(route.request().url()).searchParams.get("expected_portfolio_id") as "pf1" | "pf2";
    if (asked === "pf2") await held;
    const cash = worth[asked] - 20_000;
    await route.fulfill(
      ok(overviewOf(asked, -0.1, { values: { AAA: 10_000, BBB: 6_000, CCC: 4_000 }, cash, loan: 0 })),
    );
  });
  // Only Everyday has a history here, so any $25,000 under Second is a leak.
  await page.route("**/api/v1/account/value_history?expected_portfolio_id=pf2", (route) =>
    route.fulfill(ok({ portfolio_id: "pf2", points: [], omitted_incomplete: 0 })),
  );
  await page.goto("/");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  await page.getByRole("button", { name: "Everyday", exact: true }).click();
  await page.getByRole("option", { name: /Second/ }).click();
  await expect(page.getByRole("button", { name: "Second", exact: true })).toBeVisible();
  // Second's answer is still on its way: no figure at all, not Everyday's.
  await expect(page.getByTestId("today-net-equity")).toHaveCount(0);
  await expect(page.locator("main")).not.toContainText("$25,000");
  release();
  await expect(page.getByTestId("today-net-equity")).toHaveText("$91,000");
});

test("a holding opens to its price source, date, part in the move and a test", async ({ page }) => {
  await page.goto("/portfolios");
  const row = page.getByRole("button", { name: /^AAA/ });
  await expect(row).toContainText("40.0% of assets");
  await expect(row).toContainText("+$120 (+1.21%)");
  await page.getByRole("button", { name: "If stocks fell 10%" }).click();
  await expect(row).toContainText("−$1,000");
  await row.click();
  const details = page.getByRole("listitem").filter({ has: row });
  await expect(details).toContainText("Massive");
  await expect(details).toContainText("Dec 17");
  await expect(details).toContainText("−$1,000, 50% of the total");
  await details.getByRole("link", { name: "Test a change" }).click();
  await expect(page).toHaveURL(/view=stress#test-a-change$/);
});

test.describe("bars never cover content", () => {
  const LONG = "Retirement and long-term savings account opened with my sister in 2009";

  for (const [width, height] of [[320, 640], [390, 844], [768, 1024]]) {
    test(`${width}px: the last row and the delete confirmation stay reachable`, async ({ page }) => {
      await page.setViewportSize({ width, height });
      await page.route("**/api/v1/portfolios/me", (route) =>
        route.fulfill(
          ok({
            user_id: E2E_USER.id,
            email: E2E_USER.email,
            portfolios: [{
              id: "pf1", user_id: E2E_USER.id, name: LONG, holdings: { AAA: { shares: 100 } },
              is_default: true, margin_loan: 1_234_567.89, contributed_capital: 98_765_432.1,
              cash_balance: 12_345_678.9, created_at: null, updated_at: null,
            }],
          }),
        ),
      );
      await page.goto("/portfolios");
      await expect(page.getByTestId("today-net-equity")).toBeVisible();
      await expectNoSidewaysScroll(page);
      // The header may shorten the name; the full one is on the page and in the list.
      await expect(page.getByRole("heading", { name: LONG })).toBeVisible();
      await page.getByRole("button", { name: LONG, exact: true }).click();
      await expect(page.getByRole("option", { name: new RegExp(LONG) })).toBeVisible();
      await expectNoSidewaysScroll(page);
      await page.keyboard.press("Escape");

      await page.locator("summary", { hasText: "More actions" }).click();
      await page.getByRole("button", { name: `Delete ${LONG}` }).click();
      const bar = (await page
        .getByRole("navigation", { name: "Mobile primary navigation" })
        .boundingBox())!;
      const confirm = page.getByRole("button", { name: "Delete forever" });
      await confirm.focus();
      const box = (await confirm.boundingBox())!;
      expect(box.y + box.height).toBeLessThanOrEqual(bar.y);
      expect(box.height).toBeGreaterThanOrEqual(40);
      await confirm.click({ trial: true });

      for (const path of ["/", "/portfolios"]) {
        await page.goto(path);
        await expect(page.getByTestId("today-net-equity")).toBeVisible();
        await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
        const last = page.locator("main :is(a, button, summary)").last();
        const lastBox = (await last.boundingBox())!;
        expect(lastBox.y + lastBox.height).toBeLessThanOrEqual(bar.y);
        await expectNoSidewaysScroll(page);
      }
    });
  }

  test("a field reached with Tab is never left under the bottom bar", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 640 });
    await page.goto("/");
    const limit = page.getByLabel("The most you could accept losing in this move");
    await expect(limit).toBeVisible();
    await page.getByLabel("Size of the move").focus();
    await page.keyboard.press("Tab");
    await expect(limit).toBeFocused();
    const box = (await limit.boundingBox())!;
    const bar = (await page.getByRole("navigation", { name: "Mobile primary navigation" }).boundingBox())!;
    expect(box.y + box.height).toBeLessThanOrEqual(bar.y);
  });

  test("touch targets on Today and Holdings are at least 44px", async ({ page, isMobile }) => {
    test.skip(!isMobile, "finger-sized targets apply to touch screens");
    await page.route("**/api/v1/account/overview?**", (route) =>
      route.fulfill(ok(mixedOverview("pf1", -0.1, "latest"))),
    );
    for (const path of ["/", "/portfolios"]) {
      await page.goto(path);
      await expect(page.getByTestId("today-net-equity")).toBeVisible();
      await page.locator("main summary").first().click();
      const small = await page
        .locator("header :is(a, button), main :is(a, button, summary, select, input), nav a")
        .evaluateAll((all) =>
          all
            .filter((el) => (el as HTMLElement).offsetParent !== null)
            .map((el) => ({ name: el.textContent?.trim(), height: el.getBoundingClientRect().height }))
            .filter((t) => t.height < 44),
        );
      expect(small).toEqual([]);
    }
  });
});
