"use client";

/**
 * Holdings: what the active portfolio holds, row by row, then every portfolio
 * with its edit, export and delete actions.
 *
 * Signed-out visitors are sent to /login in the browser, so the page needs no
 * server round trip to render.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { AccountHeadline, HeadlineSkeleton } from "@/components/account/account-headline";
import { HoldingRows } from "@/components/account/holding-rows";
import { LoadProblem } from "@/components/account/load-problem";
import { useResyncOnChange } from "@/components/account/use-resync-on-change";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { useAccountOverview } from "@/lib/account-queries";
import { useAmounts, useScenario } from "@/lib/account-session";
import { activePortfolio } from "@/lib/active-portfolio";
import { useAuth } from "@/lib/auth-context";
import { authHref } from "@/lib/auth-redirect";
import { usePortfolioContext } from "@/lib/portfolio-context";
import { exportPortfolio } from "@/lib/portfolio-export";
import { type PortfolioRow, useDeletePortfolio, useMyPortfolios } from "@/lib/queries";

export default function PortfoliosPage() {
  const router = useRouter();
  const { user, loading: authLoading, configured } = useAuth();
  const query = useMyPortfolios();
  const books = query.data?.portfolios;

  useEffect(() => {
    if (configured && !authLoading && !user) router.replace(authHref("/login", "/portfolios"));
  }, [user, authLoading, configured, router]);

  // No portfolio yet: go straight to adding one.
  const isEmpty = books?.length === 0;
  useEffect(() => {
    if (isEmpty) router.replace("/portfolios/new");
  }, [isEmpty, router]);

  if (!configured) return <PreviewBuildNotice />;
  if (authLoading || !user) return <PageSkeleton />;

  const active = activePortfolio(books);
  return (
    <div className="max-w-4xl space-y-5">
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
        <h1 className="text-2xl font-semibold tracking-tight">Holdings</h1>
        <Link
          href="/portfolios/new"
          className="-mr-3 inline-flex min-h-11 items-center px-3 text-[0.9375rem] font-semibold text-primary hover:underline"
        >
          New portfolio
        </Link>
      </header>

      {query.isLoading && <HeadlineSkeleton />}
      {query.isError && !books && (
        <LoadProblem
          text="We could not load your portfolios."
          busy={query.isFetching}
          onRetry={() => void query.refetch()}
        />
      )}

      {active && Object.keys(active.holdings ?? {}).length > 0 && (
        // A different book starts from scratch: no open rows carry over.
        <ActiveHoldings key={active.id} portfolioId={active.id} />
      )}
      {active && Object.keys(active.holdings ?? {}).length === 0 && (
        <section>
          <h2 className="text-lg font-semibold">This portfolio has no holdings yet</h2>
          <p className="mt-1 text-[0.9375rem] text-muted-foreground">
            Bring in a file from your broker or type them in.
          </p>
          <Link href={`/portfolios/${active.id}/edit`} className="workspace-primary mt-4">
            Add holdings
          </Link>
        </section>
      )}

      {books && books.length > 0 && (
        <section aria-labelledby="all-portfolios" className="pt-6">
          <h2 id="all-portfolios" className="text-lg font-semibold">
            Your portfolios
          </h2>
          <ul className="mt-2 divide-y divide-border border-y border-border">
            {books.map((p) => (
              <PortfolioItem key={p.id} portfolio={p} active={p.id === active?.id} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function ActiveHoldings({ portfolioId }: { portfolioId: string }) {
  const { shockPct } = useScenario(portfolioId);
  const overview = useAccountOverview(portfolioId);
  const scenario = useAccountOverview(portfolioId, shockPct);
  useResyncOnChange(overview.error);

  if (overview.isError && !overview.data) {
    return (
      <LoadProblem
        text="We could not load the prices of your holdings."
        busy={overview.isFetching}
        onRetry={() => void overview.refetch()}
      />
    );
  }
  if (!overview.data) {
    return (
      <div className="space-y-6">
        <HeadlineSkeleton />
        <Skeleton className="h-64 w-full" />
      </div>
    );
  }
  return (
    <div className="space-y-6">
      <AccountHeadline
        overview={overview.data}
        rechecking={overview.isFetching}
        onRecheck={() => void overview.refetch()}
      />
      <HoldingRows
        overview={overview.data}
        scenario={scenario.data}
        scenarioFailed={scenario.isError}
      />
      <Link
        href={`/portfolios/${portfolioId}/edit`}
        className="inline-flex min-h-11 items-center text-[0.9375rem] font-semibold text-primary hover:underline"
      >
        Edit or import holdings
      </Link>
    </div>
  );
}

function PortfolioItem({ portfolio, active }: { portfolio: PortfolioRow; active: boolean }) {
  const { usd } = useAmounts();
  const { switchPortfolio, switchingId } = usePortfolioContext();
  const deletion = useDeletePortfolio();
  const [confirming, setConfirming] = useState(false);
  const count = Object.keys(portfolio.holdings ?? {}).length;

  return (
    <li className="py-4">
      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-1">
        <div className="min-w-0">
          <h3 className="break-words text-[0.9375rem] font-medium">{portfolio.name}</h3>
          <p className="text-[0.8125rem] text-muted-foreground">
            {active ? "Active · " : ""}
            {count === 0 ? "No holdings yet" : `${count} holding${count === 1 ? "" : "s"}`}
            {` · Cash ${usd(portfolio.cash_balance)} · Loan ${usd(portfolio.margin_loan)} · Paid in ${usd(portfolio.contributed_capital)}`}
          </p>
        </div>
        {!active && (
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={Boolean(switchingId)}
            onClick={() => void switchPortfolio(portfolio.id)}
            aria-label={`Switch to ${portfolio.name}`}
          >
            {switchingId === portfolio.id ? "Switching…" : "Switch to this"}
          </Button>
        )}
      </div>

      {confirming ? (
        <div className="mt-3 border-l-2 border-destructive pl-4">
          <p className="break-words text-sm">
            Delete <span className="font-medium">{portfolio.name}</span>? Its holdings and history
            will be lost.
          </p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button
              type="button"
              variant="destructive"
              onClick={() => deletion.mutate(portfolio.id, { onSuccess: () => setConfirming(false) })}
              disabled={deletion.isPending}
            >
              {deletion.isPending ? "Deleting…" : "Delete forever"}
            </Button>
            <Button
              type="button"
              variant="outline"
              onClick={() => setConfirming(false)}
              disabled={deletion.isPending}
            >
              Cancel
            </Button>
          </div>
          {deletion.isError && (
            <p role="alert" className="mt-2 text-sm text-destructive">
              {(deletion.error as Error)?.message ?? "Delete failed."}
            </p>
          )}
        </div>
      ) : (
        <div className="-ml-3 mt-1 flex flex-wrap items-start">
          <ItemLink href={`/portfolios/${portfolio.id}/edit`} label={`Edit ${portfolio.name}`}>
            Edit
          </ItemLink>
          <details className="min-w-0">
            <summary className="flex min-h-11 cursor-pointer items-center px-3 text-sm font-medium text-muted-foreground hover:text-foreground">
              More actions{" "}
              <span aria-hidden="true" className="ml-1.5">
                ▾
              </span>
            </summary>
            <div className="flex flex-wrap items-center">
              <ItemLink
                href={`/portfolios/${portfolio.id}/risk`}
                label={`Risk report for ${portfolio.name}`}
              >
                Risk report
              </ItemLink>
              {(["csv", "json"] as const).map((format) => (
                <Button
                  key={format}
                  type="button"
                  variant="ghost"
                  className="px-3"
                  onClick={() => exportPortfolio(portfolio, format)}
                  aria-label={`Export ${portfolio.name} as ${format.toUpperCase()}`}
                >
                  Export {format.toUpperCase()}
                </Button>
              ))}
              <Button
                type="button"
                variant="ghost"
                className="px-3 text-destructive"
                onClick={() => setConfirming(true)}
                aria-label={`Delete ${portfolio.name}`}
              >
                Delete
              </Button>
            </div>
          </details>
        </div>
      )}
    </li>
  );
}

function ItemLink({
  href,
  label,
  children,
}: {
  href: string;
  label: string;
  children: React.ReactNode;
}) {
  return (
    <Link
      href={href}
      aria-label={label}
      className="inline-flex min-h-11 items-center px-3 text-sm font-medium hover:underline"
    >
      {children}
    </Link>
  );
}

function PreviewBuildNotice() {
  return (
    <section className="max-w-xl">
      <h1 className="text-2xl font-semibold tracking-tight">
        Sign-in isn&apos;t available on this build
      </h1>
      <p className="mt-2 text-[0.9375rem] text-muted-foreground">
        Accounts aren&apos;t available on this preview build. You can still try the public demo.
      </p>
      <Link href="/score" className="workspace-primary mt-4">
        Try the public /score demo
      </Link>
    </section>
  );
}

function PageSkeleton() {
  return (
    <div className="max-w-4xl space-y-6">
      <Skeleton className="h-8 w-48" />
      <HeadlineSkeleton />
      <Skeleton className="h-64 w-full" />
    </div>
  );
}
