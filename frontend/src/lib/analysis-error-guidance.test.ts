import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { analysisErrorGuidance } from "./analysis-error-guidance";

const api = (code: string, message = "server text") => new ApiError(422, code, message);

describe("analysisErrorGuidance", () => {
  it("links to Holdings when no holdings were found, without claiming the book is empty", () => {
    const g = analysisErrorGuidance(api("no_active_portfolio"));
    expect(g.action).toEqual({ href: "/portfolios", label: "Open Holdings" });
    // The server sends this code for a failed read too, so the copy must not
    // state that the portfolio has no holdings.
    expect(`${g.headline} ${g.body}`).not.toMatch(/has no holdings|is empty/i);
    expect(g.body).toMatch(/try again/i);
  });

  it("links to Holdings when nothing could be priced, and still suggests trying again", () => {
    const g = analysisErrorGuidance(api("no_priced_holdings"));
    expect(g.action?.href).toBe("/portfolios");
    expect(g.body).toMatch(/try again/i);
    expect(g.body).toMatch(/symbols/i);
  });

  it("says nothing was changed on a market-data outage and does not send the user to Holdings", () => {
    const g = analysisErrorGuidance(api("no_market_data"));
    expect(g.body).toMatch(/nothing in your portfolio was changed/i);
    expect(g.action).toBeUndefined();
  });

  it("never names a data vendor to the user", () => {
    for (const code of ["no_active_portfolio", "no_priced_holdings", "no_market_data"]) {
      const g = analysisErrorGuidance(api(code));
      expect(`${g.headline} ${g.body}`).not.toMatch(/yfinance|yahoo|massive|fmp/i);
    }
  });

  it("keeps the server's message for an unknown failure, with no link", () => {
    const g = analysisErrorGuidance(api("something_else", "Upstream timed out"));
    expect(g.body).toBe("Upstream timed out");
    expect(g.action).toBeUndefined();
    expect(analysisErrorGuidance(new Error("")).body).toMatch(/nothing in your portfolio was changed/i);
  });
});
