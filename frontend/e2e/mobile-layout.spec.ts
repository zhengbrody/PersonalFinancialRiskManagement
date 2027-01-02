/**
 * Small-screen layout guard: from a 320px phone to a 768px tablet, no consumer
 * surface may scroll the PAGE horizontally. Inner `overflow-x:auto` containers (wide
 * tables) are allowed — those don't widen the document, so this catches only
 * true page-level overflow. Covers the marketing pages, the auth forms, and the
 * signed-in PortfolioForm (the mobile-responsive fix).
 */

import { mixedOverview } from "./support/account-book";
import { test, expect } from "./support/fixtures";
import { envelope } from "./support/mock-api";
import { seedSession } from "./support/auth";
import report from "./fixtures/risk-report.json";

test.use({ viewport: { width: 390, height: 844 } });

async function pageOverflowPx(page: import("@playwright/test").Page): Promise<number> {
  return page.evaluate(
    () =>
      document.documentElement.scrollWidth - document.documentElement.clientWidth,
  );
}

test.describe("no horizontal scroll at 390px", () => {
  for (const path of ["/", "/demo-risk-check", "/login", "/signup"]) {
    test(`public ${path}`, async ({ page }) => {
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      expect(await pageOverflowPx(page)).toBeLessThanOrEqual(1);
    });
  }

});

// Text at twice its size, as a phone or browser setting makes it.
test.describe("large text", () => {
  for (const path of ["/", "/portfolios", "/analyze?view=overview", "/analyze?view=drivers", "/analyze?view=stress", "/copilot"]) {
    test(`${path} keeps every control on the screen`, async ({ page }) => {
      await seedSession(page);
      await page.route("**/api/v1/risk/report_from_active", (route) =>
        route.fulfill({ json: { data: report, error: null, meta: { request_id: "e2e" } } }),
      );
      await page.goto(path);
      await page.waitForLoadState("networkidle");
      if (path.endsWith("drivers")) {
        for (const part of await page.locator("details > summary:visible").all()) await part.click();
      }
      await page.addStyleTag({ content: "html { font-size: 200% !important }" });
      expect(await pageOverflowPx(page)).toBeLessThanOrEqual(1);
      const [labels, value] = await page.evaluate(() => {
        const nav = [...document.querySelectorAll('nav[aria-label="Mobile primary navigation"] a')];
        const amount = document.querySelector('[data-testid="today-net-equity"]');
        const lines = document.createRange();
        if (amount) lines.selectNodeContents(amount);
        return [nav.filter((a) => a.scrollWidth > a.clientWidth).length, amount ? lines.getClientRects().length : 1];
      });
      expect(labels, "labels wider than their place").toBe(0);
      expect(value, "the account value is on one line").toBe(1);
    });
  }
});

// The report is the longest page and the only one with wide tables next to charts.
for (const width of [320, 390]) {
  test(`the full risk report fits ${width}px and no chart label is cut off`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await seedSession(page);
    await page.route("**/api/v1/risk/report_from_active", (route) =>
      route.fulfill({ json: { data: report, error: null, meta: { request_id: "e2e" } } }),
    );
    await page.goto("/analyze?view=drivers");
    const sections = page.getByRole("tabpanel", { name: "Drivers" }).locator("details > summary");
    await expect(sections.filter({ hasText: "What your holdings follow" })).toBeVisible();
    for (const summary of await sections.all()) await summary.click();
    await expect(page.getByText("Factor betas").first()).toBeVisible();
    const charts = page.getByTestId("bar-chart");
    await expect(charts.first().locator("svg text").first()).toBeVisible();
    expect(await pageOverflowPx(page)).toBeLessThanOrEqual(1);
    const cut = await charts.evaluateAll((all) =>
      all.flatMap((chart) => {
        const left = chart.getBoundingClientRect().left;
        return [...chart.querySelectorAll("svg text")]
          .filter((text) => text.getBoundingClientRect().left < left - 1)
          .map((text) => text.textContent);
      }),
    );
    expect(cut).toEqual([]);
  });
}

// Every warning there is at once, for the longest list of names it has to carry.
for (const [width, textSize] of [[320, "100%"], [390, "200%"]] as const) {
  test(`prices from many days fit ${width}px with text at ${textSize}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await seedSession(page);
    await page.route("**/api/v1/account/overview?**", (route) => {
      const o = mixedOverview("pf1", -0.1, "latest");
      const off_session = ["AAAAA", "BBBBB", "CCCCC", "DDDDD", "EEEEE", "FFFFF"].map((ticker, i) => ({
        ticker, session: "2026-12-16", market_value: 6000 - i,
      }));
      const valuation = { ...o.valuation, timing: { ...o.valuation.timing, off_session } };
      return route.fulfill({
        status: 200, contentType: "application/json", body: envelope({ ...o, valuation }),
      });
    });
    for (const path of ["/", "/portfolios", "/analyze"]) {
      await page.goto(path);
      await expect(page.getByText(/From another day: AAAAA/)).toContainText("and 3 more.");
      await page.evaluate((size) => (document.documentElement.style.fontSize = size), textSize);
      for (const summary of await page.locator("main summary:visible").all()) await summary.click();
      expect(await pageOverflowPx(page), path).toBeLessThanOrEqual(1);
    }
  });
}

// The last width is a phone whose text is set to twice the size.
for (const [width, textSize] of [[320, "100%"], [390, "100%"], [768, "100%"], [390, "200%"]] as const) {
  test(`signed-in pages fit ${width}px with text at ${textSize}`, async ({ page }) => {
    await page.setViewportSize({ width, height: 844 });
    await seedSession(page);
    for (const path of ["/", "/portfolios", "/portfolios/new"]) {
      await page.goto(path);
      await expect(
        path === "/portfolios/new"
          ? page.getByRole("heading", { name: "New portfolio" })
          : page.getByTestId("today-net-equity"),
      ).toBeVisible();
      await page.evaluate((size) => (document.documentElement.style.fontSize = size), textSize);
      expect(await pageOverflowPx(page), path).toBeLessThanOrEqual(1);
    }
    // The form's last field and its button stay above the bottom bar.
    const bar = (await page
      .getByRole("navigation", { name: "Mobile primary navigation" })
      .boundingBox())!;
    for (const control of [
      page.locator("main :is(input, textarea, select):visible").last(),
      page.getByRole("button", { name: "Create portfolio" }),
    ]) {
      await control.focus();
      const box = (await control.boundingBox())!;
      expect(box.y + box.height).toBeLessThanOrEqual(bar.y);
    }
  });
}
