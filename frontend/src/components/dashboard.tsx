"use client";

/**
 * The signed-in home. `/` is an auth switch (see app/page.tsx): signed-in →
 * this, anonymous → the marketing landing. The dashboard is now the **Today**
 * action center — a focused "what to look at next" surface, not a long report.
 * This thin wrapper only fires the score funnel events off the shared
 * active-score query; Today owns the UI.
 */

import { Today } from "@/components/today";
import { useActiveScore } from "@/lib/queries";
import { useScoreViewed } from "@/lib/use-score-viewed";

export function Dashboard() {
  // Shared cached query (Today reads the same one — no double fetch).
  useScoreViewed(useActiveScore().data);
  return <Today />;
}
