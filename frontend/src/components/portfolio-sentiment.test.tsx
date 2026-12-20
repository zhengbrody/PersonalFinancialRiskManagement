/**
 * PortfolioSentiment: signed-in, on-demand scoring → per-holding chips; quota
 * → "see plans" CTA. MarketNews: public headline list.
 */

import { afterEach, describe, expect, it, vi } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithQuery } from "@/test-utils";

vi.mock("@/lib/analytics", () => ({ track: vi.fn() }));
vi.mock("@/lib/auth-context", () => ({
  useAuth: () => ({
    user: { id: "u-1", email: "owner@mindmarket.test" },
    accessToken: "jwt-here",
    configured: true,
    loading: false,
  }),
}));

import { PortfolioSentiment } from "./portfolio-sentiment";
import { MarketNews } from "./market-news";

function mockJson(body: Record<string, unknown>, status = 200) {
  const withMeta = { ...body, meta: { request_id: "r" } };
  return new Response(JSON.stringify(withMeta), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe("PortfolioSentiment", () => {
  it("shows the score and the headlines behind it, not a model's own words", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mockJson({
        data: {
          sentiments: [
            {
              ticker: "NVDA",
              score: 78,
              label: "Bullish",
              narrative: "",
              headlines: ["Nvidia beats estimates", "New chip ships early"],
              headline_count: 2,
            },
          ],
          ai_generated: true,
        },
        error: null,
        meta: {},
      }),
    );

    const user = userEvent.setup();
    renderWithQuery(<PortfolioSentiment />);
    await user.click(screen.getByRole("button", { name: /score my holdings/i }));

    expect(await screen.findByText("NVDA")).toBeInTheDocument();
    expect(screen.getByText("Bullish")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "NVDA headlines, 78 of 100" })).toBeInTheDocument();
    expect(screen.getByText("2 headlines read")).toBeInTheDocument();
    expect(screen.getByText("New chip ships early")).toBeInTheDocument();
  });

  it("says a holding was not scored and why, with no bar", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mockJson({
        data: {
          sentiments: [
            {
              ticker: "BND",
              score: null,
              label: "Not scored",
              narrative: "No recent headlines found.",
              headlines: [],
              headline_count: 0,
            },
          ],
          ai_generated: false,
        },
        error: null,
      }),
    );
    renderWithQuery(<PortfolioSentiment />);
    await userEvent.setup().click(screen.getByRole("button", { name: /score my holdings/i }));

    expect(await screen.findByText("Not scored")).toBeInTheDocument();
    expect(screen.getByText("No recent headlines found.")).toBeInTheDocument();
    expect(screen.queryByRole("meter")).not.toBeInTheDocument();
    expect(screen.queryByText(/headline counts/i)).not.toBeInTheDocument();
  });

  it("shows a see-plans CTA when out of credits", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mockJson(
        { data: null, error: { code: "quota_exceeded", message: "out of credits" }, meta: {} },
        429,
      ),
    );

    const user = userEvent.setup();
    renderWithQuery(<PortfolioSentiment />);
    await user.click(screen.getByRole("button", { name: /score my holdings/i }));

    expect(await screen.findByText(/out of AI credits/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /see plans/i })).toBeInTheDocument();
  });
});

describe("MarketNews", () => {
  it("renders public headlines", async () => {
    vi.spyOn(globalThis, "fetch").mockResolvedValue(
      mockJson({
        data: {
          items: [{ source: "Reuters", title: "Fed holds rates", link: "http://x", published: "today" }],
          sources: [{ field: "macro_news", provider: "rss_reuters", label: "Reuters", role: "primary" }],
        },
        error: null,
        meta: {},
      }),
    );
    renderWithQuery(<MarketNews />);
    expect(await screen.findByText("Fed holds rates")).toBeInTheDocument();
    expect(screen.getByText("Reuters")).toBeInTheDocument();
  });
});
