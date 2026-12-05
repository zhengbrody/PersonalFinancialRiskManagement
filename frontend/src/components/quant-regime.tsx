"use client";

/**
 * Regime transitions for the Markets page. Reuses the existing public
 * /macro/regime_detail data (no new endpoint) and adds a client-computed
 * regime transition matrix from the ~1y history — "once you're in regime X,
 * where do you tend to go next?".
 */

import { useMemo } from "react";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { useRegimeDetail, type RegimeDetail } from "@/lib/queries";

/**
 * The transition matrix only: Markets already shows the current regime through
 * MarketSeason, which reads the same query.
 */
export function RegimeTransitions() {
  const q = useRegimeDetail();
  if (q.isLoading) return <Skeleton className="h-40" />;
  if (q.isError || !q.data) return <RegimeUnavailable />;
  return <TransitionMatrix history={q.data.history} />;
}

function RegimeUnavailable() {
  return (
    <Card>
      <CardContent className="py-6 text-sm text-muted-foreground">
        Regime history could not be loaded right now. Nothing is shown rather
        than an estimate.
      </CardContent>
    </Card>
  );
}

function TransitionMatrix({ history }: { history: RegimeDetail["history"] }) {
  const { regimes, matrix } = useMemo(() => buildMatrix(history), [history]);

  if (regimes.length === 0) {
    return (
      <Card>
        <CardContent className="py-6 text-sm text-muted-foreground">
          Not enough regime history to build a transition matrix yet.
        </CardContent>
      </Card>
    );
  }

  return (
    <Card>
      <CardHeader className="pb-2">
        <CardTitle className="text-base">Regime transitions</CardTitle>
        <CardDescription>
          Day-to-day: once in the row regime, the chance of being in each column
          regime tomorrow (from the past year).
        </CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto p-4">
        <table className="text-xs">
          <thead>
            <tr className="text-muted-foreground">
              <th className="px-2 py-1 text-left">from \ to</th>
              {regimes.map((r) => (
                <th key={r} className="px-2 py-1 text-center font-medium">
                  {r}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {regimes.map((from) => (
              <tr key={from}>
                <td className="px-2 py-1 font-medium">{from}</td>
                {regimes.map((to) => {
                  const p = matrix[from]?.[to] ?? 0;
                  return (
                    <td
                      key={to}
                      className="px-2 py-1 text-center font-mono"
                      style={{ backgroundColor: `hsl(var(--primary) / ${(p * 0.6).toFixed(3)})` }}
                    >
                      {(p * 100).toFixed(0)}%
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </CardContent>
    </Card>
  );
}

/** Count adjacent transitions in the history and row-normalise to probabilities. */
function buildMatrix(history: RegimeDetail["history"]): {
  regimes: string[];
  matrix: Record<string, Record<string, number>>;
} {
  const seq = history.map((h) => h.regime).filter(Boolean);
  if (seq.length < 2) return { regimes: [], matrix: {} };

  const regimes = Array.from(new Set(seq)).sort();
  const counts: Record<string, Record<string, number>> = {};
  for (const a of regimes) counts[a] = Object.fromEntries(regimes.map((b) => [b, 0]));
  for (let i = 0; i < seq.length - 1; i++) counts[seq[i]][seq[i + 1]] += 1;

  const matrix: Record<string, Record<string, number>> = {};
  for (const from of regimes) {
    const total = regimes.reduce((s, to) => s + counts[from][to], 0);
    matrix[from] = Object.fromEntries(
      regimes.map((to) => [to, total > 0 ? counts[from][to] / total : 0]),
    );
  }
  return { regimes, matrix };
}
