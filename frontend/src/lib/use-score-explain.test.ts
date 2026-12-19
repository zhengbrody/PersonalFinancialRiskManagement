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

  it("does not wait for the previous score", () => {
    last.isLoading = true;
    renderHook(() => useScoreExplain(SCORE));
    expect(explain.mock.lastCall![0]).toMatchObject({ source: "score", overall_score: 600 });
    expect(explain.mock.lastCall![0]).not.toHaveProperty("snapshot_delta");
  });

  it("does not ask without a score", () => {
    renderHook(() => useScoreExplain(undefined));
    expect(explain).toHaveBeenLastCalledWith(null);
  });
});
