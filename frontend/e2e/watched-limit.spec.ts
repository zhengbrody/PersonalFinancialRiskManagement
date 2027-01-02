/**
 * A limit the user has checked after each close. Book 1 has $20,000 in stocks, so
 * a fall of 10% costs $2,000, which is $200 over a limit of $1,800.
 */

import { seedSession } from "./support/auth";
import { expect, test } from "./support/fixtures";
import { limitServer } from "./support/limit-server";

test.beforeEach(async ({ page }) => {
  await seedSession(page);
  await page.clock.setFixedTime(new Date("2026-12-18T17:00:00Z"));
});

test("from a limit for this visit to a result found on a later one", async ({ page }) => {
  const server = await limitServer(page);
  await page.goto("/");
  await page.getByLabel("The most you could accept losing in this move").fill("1800");
  await page.getByRole("button", { name: "Set limit" }).click();
  await expect(page.getByTestId("limit-status")).toHaveText("$200 over your limit of $1,800");
  expect(server.calls).toEqual([]); // typing a limit starts nothing

  await page.getByRole("link", { name: "Have it checked after each close" }).click();
  const card = page.getByRole("region", { name: "Monitor this limit" });
  await expect(card).toBeInViewport();
  await card.getByRole("button", { name: "Set it up" }).click();
  await expect(page.getByLabel("The most you could accept losing, in US dollars")).toHaveValue("1800");
  expect(server.calls).toEqual([]);
  await page.getByRole("button", { name: "Confirm and start checking" }).click();

  const watched = page.getByRole("region", { name: "Your watched limit" });
  await expect(watched.getByText("Watching", { exact: true })).toBeVisible();
  await expect(watched).toContainText("Not checked yet. The first check is after the next market close.");
  expect(server.calls).toHaveLength(1);
  expect(server.calls[0]).toMatchObject({
    method: "PUT", path: "pf1", body: { confirmed: true, version: 0, shock_pct: -0.1, max_loss_usd: 1800 },
  }); // prettier-ignore

  // The page is closed. The job runs, and the visit's own limit is gone.
  await page.goto("about:blank");
  server.checked({ state: "over", change: "first_check", session: "2026-12-17", loss_usd: 2000, is_notice: true });
  await page.goto("/");
  await page.evaluate(() => sessionStorage.clear());
  await page.reload();
  const next = page.getByRole("region", { name: "What to look at next" });
  await expect(next).toContainText("Needs attention: Over your watched limit");
  await expect(page.getByTestId("limit-status")).toHaveText("$200 over your limit of $1,800");
  const link = (await page.getByRole("link", { name: "This is the limit you have watched" }).boundingBox())!;
  const button = (await page.getByRole("link", { name: "Test a change" }).boundingBox())!;
  expect(button.y).toBeGreaterThanOrEqual(link.y + link.height); // two targets, never side by side
  await next.getByRole("link").click();
  await expect(watched).toBeInViewport();
  await expect(watched).toContainText("First check: over your limit at the Dec 17 close");
  await expect(watched).toContainText(
    "Last check, Dec 17 close: $200 over your limit. The loss would be $2,000, your limit was $1,800.",
  );
  await watched.getByRole("button", { name: /^Mark as read/ }).click();
  await expect(next).not.toContainText("Over your watched limit");
});

test("a check without a price is not a recovery", async ({ page }) => {
  const server = await limitServer(page);
  await page.goto("/");
  await page.getByRole("button", { name: "Set it up" }).click();
  await page.getByLabel("The most you could accept losing, in US dollars").fill("1800");
  await page.getByRole("button", { name: "Confirm and start checking" }).click();
  const watched = page.getByRole("region", { name: "Your watched limit" });
  await expect(watched).toBeVisible();
  server.checked({ state: "over", change: "first_check", session: "2026-12-16", loss_usd: 2000, is_notice: true });
  server.checked({
    state: "unknown", change: "not_enough_data", session: "2026-12-17", loss_usd: null, is_notice: true,
    message: "No price was found for BBB.",
  }); // prettier-ignore
  await page.reload();
  await expect(page.getByRole("region", { name: "What to look at next" })).toContainText(
    "Your watched limit could not be checked",
  );
  await expect(watched).toContainText("Dec 17 close: Could not be checked. No price was found for BBB.");
  await expect(watched).not.toContainText(/back under/i);

  await watched.getByRole("button", { name: "Delete" }).click();
  await watched.getByRole("button", { name: "Delete this limit" }).click();
  await expect(page.getByRole("region", { name: "Monitor this limit" })).toBeVisible();
  server.checked({ state: "over", change: "over_again", session: "2026-12-18", loss_usd: 2000, is_notice: true });
  await page.reload();
  await expect(page.getByRole("region", { name: "Monitor this limit" })).toBeVisible();
  await expect(page.getByText(/watched limit/i)).toHaveCount(0);
});
