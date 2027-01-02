/**
 * Prices that are not all from one day, and figures that come from one answer.
 * Figures are Book 1 worked out by hand (see account-book): AAA $10,000 and CCC
 * $4,000 are from Dec 17, BBB $6,000 is from Dec 16. The two newer ones are
 * 14,000 of 20,000, which is 70%.
 */

import type { Page } from "@playwright/test";
import { fromOlderServer, mixedOverview, overviewOf, staleOverview } from "./support/account-book";
import { seedSession } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { envelope } from "./support/mock-api";

const NOW = new Date("2026-12-18T17:00:00Z");

/** Answers every overview request with `answer`, and lists what was asked. */
async function serveOverview(
  page: Page,
  answer: (shockPct: number, prices: "latest" | "close") => object,
): Promise<string[]> {
  const asked: string[] = [];
  await page.route("**/api/v1/account/overview?**", (route) => {
    const query = new URL(route.request().url()).searchParams;
    const [shock, prices] = [query.get("shock_pct")!, query.get("prices") as "latest" | "close"];
    asked.push(`${prices} ${shock}`);
    return route.fulfill({
      status: 200,
      contentType: "application/json",
      body: envelope(answer(Number(shock), prices)),
    });
  });
  return asked;
}

const setVisible = (page: Page, visible: boolean) =>
  page.evaluate((state) => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => state });
    // It bubbles to the window, as the browser's own does.
    document.dispatchEvent(new Event("visibilitychange", { bubbles: true }));
  }, visible ? "visible" : "hidden");

test.beforeEach(async ({ page }) => {
  await seedSession(page);
  await page.clock.setFixedTime(NOW);
});

test("another size of the move is read from the same answer", async ({ page }) => {
  const asked = await serveOverview(page, (shock) => overviewOf("pf1", shock));
  await page.goto("/");
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  for (const [label, loss] of [["fell 20%", "−$4,000"], ["fell 30%", "−$6,000"], ["fell 5%", "−$1,000"], ["fell 50%", "−$10,000"]]) {
    await page.getByLabel("Size of the move").selectOption({ label });
    await expect(page.getByTestId("scenario-pnl")).toHaveText(loss);
  }
  await page.waitForLoadState("networkidle");
  expect(asked).toEqual(["latest -0.1"]);
});

test("a server that sends one size at a time is asked for the others", async ({ page }) => {
  const asked = await serveOverview(page, (shock) => fromOlderServer(overviewOf("pf1", shock)));
  await page.goto("/");
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
  await page.getByLabel("Size of the move").selectOption({ label: "fell 20%" });
  await expect(page.getByTestId("scenario-pnl")).toHaveText("−$4,000");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  expect(asked).toEqual(["latest -0.1", "latest -0.2"]);
});

for (const width of [320, 390, 1440]) {
  test(`${width}px: prices from different days are an estimate that says so, with no limit verdict`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await page.addInitScript(() =>
      sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd: 1500 })),
    );
    await serveOverview(page, (shock, prices) => mixedOverview("pf1", shock, prices));
    await page.goto("/");
    const value = page.getByRole("region", { name: "Account value" });
    await expect(value.getByRole("heading")).toHaveText("Estimated net equity");
    await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
    await expect(value).toContainText("Prices are from different days, Dec 16 to Dec 17.");
    await expect(value).toContainText("2 of 3 stocks and funds (70% of their value) are from Dec 17.");
    await expect(value).toContainText("From another day: BBB (Dec 16).");
    await expect(value).not.toContainText("Closing prices from");

    const move = page.getByRole("region", { name: /If all your stocks/ });
    await expect(page.getByTestId("scenario-pnl")).toHaveText("−$2,000");
    await expect(move).toContainText("An estimate, because prices are from different days.");
    await expect(move).toContainText("Not checked against your limit of $1,500.");
    await expect(move).not.toContainText("whole account");
    await expect(page.getByTestId("limit-status")).toHaveCount(0);

    // One day for everything: 9,880 + 6,000 + 3,990 + 5,000 cash; 10% of 19,870.
    const close = value.getByRole("button", { name: "Common close (Dec 16)" });
    await close.focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("today-net-equity")).toHaveText("$24,870");
    await expect(close).toBeFocused();
    await expect(close).toHaveAttribute("aria-pressed", "true");
    await expect(value.getByRole("heading")).toHaveText("Net equity at the Dec 16 close");
    await expect(value).not.toContainText("different days");
    await expect(page.getByTestId("scenario-pnl")).toHaveText("−$1,987");
    await expect(page.getByTestId("limit-status")).toHaveText("$487 over your limit of $1,500");
    await expect(move).toContainText("Covers your whole account.");
    await value.getByRole("button", { name: "Latest estimate" }).click();
    await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
    await expect(page.getByTestId("limit-status")).toHaveCount(0);
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth),
    ).toBeLessThanOrEqual(1);
  });
}

test("old prices are called old and are not checked against the limit", async ({ page }) => {
  await page.addInitScript(() =>
    sessionStorage.setItem("mm:account:scenario:pf1", JSON.stringify({ shockPct: -0.1, limitUsd: 2500 })),
  );
  await serveOverview(page, (shock) => staleOverview("pf1", shock));
  await page.goto("/");
  const value = page.getByRole("region", { name: "Account value" });
  await expect(value.getByRole("heading")).toHaveText("Estimated net equity");
  await expect(value).toContainText("The newest prices are from Dec 15, 2 market days ago.");
  const move = page.getByRole("region", { name: /If all your stocks/ });
  await expect(move).toContainText("An estimate, because the prices are old.");
  await expect(move).toContainText("Not checked against your limit of $2,500.");
  await expect(page.getByTestId("limit-status")).toHaveCount(0);
});

test("without a common close, it says who stands in the way", async ({ page }) => {
  await serveOverview(page, (shock, prices) => {
    const o = mixedOverview("pf1", shock, prices);
    return { ...o, valuation: { ...o.valuation, common_close: { session: null, missing: ["BBB"] } } };
  });
  await page.goto("/");
  const value = page.getByRole("region", { name: "Account value" });
  await expect(value).toContainText("No closing day in the past week covers all of them. Missing: BBB.");
  await expect(value.getByRole("button", { name: /Common close/ })).toHaveCount(0);
  // A change is tested on one shared close, so there is nothing to test it on.
  await expect(page.getByRole("link", { name: "Test a change" })).toHaveCount(0);
});

test("a hidden tab asks for nothing; coming back refreshes only an old valuation", async ({ page }) => {
  const requests: string[] = [];
  page.on("request", (r) => {
    const { pathname } = new URL(r.url());
    if (pathname.startsWith("/api/v1/")) requests.push(pathname);
  });
  await serveOverview(page, (shock) => overviewOf("pf1", shock));
  await page.goto("/");
  await expect(page.getByTestId("today-net-equity")).toHaveText("$25,000");
  await page.waitForLoadState("networkidle");

  requests.length = 0;
  await setVisible(page, false);
  await page.clock.setFixedTime(new Date(NOW.getTime() + 60_000));
  await setVisible(page, true);
  await page.waitForLoadState("networkidle");
  expect(requests).toEqual([]);

  await setVisible(page, false);
  await page.clock.setFixedTime(new Date(NOW.getTime() + 20 * 60_000));
  // Long enough for a timer to have asked, had there been one.
  await page.waitForTimeout(500);
  expect(requests).toEqual([]);
  const refreshed = page.waitForRequest("**/api/v1/account/overview?**");
  await setVisible(page, true);
  await refreshed;
  await page.waitForLoadState("networkidle");
  expect(requests).toEqual(["/api/v1/account/overview"]);
});
