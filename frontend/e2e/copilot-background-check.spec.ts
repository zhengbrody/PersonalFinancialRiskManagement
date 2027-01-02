import { mockBackend } from "./support/mock-api";
import { seedSession } from "./support/auth";
import { serveChecks } from "./support/check-server";
import { expect, test as base } from "./support/fixtures";

const test = base.extend<{ checks: Awaited<ReturnType<typeof serveChecks>> }>({
  checks: async ({ page }, use) => {
    const checks = await serveChecks();
    await seedSession(page);
    await checks.mock(page);
    await page.goto("/copilot");
    await page.getByRole("button", { name: "Check my portfolio", exact: true }).click();
    await expect(page.getByText("Waiting for its turn")).toBeVisible();
    await expect.poll(() => checks.watching).toBe(1);
    await use(checks);
    await checks.close();
  },
});

test("shows each step while it happens and then the result", async ({ page, checks }, info) => {
  checks.step("running", "capturing");
  await expect(page.getByText("Reading prices")).toBeVisible();
  await expect(page.getByTestId("copilot-input")).toBeEnabled();
  await page.screenshot({ path: info.outputPath("background-check.png") });
  expect(await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth)).toBeLessThanOrEqual(1);
  checks.step("running", "evaluating");
  await expect(page.getByText("Calculating")).toBeVisible();
  await expect(page.getByText("The finished check.")).toHaveCount(0);
  checks.step("completed", "done");
  await expect(page.getByText("The finished check.")).toBeVisible();
  expect(checks.seen).toMatchObject({ starts: 1, cancels: 0, streams: ["0"] });
});

test("a closed tab leaves the check running, and a new one finds its result", async ({ page, context, checks }) => {
  checks.step("running", "capturing");
  await expect(page.getByText("Reading prices")).toBeVisible();
  await page.close();
  await expect.poll(() => checks.watching).toBe(0);
  checks.step("completed", "done");

  const later = await context.newPage();
  await mockBackend(later);
  await seedSession(later);
  await checks.mock(later);
  await later.goto("/copilot");
  await expect(later.getByText("The finished check.")).toBeVisible();
  expect(checks.seen).toMatchObject({ starts: 1, resumes: 0 });
});

test("a lost connection comes back where it was", async ({ page, checks }) => {
  checks.step("running", "capturing");
  await expect(page.getByText("Reading prices")).toBeVisible();
  checks.drop();
  // The revision each connection said it had already seen.
  await expect.poll(() => checks.seen.streams).toEqual(["0", "1"]);
  await expect(page.getByText("Reading prices")).toBeVisible();
  checks.step("completed", "done");
  await expect(page.getByText("The finished check.")).toBeVisible();
  expect(checks.seen.starts).toBe(1);
});

test("stop watching closes the page's connection, cancel stops the check", async ({ page, checks }) => {
  await page.getByRole("button", { name: "Stop watching" }).click();
  await expect(page.getByText("Not watching")).toBeVisible();
  await expect.poll(() => checks.watching).toBe(0);
  expect(checks.seen.cancels).toBe(0);
  await page.getByRole("button", { name: "Watch again" }).click();
  await expect.poll(() => checks.watching).toBe(1);
  await page.getByRole("button", { name: "Cancel check" }).click();
  await expect(page.getByText(/^Check cancelled\./)).toBeVisible();
  expect(checks.seen).toMatchObject({ starts: 1, cancels: 1 });
});

test("an interrupted check says so and runs again only when asked", async ({ page, checks }) => {
  checks.step("interrupted", "capturing", "execution_expired");
  await expect(page.getByText(/was interrupted on the server/)).toBeVisible();
  expect(checks.seen.resumes).toBe(0);
  await page.getByRole("button", { name: "Resume" }).click();
  await expect.poll(() => checks.watching).toBe(1);
  checks.step("completed", "done");
  await expect(page.getByText("The finished check.")).toBeVisible();
  expect(checks.seen).toMatchObject({ starts: 1, resumes: 1 });
});
