import { beforeEach, describe, expect, it, vi } from "vitest";
import { renderHook } from "@testing-library/react";
import type { ScoreResponse } from "@/lib/schemas";

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
import { track } from "@/lib/analytics";
import { useScoreViewed } from "./use-score-viewed";

const score = (n: number) => ({ overall_score: n }) as ScoreResponse;
const calls = (name: string) => vi.mocked(track).mock.calls.filter(([n]) => n === name).length;

beforeEach(() => {
  vi.mocked(track).mockClear();
  const store = new Map<string, string>();
  Object.defineProperty(window, "localStorage", {
    configurable: true,
    value: {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    },
  });
});

describe("useScoreViewed", () => {
  it("reports the first score ever once, and each new score once", () => {
    const { rerender } = renderHook(({ s }) => useScoreViewed(s), {
      initialProps: { s: undefined as ScoreResponse | undefined },
    });
    expect(track).not.toHaveBeenCalled();
    rerender({ s: score(700) });
    rerender({ s: score(700) });
    expect(calls("score_viewed")).toBe(1);
    expect(calls("first_score_completed")).toBe(1);
    rerender({ s: score(710) });
    expect(calls("score_viewed")).toBe(2);
    expect(calls("first_score_completed")).toBe(1);
  });
});
