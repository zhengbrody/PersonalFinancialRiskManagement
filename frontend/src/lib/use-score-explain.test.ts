import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import type { ScoreResponse } from "@/lib/schemas";

const last: { data: unknown; isLoading: boolean } = { data: undefined, isLoading: false };
const explain = vi.fn();
vi.mock("@/lib/queries", () => ({
  useLastSnapshot: () => last,
  useRiskExplain: (input: unknown) => {
    explain(input);
    return { data: undefined, isLoading: false };
  },
}));

import { useScoreExplain } from "./use-score-explain";

const SCORE = { overall_score: 600, metrics: {}, dimensions: {} } as unknown as ScoreResponse;

beforeEach(() => {
  explain.mockClear();
  Object.assign(last, { data: undefined, isLoading: false });
});

describe("useScoreExplain", () => {
  it("includes the previous score in the question", () => {
    last.data = { snapshot: { overall_score: 640, as_of: "2026-01-01" } };
    renderHook(() => useScoreExplain(SCORE));
    expect(explain.mock.lastCall![0].snapshot_delta).toMatchObject({ prev_overall_score: 640 });
  });

  it("asks once: not before the previous score is known", () => {
    last.isLoading = true;
    renderHook(() => useScoreExplain(SCORE));
    expect(explain).toHaveBeenLastCalledWith(null);
  });

  it("counts waiting for the previous score as loading, but not waiting for nothing", () => {
    last.isLoading = true;
    expect(renderHook(() => useScoreExplain(SCORE)).result.current.isLoading).toBe(true);
    expect(renderHook(() => useScoreExplain(undefined)).result.current.isLoading).toBe(false);
  });

  it("does not ask without a score", () => {
    renderHook(() => useScoreExplain(undefined));
    expect(explain).toHaveBeenLastCalledWith(null);
  });
});
