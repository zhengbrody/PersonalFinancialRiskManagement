/**
 * Margin-call distance — how far a book can fall, uniformly, before account
 * equity reaches the maintenance requirement.
 *
 * With gross long market value V, margin loan L and a maintenance requirement
 * ratio m (equity ÷ market value, 0 < m < 1), a uniform decline d leaves value
 * V·(1−d) and equity V·(1−d) − L. Setting equity ÷ value = m and solving:
 *
 *     d = 1 − L / (V · (1 − m))
 *
 * FIRST-ORDER ONLY. It assumes every position falls by the same fraction at the
 * same time, the loan stays constant, and one blended requirement applies to
 * the whole book. Options and crypto are excluded (they carry their own
 * requirements and do not move one-for-one), and so is cash. Brokers set — and
 * change — house requirements per security, so `m` must come from the user's
 * own broker; the 25% regulatory minimum is a floor for reference, never a
 * broker's actual rule.
 *
 * Educational arithmetic, not a prediction and not advice.
 */

/** FINRA Rule 4210 minimum for long equity — a reference floor only. */
export const REGULATORY_MINIMUM_MAINTENANCE = 0.25;

export type MarginCallDistance =
  /** Equity is still above maintenance; `decline` (0 < decline < 1) reaches it. */
  | { status: "above_maintenance"; decline: number; valueAtCall: number }
  /** Equity is already at or below the requirement (decline ≤ 0). */
  | { status: "already_below_maintenance"; decline: number; valueAtCall: number };

export function marginCallDistance(
  grossLongValue: number,
  marginLoan: number,
  maintenanceRatio: number,
): MarginCallDistance | null {
  if (
    !Number.isFinite(grossLongValue) ||
    !Number.isFinite(marginLoan) ||
    !Number.isFinite(maintenanceRatio)
  ) {
    return null;
  }
  if (marginLoan <= 0) return null; // no loan → no margin call
  if (grossLongValue <= 0) return null; // nothing to measure a decline against
  if (maintenanceRatio <= 0 || maintenanceRatio >= 1) return null;

  const valueAtCall = marginLoan / (1 - maintenanceRatio);
  const decline = 1 - valueAtCall / grossLongValue;
  return {
    status: decline <= 0 ? "already_below_maintenance" : "above_maintenance",
    decline,
    valueAtCall,
  };
}
