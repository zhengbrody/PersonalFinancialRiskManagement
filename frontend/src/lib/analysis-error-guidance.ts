/**
 * What to tell someone when an analysis could not run, and where to send them.
 *
 * One mapping for every screen that runs the score or the risk report, so a
 * failure always names what happened and — when the fix is on another screen —
 * links to it. Unknown failures keep the server's own message.
 */

import { ApiError } from "@/lib/api";

export type AnalysisErrorGuidance = {
  headline: string;
  body: string;
  /** Present only when the fix may live on another screen. */
  action?: { href: string; label: string };
};

const HOLDINGS = { href: "/portfolios", label: "Open Holdings" } as const;

/**
 * Retry is always offered alongside this guidance. The server reports "no
 * holdings" and "nothing could be priced" for a failed read as well as for a
 * genuinely empty book, so the copy says what we could not do — never that the
 * book is empty — and the user can always try again.
 */
export function analysisErrorGuidance(error: unknown): AnalysisErrorGuidance {
  const code = error instanceof ApiError ? error.code : "unknown";
  switch (code) {
    case "no_active_portfolio":
      return {
        headline: "No holdings found to analyze",
        body: "We could not find any holdings to analyze. If you have not added holdings yet, add them in Holdings. If you have, try again.",
        action: HOLDINGS,
      };
    case "no_priced_holdings":
      return {
        headline: "None of the holdings could be priced",
        body: "We could not get a price for any holding just now. Try again; if it keeps happening, check the symbols and share counts in Holdings.",
        action: HOLDINGS,
      };
    case "no_market_data":
      return {
        headline: "Market data unavailable",
        body: "Price history could not be fetched just now. Nothing in your portfolio was changed. Try again in a minute.",
      };
    default:
      return {
        headline: "Could not run the analysis",
        body:
          error instanceof Error && error.message
            ? error.message
            : "Something went wrong. Nothing in your portfolio was changed.",
      };
  }
}
