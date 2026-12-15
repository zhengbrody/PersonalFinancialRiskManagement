/**
 * Zod must never call `Function(...)`: the Content-Security-Policy has no
 * 'unsafe-eval', and the browser reports the attempt even though Zod swallows
 * the refusal. See `zod.ts`.
 */

import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";

import { afterEach, describe, expect, it, vi } from "vitest";

const SRC = join(__dirname, "..");

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.(ts|tsx)$/.test(name) ? [path] : [];
  });
}

describe("zod entry point", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.resetModules();
  });

  it("is the only module that imports zod", () => {
    const direct = sources(SRC)
      .filter((path) =>
        /from\s+["']zod(\/[^"']*)?["']|import\s+["']zod["']/.test(
          readFileSync(path, "utf8"),
        ),
      )
      .map((path) => relative(SRC, path));
    expect(direct).toEqual(["lib/zod.ts"]);
  });

  it("building and using a schema never reaches Function()", async () => {
    vi.resetModules();
    const calls: unknown[][] = [];
    const Real = globalThis.Function;
    vi.stubGlobal(
      "Function",
      new Proxy(Real, {
        apply: (target, self, args) => {
          calls.push(args);
          return Reflect.apply(target, self, args);
        },
        construct: (target, args) => {
          calls.push(args);
          return Reflect.construct(target, args);
        },
      }),
    );
    const { z } = await import("./zod");
    const schema = z.object({ n: z.number(), s: z.string().optional() });
    expect(schema.parse({ n: 1 })).toEqual({ n: 1 });
    expect(schema.safeParse({ n: "no" }).success).toBe(false);
    expect(calls).toEqual([]);
    expect(z.config().jitless).toBe(true);
  });
});
