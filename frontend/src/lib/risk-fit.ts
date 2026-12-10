/** Risk Fit: the one rule for "has the user told us their risk tolerance", and
 * the plain words for each level. */

import type { CopilotPreferences } from "@/lib/queries";

export const RISK_TOLERANCES = [
  { value: 1, label: "1 — Very cautious" },
  { value: 2, label: "2 — Cautious" },
  { value: 3, label: "3 — Balanced" },
  { value: 4, label: "4 — Growth" },
  { value: 5, label: "5 — Aggressive" },
] as const;

/** A confirmed record without a tolerance does not count: the score would
 * still be using the neutral baseline. */
export function isRiskFitConfirmed(prefs: CopilotPreferences | undefined): boolean {
  return Boolean(prefs?.confirmed) && prefs?.risk_tolerance != null;
}
