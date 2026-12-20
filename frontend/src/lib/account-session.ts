"use client";

/**
 * What the user set for this visit: hidden amounts, and the loss they said they
 * could accept. The limit belongs to one portfolio and one price move. It is the
 * user's own number: never suggested, and not stored on the server until they
 * save a plan with it. Keys use the mm:account: prefix, which
 * user-scoped-storage clears when the signed-in user changes.
 */

import { createSessionStore } from "@/lib/session-store";
import { signedUsd, usd } from "@/lib/account-format";

const HIDDEN_TEXT = "Hidden";

type StoredScenario = { shockPct: number; limitUsd: number | null };

const hiddenStore = createSessionStore<boolean>((raw) => raw === true, false);
const scenarioStore = createSessionStore<StoredScenario | null>((raw) => {
  const r = raw as { shockPct?: unknown; limitUsd?: unknown } | null;
  const shockPct = Number(r?.shockPct);
  if (!Number.isFinite(shockPct) || shockPct === 0 || shockPct < -0.95 || shockPct > 1) return null;
  const limit = r?.limitUsd == null ? null : Number(r.limitUsd);
  return { shockPct, limitUsd: limit != null && Number.isFinite(limit) && limit > 0 ? limit : null };
}, null);

/** Money text that respects "hide amounts" everywhere, including chart
 *  tooltips and screen-reader text. Percentages stay visible. */
export function useAmounts() {
  const [hidden, setHidden] = hiddenStore.useStored("mm:account:hide-amounts");
  return {
    hidden,
    toggle: () => setHidden(hidden ? null : true),
    usd: (v: number | null | undefined, o?: { cents?: boolean }) => (hidden ? HIDDEN_TEXT : usd(v, o)),
    signedUsd: (v: number | null | undefined, o?: { cents?: boolean }) =>
      hidden ? HIDDEN_TEXT : signedUsd(v, o),
    /** A sentence or plan name that can carry dollar amounts of its own. */
    text: (s: string) => (hidden ? s.replace(/[−+-]?\$\d[\d,]*(\.\d+)?/g, HIDDEN_TEXT) : s),
  };
}

const DEFAULT_SCENARIO: StoredScenario = { shockPct: -0.1, limitUsd: null };

/** The price move and the user's loss limit, shared by Today and the test. */
export function useScenario(portfolioId: string | null) {
  const [stored, setStored] = scenarioStore.useStored(`mm:account:scenario:${portfolioId ?? "none"}`);
  const scenario = stored ?? DEFAULT_SCENARIO;
  return {
    ...scenario,
    /** A limit was set for one move, so a different move starts without it. */
    setShock: (shockPct: number) =>
      setStored({ shockPct, limitUsd: shockPct === scenario.shockPct ? scenario.limitUsd : null }),
    setLimit: (limitUsd: number | null) => setStored({ ...scenario, limitUsd }),
  };
}
