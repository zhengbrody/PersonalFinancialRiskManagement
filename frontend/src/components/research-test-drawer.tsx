"use client";

/** "Test in my portfolio" from a Research page: the same test as in Analyze,
 *  opened with this ticker and nothing else filled in. */

import { TestAChange } from "@/components/simulate/test-a-change";
import { Sheet } from "@/components/ui/sheet";

export function ResearchTestDrawer({
  ticker,
  open,
  onClose,
}: {
  ticker: string;
  open: boolean;
  onClose: () => void;
}) {
  const symbol = ticker.toUpperCase();
  return (
    <Sheet open={open} onClose={onClose} title={`Test ${symbol} in your portfolio`}>
      <TestAChange key={symbol} ticker={symbol} stacked />
    </Sheet>
  );
}
