/** The retired analysis pages must keep resolving, and nothing in the app may
 * still link to them (a link would work, but only through a redirect hop). */

import { describe, expect, it } from "vitest";
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import nextConfig from "../../next.config.mjs";

const RETIRED = {
  "/risk": "/analyze?view=drivers",
  "/scenarios": "/analyze?view=stress",
  "/quant": "/analyze?view=stress",
} as const;

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx?$/.test(name) && !/\.test\.tsx?$/.test(name) ? [path] : [];
  });
}

describe("retired analysis routes", () => {
  it("the link check recognises the forms a link can take, and only those", () => {
    const pattern =
      /(?:href\s*[=:]\s*\{?\s*|pathname:\s*|push\(|replace\(|assign\(|redirect\(|authHref\([^,]+,\s*)["'`]\/(risk|scenarios|quant)(?=["'`?#/])/;
    for (const hit of [
      'href="/risk"',
      "href: '/quant'",
      'href={"/scenarios"}',
      "href={`/risk?x=1`}",
      'href="/risk#top"',
      'href = "/risk/"',
      '{ pathname: "/quant" }',
      'router.push("/scenarios")',
      'location.assign("/quant")',
      'redirect("/risk")',
      'authHref("/login", "/risk")',
    ]) {
      expect(pattern.test(hit), hit).toBe(true);
    }
    for (const miss of [
      'href="/risk-today"',
      "href={`/portfolios/${id}/risk`}",
      'apiFetch("/api/v1/risk/scenarios")',
      '"/quant",',
    ]) {
      expect(pattern.test(miss), miss).toBe(false);
    }
  });

  it("each redirects to the Analyze stage that holds the same analysis", async () => {
    const rules = await (nextConfig as { redirects: () => Promise<
      { source: string; destination: string; permanent: boolean }[]
    > }).redirects();
    for (const [source, destination] of Object.entries(RETIRED)) {
      expect(rules).toContainEqual({ source, destination, permanent: false });
    }
  });

  it("only redirects to stages the workspace actually has", async () => {
    const workspace = readFileSync(
      join(process.cwd(), "src/components/analyze-workspace.tsx"),
      "utf8",
    );
    for (const destination of Object.values(RETIRED)) {
      const view = new URL(destination, "https://x.test").searchParams.get("view");
      expect(workspace).toContain(`{ value: "${view}",`);
    }
  });

  it("no page file exists for a retired route (it would shadow nothing, but mislead)", () => {
    for (const source of Object.keys(RETIRED)) {
      expect(() => statSync(join(process.cwd(), "src/app", source))).toThrow();
    }
  });

  it("no in-app link or navigation still targets a retired route", () => {
    const offenders: string[] = [];
    // href="/risk", href: "/quant", { pathname: "/risk" }, push("/scenarios"),
    // location.assign("/quant"), redirect("/risk"), authHref("/login", "/risk")…
    // The lookahead stops /risk-today and /portfolios/${id}/risk from matching.
    const pattern =
      /(?:href\s*[=:]\s*\{?\s*|pathname:\s*|push\(|replace\(|assign\(|redirect\(|authHref\([^,]+,\s*)["'`]\/(risk|scenarios|quant)(?=["'`?#/])/;
    for (const file of sources(join(process.cwd(), "src"))) {
      if (pattern.test(readFileSync(file, "utf8"))) offenders.push(file);
    }
    expect(offenders).toEqual([]);
  });
});
