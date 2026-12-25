import { describe, expect, it, vi } from "vitest";
import type { Event } from "@sentry/nextjs";

const init = vi.hoisted(() => vi.fn());
vi.mock("@sentry/nextjs", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@sentry/nextjs")>()),
  init,
}));

import { inboundFiltersIntegration } from "@sentry/nextjs";
import { SENTRY_IGNORE_ERRORS } from "./sentry";

const SAFELINKS =
  "Non-Error promise rejection captured with value: Object Not Found Matching Id:3, MethodName:update, ParamCount:4";

/** Run an event through Sentry's own inbound filter with our ignore list. */
function survives(type: string, value: string): boolean {
  const event: Event = { exception: { values: [{ type, value }] } };
  const client = { getOptions: () => ({ ignoreErrors: SENTRY_IGNORE_ERRORS }) };
  const out = inboundFiltersIntegration().processEvent?.(
    event,
    {},
    client as unknown as Parameters<
      NonNullable<ReturnType<typeof inboundFiltersIntegration>["processEvent"]>
    >[2],
  );
  return out !== null;
}

describe("Sentry ignore list", () => {
  it("contains the SafeLinks scanner pattern, anchored", () => {
    expect(SENTRY_IGNORE_ERRORS.map((r) => r.source)).toContain(
      "^Non-Error promise rejection captured with value: Object Not Found Matching Id:\\d+, MethodName:update, ParamCount:4$",
    );
  });

  it("drops the Outlook/Defender SafeLinks rejection", () => {
    expect(survives("UnhandledRejection", SAFELINKS)).toBe(false);
  });

  it("keeps ordinary errors, and near-misses of the scanner text", () => {
    expect(survives("TypeError", "Cannot read properties of undefined (reading 'map')")).toBe(true);
    expect(survives("Error", "Object Not Found Matching Id:3, MethodName:update, ParamCount:4")).toBe(true);
    expect(survives("UnhandledRejection", `${SAFELINKS} (from our code)`)).toBe(true);
    expect(
      survives("UnhandledRejection", SAFELINKS.replace("MethodName:update", "MethodName:save")),
    ).toBe(true);
  });

  it("is what the browser Sentry client is initialised with", async () => {
    await import("../../sentry.client.config");
    expect(init).toHaveBeenCalledWith(
      expect.objectContaining({ ignoreErrors: SENTRY_IGNORE_ERRORS }),
    );
  });
});
