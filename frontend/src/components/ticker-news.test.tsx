/**
 * TickerNews: headlines and filings with their source, from /research/news.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import { renderWithQuery } from "@/test-utils";

vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({ user: { id: "u-1" }, accessToken: "jwt", configured: true, loading: false }),
}));

import { TickerNews } from "./ticker-news";

function newsJson() {
  return new Response(
    JSON.stringify({
      data: {
        items: [
          { title: "Apple beats earnings", url: "https://x/a", type: "news", source: "fmp", source_label: "FMP", site: "Reuters", published: "2026-06-13" },
          { title: "AAPL — SEC filings (EDGAR)", url: "https://sec/x", type: "filing", source: "sec", source_label: "SEC EDGAR", site: "SEC EDGAR", published: null },
        ],
        sources: [
          { field: "news", provider: "fmp", label: "FMP", role: "primary" },
          { field: "filings", provider: "sec", label: "SEC EDGAR", role: "primary" },
        ],
        warnings: [],
      },
      error: null,
      meta: { request_id: "r" },
    }),
    { status: 200, headers: { "Content-Type": "application/json" } },
  );
}

afterEach(() => vi.restoreAllMocks());

describe("TickerNews", () => {
  it("renders nothing without a ticker", () => {
    const { container } = renderWithQuery(<TickerNews ticker={null} />);
    expect(container).toBeEmptyDOMElement();
  });

  it("names the kind, source and date of every item", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(newsJson());
    renderWithQuery(<TickerNews ticker="AAPL" />);
    expect(await screen.findByText("Apple beats earnings")).toBeInTheDocument();
    expect(screen.getByText("News · FMP · Reuters · 2026-06-13")).toBeInTheDocument();
    expect(screen.getByText("Filing · SEC EDGAR")).toBeInTheDocument();
  });
});
