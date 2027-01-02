import { describe, expect, it } from "vitest";

import fixture from "@/app/research/__fixtures__/bundle.json";
import coverage from "@/app/research/__fixtures__/coverage.json";
import { researchBundleSchema, researchCoverageSchema, type ResearchBundle } from "@/lib/queries";
import { pinClock } from "@/test-utils";
import {
  earningsFact,
  financialsFact,
  momentumFact,
  newsFact,
  peersFact,
  pointsFact,
  sourcesFact,
  valuationFact,
} from "./research-facts";

// Made-up company, answered by the real server code.
const bundle = researchBundleSchema.parse(fixture);
const change = (over: Partial<ResearchBundle>): ResearchBundle => ({ ...bundle, ...over });
const EMPTY = change({
  fact_pack: null,
  financials: null,
  dcf: null,
  peers: null,
  earnings: null,
  thesis: null,
  news: null,
});

pinClock("2026-12-21T12:00:00Z");

describe("the one fact a closed section shows", () => {
  it("comes from the figures inside that section", () => {
    expect(valuationFact(bundle)).toBe("P/E 29.8, base case 54% below the price");
    expect(financialsFact(bundle)).toBe("revenue +12.6% in a year, net margin 24.0%");
    expect(earningsFact(bundle)).toBe("2026-Q3, EPS beat the estimate by 3.0%");
    expect(momentumFact(bundle)).toBe("uptrend, 3.8% below its 52-week high");
    expect(newsFact(bundle)).toBe("1 item");
    expect(pointsFact(bundle)).toBe("7 for, 1 against");
    expect(sourcesFact(researchCoverageSchema.parse(coverage))).toBe(
      "high confidence, 80%, 3 gaps",
    );
  });

  it("says no data instead of a number when there is nothing", () => {
    for (const fact of [
      valuationFact,
      financialsFact,
      earningsFact,
      peersFact,
      momentumFact,
      newsFact,
      pointsFact,
    ]) {
      expect(fact(EMPTY)).toBe("no data");
    }
    // Five companies are listed, but not one figure about them came back.
    expect(peersFact(bundle)).toBe("no data");
  });

  it("does not turn a worthless base case into more than 100% below", () => {
    const dcf = { ...bundle.dcf!, implied_value_per_share: -5, upside_pct: -1.05 };
    expect(valuationFact(change({ dcf }))).toBe("P/E 29.8, no positive value in the base case");
    const close = { ...bundle.dcf!, implied_value_per_share: 100.2, upside_pct: 0.002 };
    expect(valuationFact(change({ dcf: close }))).toBe("P/E 29.8, base case close to the price");
    const invalid = { ...bundle.dcf!, valid: false };
    expect(valuationFact(change({ dcf: invalid }))).toBe("P/E 29.8");
  });

  it("falls back to the change in EPS when no estimate was published", () => {
    const periods = [{ ...bundle.earnings!.periods[0], eps_beat: null, eps_surprise_pct: null }];
    expect(earningsFact(change({ earnings: { ...bundle.earnings!, periods } }))).toBe(
      "2026-Q3, EPS +12.6% in a year",
    );
    const met = [{ ...bundle.earnings!.periods[0], eps_surprise_pct: 0 }];
    expect(earningsFact(change({ earnings: { ...bundle.earnings!, periods: met } }))).toBe(
      "2026-Q3, EPS met the estimate",
    );
  });

  it("compares with the peers once their figures are there", () => {
    const percentiles = [
      { metric: "pe", subject_value: 29.8, peer_median: 24, percentile: 0.75, n: 5 },
    ];
    expect(peersFact(change({ peers: { ...bundle.peers!, percentiles } }))).toBe(
      "P/E 29.8 against a median of 24.0",
    );
  });

  it("dates the news by the newest item that has a date", () => {
    const item = bundle.news!.items[0];
    const items = [item, { ...item, published: "2026-12-01 09:00:00" }, { ...item, published: "2026-12-11" }];
    expect(newsFact(change({ news: { ...bundle.news!, items } }))).toBe("3 items, latest Dec 11");
  });
});
