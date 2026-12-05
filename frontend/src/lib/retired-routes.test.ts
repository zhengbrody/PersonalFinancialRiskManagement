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
    // href="/risk", href: "/quant", push("/scenarios"), authHref("/login", "/risk")…
    const pattern = /(?:href[=:]\s*\{?|push\(|replace\(|authHref\([^,]+,\s*)["'`]\/(risk|scenarios|quant)["'`?]/;
    for (const file of sources(join(process.cwd(), "src"))) {
      if (pattern.test(readFileSync(file, "utf8"))) offenders.push(file);
    }
    expect(offenders).toEqual([]);
  });
});
