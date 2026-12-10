/**
 * Core auth-gated journey: signed-in → dashboard score → Analyze → copilot Q&A.
 *
 * This is exactly the path that's painful to unit-test (deep useActiveScore /
 * useRiskExplain / useLastSnapshot / copilot trees). Here it's driven
 * end-to-end against a mocked backend, asserting only user-visible behavior.
 */

import { test, expect } from "./support/fixtures";
import { seedSession } from "./support/auth";

test.describe("auth-gated core flow", () => {
  test.beforeEach(async ({ page }) => {
    await seedSession(page);
  });

  test("signed-in dashboard shows the active portfolio health score", async ({ page }) => {
    await page.goto("/");
    // The signed-in dashboard (not the marketing landing) renders the active score.
    await expect(page.getByTestId("dashboard-active-score")).toHaveText("782");
  });

  test("Analyze shows the signed-in health score", async ({ page }) => {
    await page.goto("/analyze?view=overview");
    // The saved portfolio is scored automatically (no manual run needed).
    await expect(page.getByTestId("analyze-overall-score")).toHaveText("782");
  });

  test("copilot returns a grounded answer in the single conversation", async ({ page }) => {
    await page.goto("/copilot");

    await page.getByTestId("copilot-input").fill("Is my portfolio too risky?");
    await page.getByTestId("copilot-send").click();

    // The question echoes into the conversation…
    await expect(page.getByText("Is my portfolio too risky?")).toBeVisible();
    // The single input now uses the validated six-section /ask contract.
    await expect(page.getByText("Your health score is 720/1000.")).toBeVisible();
    await expect(page.getByRole("textbox")).toHaveCount(1);
  });
});
