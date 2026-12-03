import { describe, expect, it } from "vitest";
import { marginCallDistance, REGULATORY_MINIMUM_MAINTENANCE } from "./margin-call";

describe("marginCallDistance", () => {
  it("matches the hand-checked case", () => {
    // 1 − 14765.29 / (60138 × 0.7086) = 0.6535
    const r = marginCallDistance(60138, 14765.29, 0.2914);
    expect(r?.status).toBe("above_maintenance");
    expect(Math.abs((r?.decline ?? 0) - 0.6535)).toBeLessThan(0.0005);
  });

  it("equity/value equals the requirement exactly at the returned decline", () => {
    const V = 100_000;
    const L = 30_000;
    const m = 0.3;
    const r = marginCallDistance(V, L, m)!;
    const value = V * (1 - r.decline);
    expect((value - L) / value).toBeCloseTo(m, 12);
    expect(r.valueAtCall).toBeCloseTo(value, 8);
  });

  it("a higher requirement means a shorter distance", () => {
    const low = marginCallDistance(100_000, 30_000, REGULATORY_MINIMUM_MAINTENANCE)!;
    const high = marginCallDistance(100_000, 30_000, 0.4)!;
    expect(low.decline).toBeCloseTo(0.6, 12);
    expect(high.decline).toBeCloseTo(0.5, 12);
    expect(high.decline).toBeLessThan(low.decline);
  });

  it("returns null without a loan", () => {
    expect(marginCallDistance(100_000, 0, 0.25)).toBeNull();
    expect(marginCallDistance(100_000, -5, 0.25)).toBeNull();
  });

  it("returns null on non-finite or out-of-range inputs", () => {
    expect(marginCallDistance(NaN, 1, 0.25)).toBeNull();
    expect(marginCallDistance(100, Infinity, 0.25)).toBeNull();
    expect(marginCallDistance(100, 1, NaN)).toBeNull();
    expect(marginCallDistance(100, 1, 0)).toBeNull();
    expect(marginCallDistance(100, 1, 1)).toBeNull();
    expect(marginCallDistance(0, 1, 0.25)).toBeNull();
  });

  it("reports already-below-maintenance when the decline is not positive", () => {
    // equity 20 / value 100 = 20% < 25%
    const below = marginCallDistance(100, 80, 0.25)!;
    expect(below.status).toBe("already_below_maintenance");
    expect(below.decline).toBeLessThan(0);
    // exactly at the requirement: 25 / 100
    const at = marginCallDistance(100, 75, 0.25)!;
    expect(at.status).toBe("already_below_maintenance");
    expect(at.decline).toBeCloseTo(0, 12);
  });
});
