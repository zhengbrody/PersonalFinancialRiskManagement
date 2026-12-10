"use client";

/**
 * Create a new portfolio. Form lives in <PortfolioForm>; this page is
 * just the auth gate + mutation wiring.
 */

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { useQueryClient } from "@tanstack/react-query";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { track } from "@/lib/analytics";
import {
  HistoryNotSaved,
  useImportedHistorySave,
} from "@/components/imported-history-save";
import { holdingsBand } from "@/lib/analytics-events";
import { ApiError } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";
import { applyPortfolioSwitch } from "@/lib/portfolio-context";
import { useCreatePortfolio, useMyPortfolios } from "@/lib/queries";
import {
  PortfolioForm,
  valuesToCreateInput,
} from "@/components/portfolio-form";
import { clearAnonHoldings, loadAnonHoldings } from "@/lib/public-risk";

const BLANK_ROWS = [
  { ticker: "", shares: "", avg_cost: "" },
  { ticker: "", shares: "", avg_cost: "" },
];

export default function NewPortfolioPage() {
  const router = useRouter();
  const { user, loading: authLoading, configured } = useAuth();
  const portfoliosQuery = useMyPortfolios();

  useEffect(() => {
    if (!configured) return;
    if (!authLoading && !user) router.replace("/login?next=%2Fportfolios%2Fnew");
  }, [user, authLoading, configured, router]);

  // The form opens differently for a first portfolio, so wait until we know.
  if (!configured || authLoading || !user || portfoliosQuery.isLoading) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-48" />
        <Skeleton className="h-80" />
      </div>
    );
  }

  // On a failed read we do not know, so we do not claim it is their first.
  const isFirst = portfoliosQuery.data?.portfolios.length === 0;
  return <CreatePortfolio userId={user.id} isFirst={isFirst} />;
}

function CreatePortfolio({ userId, isFirst }: { userId: string; isFirst: boolean }) {
  const router = useRouter();
  const queryClient = useQueryClient();
  const mutation = useCreatePortfolio();
  const historySave = useImportedHistorySave();
  // Saving refreshes the portfolio list; the page must not change shape under
  // someone who is still reading a message on it.
  const [firstRun] = useState(isFirst);
  const [serverError, setServerError] = useState<string | null>(null);
  // Handoff from the anonymous risk check: prefill (post-mount, SSR-safe) —
  // nothing is written to the database until the user reviews and saves.
  const [anonRows, setAnonRows] = useState<typeof BLANK_ROWS | null>(null);
  useEffect(() => {
    const anon = loadAnonHoldings();
    if (anon.length > 0) {
      setAnonRows(anon.map((r) => ({ ticker: r.ticker, shares: r.shares, avg_cost: "" })));
    }
  }, []);

  return (
    <div className="mx-auto max-w-2xl space-y-6">
      <header className="space-y-1">
        <p className="text-xs font-medium uppercase tracking-widest text-primary">
          {firstRun ? "Get started" : "Add your holdings"}
        </p>
        <h1 className="text-3xl font-semibold tracking-tight">
          {firstRun ? "Add your holdings" : "New portfolio"}
        </h1>
        <p className="text-sm text-muted-foreground">
          {firstRun
            ? "Tell us what you own and you will see your Health Score: one number for how healthy your portfolio's risk looks, and what to look at first. You can change everything later, and nothing is ever traded."
            : "Add your tickers and shares, or import a broker CSV — you'll get a Health Score the moment you save."}
        </p>
      </header>

      <Card>
        <CardHeader>
          <CardTitle>{firstRun ? "What do you own?" : "Holdings"}</CardTitle>
          <CardDescription>
            You can add or edit holdings any time after creation.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <HistoryNotSaved state={historySave} />
          {anonRows && (
            <p className="mb-3 rounded-md border border-primary/30 bg-primary/5 px-3 py-2 text-xs text-muted-foreground">
              Prefilled from your no-signup risk check — review and press Create to
              save it (nothing is stored until you do).
            </p>
          )}
          <PortfolioForm
            key={anonRows ? "anon-prefill" : "blank"}
            initial={{
              name: firstRun ? "My portfolio" : "",
              rows: anonRows ?? BLANK_ROWS,
              margin_loan: "0",
              contributed_capital: "0",
              cash_balance: "0",
              is_default: anonRows !== null,
            }}
            emphasizeCsv={!anonRows}
            guided={firstRun}
            submitLabel="Create portfolio"
            busy={mutation.isPending || historySave.saving || historySave.unsaved !== null}
            errorMessage={serverError}
            // A first-time user has no list to go back to (an empty one sends
            // them straight back here), so they go home instead.
            onCancel={() => router.push(firstRun ? "/" : "/portfolios")}
            onSubmit={async (values, history) => {
              setServerError(null);
              try {
                const created = valuesToCreateInput(values);
                const row = await mutation.mutateAsync(created);
                track("portfolio_created", {
                  // Coarse band, not the exact count (a `holdings` key would be
                  // dropped by the deny-list) — see analytics-funnel.md.
                  holdings_band: holdingsBand(Object.keys(created.holdings).length),
                });
                track("journey_step_completed", { step: "portfolio" }); // stage enum only
                clearAnonHoldings(); // the handoff is complete
                // Navigate from the AUTHORITATIVE create response, never the
                // submitted form. The backend makes a user's FIRST portfolio
                // the active one, so it comes back is_default:true → straight
                // to its score. An extra non-default book must not land there,
                // because the Overview scores the OTHER, active book; send the
                // user to the list where the new one is visible.
                if (row.is_default) {
                  // It is the active book now: drop anything computed for the
                  // previous one so its score cannot show under this name.
                  await applyPortfolioSwitch(queryClient, userId);
                }
                // The portfolio exists now. Save the opted-in transactions
                // before leaving; if that fails we stay and say so.
                await historySave.saveThen(row.id, history, () =>
                  router.replace(
                    row.is_default ? "/analyze?view=overview" : "/portfolios",
                  ),
                );
              } catch (err) {
                setServerError(
                  err instanceof ApiError
                    ? err.message
                    : err instanceof Error
                      ? err.message
                      : "Create failed.",
                );
              }
            }}
          />
        </CardContent>
      </Card>
    </div>
  );
}
