/**
 * The three parts of the risk report that say how far its figures can be trusted: the
 * holdings it only approximates, what the holdings have in common, and the model check.
 * Each must fit a phone and stay readable in both themes.
 */

import type { Page, TestInfo } from "@playwright/test";

import { seedSession } from "./support/auth";
import { expect, test } from "./support/fixtures";
import report from "./fixtures/risk-report.json";

const ok = (data: unknown) => ({ json: { data, error: null, meta: { request_id: "e2e" } } });

const APPROXIMATIONS = {
  holdings: [
    {
      ticker: "HALT",
      reason: "no_price",
      treatment: "counted_as_cash",
      explanation:
        "No usable price history, so it is counted as cash here. Cash does not fall, so your real risk may be higher than these figures.",
      market_value: 15000,
      share_of_assets: 0.28,
      trading_days: 0,
    },
    {
      ticker: "AAA270319P00040000",
      reason: "no_price",
      treatment: "option_unpriced",
      explanation:
        "No market price for this option. What it is worth is unknown, and these figures may leave out its risk.",
      market_value: null,
      share_of_assets: null,
      trading_days: null,
    },
  ],
  share_of_assets: null,
  low_readings_withheld: true,
};

const COMMON = {
  status: "measured",
  benchmark: "SPY",
  as_of: "2026-12-08",
  holdings: 5,
  measured: 4,
  measured_share: 0.72,
  not_measured: ["HALT"],
  market: { beta_now: 1.24, days_now: 60, beta_before: 0.98, days_before: 191, change: "more", explained: 0.62 },
  pairs: [
    { a: "AAA", b: "BBB", correlation: 0.91, days: 251, share_of_holdings: 0.45 },
    { a: "AAA", b: "BTC-USD", correlation: 0.44, days: 251, share_of_holdings: 0.3 },
    { a: "BBB", b: "CCC", correlation: 0.31, days: 251, share_of_holdings: 0.38 },
  ],
  pairs_among: 6,
  contributors: [
    { ticker: "AAA", share_of_risk: 0.55, share_of_holdings: 0.3 },
    { ticker: "BTC-USD", share_of_risk: 0.24, share_of_holdings: 0.08 },
    { ticker: "BBB", share_of_risk: 0.14, share_of_holdings: 0.15 },
  ],
  correlation: { all_days: 0.52, down_days: 0.47, up_days: 0.31, days: 251, days_down: 108, days_up: 142, pairs: 6 },
};

const figure = (method: string, breaches: number, loss: number, count = "in_line") => ({
  method,
  breaches,
  breach_rate: breaches / 498,
  average_quantile_loss: loss,
  p_count: 0.3,
  p_clustering: 0.4,
  count,
});

const MODEL_CHECK = {
  basis: "in_sample",
  n_days: 378,
  var_95: 0.019,
  var_99: 0.027,
  breaches_95: 27,
  expected_95: 18.9,
  breaches_99: 5,
  expected_99: 3.8,
  worst_day: -0.06,
  histogram: Array.from({ length: 21 }, (_, i) => ({
    x: -0.05 + i * 0.005,
    count: Math.round(70 * Math.exp(-((i - 10) ** 2) / 14)),
  })),
  out_of_sample: {
    status: "checked",
    reason: null,
    training_days: 252,
    test_days_needed: 250,
    first_test_day: "2024-12-10",
    last_test_day: "2026-12-08",
    test_days: 498,
    days_left_out: 4,
    expected_breaches: 24.9,
    shown: figure("historical", 31, 0.00112),
    compared_with: [figure("normal", 28, 0.0011), figure("fixed", 60, 0.00131, "too_many")],
    not_covered: [
      { ticker: "HALT", reason: "no_price", trading_days: null, share_of_priced: null },
      { ticker: "AAA270319P00040000", reason: "option", trading_days: null, share_of_priced: null },
    ],
    notes: [
      "It replays the share counts you hold now, valued at the close before each test day. It is not a record of what you held then, or of figures shown to you then.",
      "Cash, loans and options are not in this check. The percentages are of the holdings it covers, not of your own money, so with a loan the same day costs you a larger share.",
      "Dividends are not added back, so the day one is paid out counts as a small loss.",
    ],
  },
};

async function openReport(page: Page, modelCheck: unknown = MODEL_CHECK) {
  await seedSession(page);
  await page.route("**/api/v1/risk/report_from_active", (route) =>
    route.fulfill(ok({ ...report, approximations: APPROXIMATIONS, common_exposure: COMMON })),
  );
  await page.route("**/api/v1/risk/var_backtest", (route) => route.fulfill(ok(modelCheck)));
  await page.goto("/analyze?view=drivers");
  await expect(page.getByTestId("common-exposure")).toBeVisible();
}

const shot = (info: TestInfo, name: string) => ({
  path: info.outputPath(`${name}.png`),
  animations: "disabled" as const,
});

for (const width of [320, 390, 1440]) {
  test(`the three parts fit ${width}px in both themes`, async ({ page }, info) => {
    test.skip(info.project.name !== "chromium", "sets its own widths");
    // Tall enough for a whole part, so no bar of the page covers the pictures.
    await page.setViewportSize({ width, height: 2600 });
    await openReport(page);
    await page.getByText("Has the loss estimate held up").click();
    await expect(page.getByTestId("out-of-sample")).toBeVisible();
    await page.getByText("The recent sample").click();
    await expect(page.getByTestId("var-histogram").locator("svg")).toBeVisible();

    const parts = {
      approximated: page.getByRole("region", { name: "Approximated holdings" }),
      common: page.getByTestId("common-exposure"),
      check: page.locator("details", { has: page.getByTestId("out-of-sample") }).last(),
    };
    for (const theme of ["light", "dark"]) {
      await page.evaluate(
        (dark) => document.documentElement.classList.toggle("dark", dark),
        theme === "dark",
      );
      await page.getByTestId("var-histogram").hover();
      for (const [name, part] of Object.entries(parts)) {
        await part.screenshot(shot(info, `${name}-${width}-${theme}`));
      }
    }
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - document.documentElement.clientWidth,
    );
    expect(overflow).toBeLessThanOrEqual(1);
    for (const part of Object.values(parts)) {
      const box = (await part.boundingBox())!;
      expect(box.x).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width).toBeLessThanOrEqual(width + 1);
    }
  });
}

test("what is approximated is open and above the first figure", async ({ page }) => {
  await openReport(page);
  const box = page.getByRole("region", { name: "Approximated holdings" });
  await expect(box).toContainText("Value unknown");
  const top = (await box.boundingBox())!.y;
  const first = (await page.getByText("Potential losses").first().boundingBox())!.y;
  expect(top).toBeLessThan(first);
});

test("the model check is asked for only when its section is opened", async ({ page }) => {
  let asked = 0;
  page.on("request", (r) => {
    if (r.url().includes("/risk/var_backtest")) asked += 1;
  });
  await openReport(page);
  expect(asked).toBe(0);
  await page.getByText("Has the loss estimate held up").click();
  await expect(page.getByTestId("out-of-sample")).toContainText("31 days");
  expect(asked).toBe(1);
});

test("too few days give a reason, not a result", async ({ page }) => {
  await openReport(page, {
    ...MODEL_CHECK,
    n_days: 0,
    var_95: null,
    out_of_sample: {
      ...MODEL_CHECK.out_of_sample,
      status: "unavailable",
      reason: "Trading days of prices so far: NEW (119). The check needs 502.",
      shown: null,
      compared_with: [],
      test_days: 0,
      expected_breaches: null,
    },
  });
  await page.getByText("Has the loss estimate held up").click();
  const check = page.getByTestId("out-of-sample");
  await expect(check).toContainText("No result.");
  await expect(check.getByRole("table")).toHaveCount(0);
  await expect(page.getByText("The recent sample")).toHaveCount(0);
});
