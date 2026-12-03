/**
 * Page context sent with a Copilot question: which screen the user is on and,
 * on the research screen, which symbol is loaded.
 *
 * The server treats both as untrusted steering hints (it re-validates them and
 * never cites them as evidence). The checks here mirror the server's so a value
 * it would drop is never sent, and so an account identifier in a path does not
 * travel with the question.
 */

import { readSession } from "@/lib/use-session-state";

/** Same shape the server accepts for a route. */
const ROUTE_RE = /^\/[A-Za-z0-9/_-]{0,119}$/;
/** Same shape the server accepts for a context ticker. */
const TICKER_RE = /^[A-Z][A-Z0-9.-]{0,9}$/;
const UUID_RE =
  /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/gi;

/**
 * The symbol whose data is on the research screen right now. Written by that
 * screen only after the data arrives — unlike the search key, which is set as
 * soon as a symbol is submitted and stays set when the lookup fails.
 */
export const RESEARCH_LOADED_KEY = "mm:research:loaded";

/** The route sent when the current path cannot be used. */
export const DEFAULT_COPILOT_ROUTE = "/copilot";

export type CopilotPageContext = { route: string; ticker?: string };

export function copilotPageContext(
  pathname: string | null | undefined,
): CopilotPageContext {
  const templated = (pathname ?? "").replace(UUID_RE, "id");
  const route =
    ROUTE_RE.test(templated) && !templated.includes("//")
      ? templated
      : DEFAULT_COPILOT_ROUTE;
  if (!route.startsWith("/research")) return { route };
  const stored = readSession<unknown>(RESEARCH_LOADED_KEY);
  const ticker = typeof stored === "string" ? stored.trim().toUpperCase() : "";
  return TICKER_RE.test(ticker) ? { route, ticker } : { route };
}
