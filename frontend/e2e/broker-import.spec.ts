/**
 * Broker import → review → form, end to end against the REAL parsing engine.
 *
 * A signed-in user opens /portfolios/new, picks a SYNTHETIC Robinhood-style
 * activity export (invented tickers and amounts — this is a public repo),
 * reviews what was found, confirms, and sees the rows in the form. Nothing is
 * uploaded (the test asserts no request carries the file) and nothing is saved
 * (no POST /portfolios) until the form's own Create button is pressed.
 */

import path from "node:path";
import { mkdirSync } from "node:fs";
import { test, expect } from "./support/fixtures";
import { seedSession } from "./support/auth";

const FIXTURE = path.join(__dirname, "fixtures", "broker-activity-synthetic.csv");
const SHOTS = path.join(__dirname, "..", "test-results", "broker-import");

test.describe("broker import", () => {
  test.beforeEach(async ({ page }) => {
    mkdirSync(SHOTS, { recursive: true });
    await seedSession(page);
    // The made-up option runs to January 2028; after that the import leaves it out.
    await page.clock.setFixedTime(new Date("2026-12-18T17:00:00Z"));
  });

  test("upload → review → confirm → rows in the form", async ({ page }, testInfo) => {
    const mobile = testInfo.project.name === "mobile-chrome";
    const writes: string[] = [];
    page.on("request", (req) => {
      if (req.method() !== "GET") writes.push(`${req.method()} ${new URL(req.url()).pathname}`);
    });

    await page.goto("/portfolios/new");
    await expect(page.getByText("Import from your broker")).toBeVisible();
    await expect(
      page.getByText("The file is read on this device, in your browser. It is not uploaded."),
    ).toBeVisible();

    await page.getByLabel("Broker export file").setInputFiles(FIXTURE);

    const review = page.getByTestId("broker-import-review");
    await expect(review).toBeVisible();
    await expect(review.getByTestId("broker-import-detected")).toHaveText(
      "Robinhood account activity · 2025-03-03 → 2025-07-15 · 25 of 25 rows used",
    );

    // positions: diluted cost (ZZTA: 400 + 230 − 150 = 480 over 12 shares = 40)
    const zzta = review.getByTestId("import-row-ZZTA");
    await expect(zzta).toContainText("12");
    await expect(zzta).toContainText("$40.00");
    await expect(zzta).toContainText("diluted cost");
    await expect(review.getByTestId("import-row-QQXB")).toContainText("$80.00");
    // option legs with their side
    const legs = review.getByTestId("import-option-row");
    await expect(legs).toHaveCount(2);
    await expect(legs.filter({ hasText: "ZZTA" })).toContainText("Sell");
    await expect(legs.filter({ hasText: "QQXB" })).toContainText("Buy");
    // context only
    await expect(review).toContainText("MMVX");
    await expect(review).toContainText("$3.50"); // bonuses
    await expect(review.getByTestId("broker-import-cash-note")).toContainText(
      "An activity file can't tell us your current cash or margin loan",
    );
    await expect(review.getByTestId("broker-import-borrowed")).toBeVisible();
    await expect(review.getByTestId("broker-import-stale")).toContainText("was on 2025-07-15");
    // Every row of the fixture is of a type we read.
    await expect(review.getByRole("list", { name: "Import warnings" })).toHaveCount(0);

    // review step has not touched the form
    await expect(page.getByLabel("Ticker 1")).toHaveValue("");

    // no page-level horizontal overflow (tables scroll inside their own box)
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    ).toBeLessThanOrEqual(1);

    // Grow the viewport so the whole page fits in one frame: a stitched
    // full-page shot repeats the sticky header mid-image. Restored right after.
    const viewport = page.viewportSize()!;
    await page.setViewportSize({ width: viewport.width, height: 3400 });
    await page.screenshot({
      path: path.join(SHOTS, mobile ? "review-mobile.png" : "review-desktop.png"),
    });
    await page.setViewportSize(viewport);

    await review.getByRole("button", { name: "Add 4 positions to this portfolio" }).click();
    await expect(review).toBeHidden();
    await expect(page.getByRole("status")).toContainText("Nothing is saved yet");

    await expect(page.getByLabel("Ticker 1")).toHaveValue("QQXB");
    await expect(page.getByLabel("Shares 1")).toHaveValue("2.5");
    await expect(page.getByLabel("Avg cost 1")).toHaveValue("80");
    await expect(page.getByLabel("Ticker 2")).toHaveValue("ZZTA");
    await expect(page.getByLabel("Shares 2")).toHaveValue("12");
    await expect(page.getByLabel("Avg cost 2")).toHaveValue("40");
    await expect(page.getByLabel("Underlying 3")).toHaveValue("QQXB");
    await expect(page.getByLabel("Side 3")).toHaveValue("long");
    await expect(page.getByLabel("Option type 3")).toHaveValue("call");
    await expect(page.getByLabel("Underlying 4")).toHaveValue("ZZTA");
    await expect(page.getByLabel("Contracts 4")).toHaveValue("1");
    await expect(page.getByLabel("Premium 4")).toHaveValue("2.1");
    await expect(page.getByLabel("Side 4")).toHaveValue("short");
    await expect(page.getByLabel("Option type 4")).toHaveValue("put");
    await expect(page.getByLabel("Strike 4")).toHaveValue("35");
    await expect(page.getByLabel("Expiry 4")).toHaveValue("2028-01-21");

    // cash + margin stay exactly as the page initialised them; deposits were not opted in
    await expect(page.getByLabel("Margin loan")).toHaveValue("0");
    await expect(page.getByLabel("Settled cash (not buying power)")).toHaveValue("0");
    await expect(page.getByLabel("Net contributed capital")).toHaveValue("0");

    if (!mobile) {
      await page.setViewportSize({ width: viewport.width, height: 1700 });
      await page.screenshot({ path: path.join(SHOTS, "form-after-import.png") });
      await page.setViewportSize(viewport);
    }

    // nothing was uploaded and nothing was saved
    expect(writes.filter((w) => w.includes("/api/v1/"))).toEqual([]);
  });

  test("review fits a 390px phone without page-level horizontal scroll", async ({ page }) => {
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/portfolios/new");
    await page.getByLabel("Broker export file").setInputFiles(FIXTURE);
    const review = page.getByTestId("broker-import-review");
    await expect(review).toBeVisible();
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
      ),
    ).toBeLessThanOrEqual(1);
    // the wide table scrolls inside its own container instead
    const region = review.getByRole("region", { name: "Imported positions" });
    expect(await region.evaluate((el) => el.scrollWidth > el.clientWidth)).toBe(true);
    // the confirm button is reachable by tap at this width
    await review.getByRole("button", { name: /Add 4 positions/ }).click();
    await expect(page.getByLabel("Ticker 2")).toHaveValue("ZZTA");
  });

  test("opting in fills net contributed capital from the file's deposits only", async ({ page }) => {
    await page.goto("/portfolios/new");
    await page.getByLabel("Broker export file").setInputFiles(FIXTURE);
    const review = page.getByTestId("broker-import-review");
    await review.getByRole("checkbox", { name: /Net contributed capital/ }).check();
    await review.getByRole("button", { name: /Add 4 positions/ }).click();
    await expect(page.getByLabel("Net contributed capital")).toHaveValue("4910");
    await expect(page.getByLabel("Margin loan")).toHaveValue("0");
    await expect(page.getByLabel("Settled cash (not buying power)")).toHaveValue("0");
  });

  // ── saving the file's transactions (opt-in) ───────────────────────────
  const NEW_ID = "99999999-9999-4999-8999-999999999999";
  const envelope = (data: unknown) =>
    JSON.stringify({ data, error: null, meta: { request_id: "e2e" } });

  async function createWithImport(
    page: import("@playwright/test").Page,
    opts: { tick: boolean; importStatus?: number },
  ) {
    const imports: { url: string; body: { source: string; events: Record<string, unknown>[] } }[] = [];
    await page.route("**/api/v1/portfolios", (route) =>
      route.request().method() === "POST"
        ? route.fulfill({
            status: 200,
            contentType: "application/json",
            body: envelope({
              id: NEW_ID, user_id: "u", name: "Imported", holdings: {}, is_default: false,
              margin_loan: 0, contributed_capital: 0, cash_balance: 0, created_at: null, updated_at: null,
            }),
          })
        : route.fallback(),
    );
    await page.route("**/api/v1/portfolios/*/transactions/import", (route) => {
      imports.push({ url: route.request().url(), body: route.request().postDataJSON() });
      const status = opts.importStatus ?? 200;
      return route.fulfill({
        status,
        contentType: "application/json",
        body:
          status === 200
            ? envelope({ batch_id: "b1", rows_received: 12, rows_stored: 12, rows_duplicate: 0 })
            : JSON.stringify({ data: null, error: { code: "server_error", message: "x" }, meta: { request_id: "e2e" } }),
      });
    });
    await page.goto("/portfolios/new");
    await page.getByLabel("Portfolio name").fill("Imported");
    await page.getByLabel("Broker export file").setInputFiles(FIXTURE);
    const review = page.getByTestId("broker-import-review");
    const optIn = review.getByRole("checkbox", { name: /Also save this file's 23 transactions/ });
    await expect(optIn).not.toBeChecked();
    if (opts.tick) await optIn.check();
    await review.getByRole("button", { name: /Add 4 positions/ }).click();
    await page.getByRole("button", { name: "Create portfolio" }).click();
    return imports;
  }

  test("unticked: the portfolio is created and no transaction is sent", async ({ page }) => {
    const imports = await createWithImport(page, { tick: false });
    await expect(page).toHaveURL(/\/portfolios$/);
    expect(imports).toEqual([]);
  });

  test("ticked: the file's events are saved to the NEW portfolio, then the page moves on", async ({ page }) => {
    const imports = await createWithImport(page, { tick: true });
    await expect(page).toHaveURL(/\/portfolios$/);
    expect(imports).toHaveLength(1);
    expect(imports[0].url).toContain(`/api/v1/portfolios/${NEW_ID}/transactions/import`);
    expect(imports[0].body.source).toBe("robinhood_activity");
    expect(imports[0].body.events).toHaveLength(23);
    // Oldest first, and only stated fields are sent.
    const first = imports[0].body.events[0];
    expect(first.occurred_on).toBe("2025-03-03");
    expect(Object.values(first)).not.toContain(null);
    // No free text from the file (descriptions, CUSIPs) is ever sent.
    expect(JSON.stringify(imports[0].body)).not.toMatch(/CUSIP|Synthetic|description/i);
  });

  test("history save fails: stays on the page and says holdings saved, history not", async ({ page }) => {
    const imports = await createWithImport(page, { tick: true, importStatus: 500 });
    const notice = page.getByTestId("history-not-saved");
    await expect(notice).toContainText("Your holdings were saved. The transaction history was not saved.");
    await expect(page).toHaveURL(/\/portfolios\/new$/);
    // The form cannot create a second portfolio while this is unresolved.
    await expect(page.getByRole("button", { name: "Saving…" })).toBeDisabled();
    expect(imports).toHaveLength(1);

    await notice.getByRole("button", { name: "Continue without it" }).click();
    await expect(page).toHaveURL(/\/portfolios$/);
    expect(imports).toHaveLength(1);
  });
});
