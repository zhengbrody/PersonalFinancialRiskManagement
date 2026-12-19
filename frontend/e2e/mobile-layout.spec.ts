/**
 * Small-screen layout guard: from a 320px phone to a 768px tablet, no consumer
 * surface may scroll the PAGE horizontally. Inner `overflow-x:auto` containers (wide
 * tables) are allowed — those don't widen the document, so this catches only
 * true page-level overflow. Covers the marketing pages, the auth forms, and the
 * signed-in PortfolioForm (the mobile-responsive fix).
 */

import { test, expect } from "./support/fixtures";
import { seedSession } from "./support/auth";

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
