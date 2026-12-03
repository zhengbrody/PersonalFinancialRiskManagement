"use client";

/**
 * `/quant` — the older home of the quant tools. Every tool here now also lives
 * in the Analyze workspace (stress tools in Stress Test, backtest and
 * attribution in History) and the regime read is on Markets; this page keeps
 * working for existing links until it redirects.
 *
 * Auth: skeleton while Supabase probes, redirect to /login when signed out.
 */

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { BacktestPanel } from "@/components/backtest-panel";
import { QuantAttribution } from "@/components/quant-attribution";
import { QuantRegime } from "@/components/quant-regime";
import { FactorStressLab } from "@/components/factor-stress-lab";
import { CrisisReplayPanel } from "@/components/crisis-replay";
import { StressValidationPanel } from "@/components/stress-validation";
import { track } from "@/lib/analytics";
import { useAuth } from "@/lib/auth-context";
import { authHref } from "@/lib/auth-redirect";

const QUANT_TABS = [
  { value: "stress", label: "Stress Lab" },
  { value: "replay", label: "Crisis replay" },
  { value: "validation", label: "Model accuracy" },
  { value: "backtest", label: "Backtest" },
  { value: "attribution", label: "Attribution" },
  { value: "regime", label: "Regime" },
];

export default function QuantPage() {
  const router = useRouter();
  const { user, loading: authLoading, configured } = useAuth();
  const [tab, setTab] = useState(QUANT_TABS[0].value);

  useEffect(() => {
    if (!configured) return;
    if (!authLoading && !user) {
      router.replace(authHref("/login", "/quant"));
    }
  }, [user, authLoading, configured, router]);

  if (!configured) {
    return <PreviewBuildNotice />;
  }

  if (authLoading || !user) {
    return <PageSkeleton />;
  }

  return (
    <div className="mx-auto flex max-w-5xl flex-col gap-6">
      <header className="space-y-1">
        <h1 className="text-3xl font-semibold tracking-tight">Quant Lab</h1>
        <a
          href="/analyze?view=stress"
          className="text-xs font-medium text-primary hover:underline"
        >
          These tools are now in the Analyze workspace →
        </a>
        <p className="text-sm text-muted-foreground">
          Stress your portfolio across seven market factors, backtest it, see where
          your return came from, and read the market&apos;s regime.
        </p>
      </header>

      <Tabs
        items={QUANT_TABS}
        value={tab}
        onValueChange={(v) => {
          setTab(v);
          track("quant_tab_changed", { tab: v });
        }}
      />

      {tab === "stress" && <FactorStressLab />}
      {tab === "replay" && <CrisisReplayPanel />}
      {tab === "validation" && <StressValidationPanel />}
      {tab === "backtest" && <BacktestPanel />}
      {tab === "attribution" && <QuantAttribution />}
      {tab === "regime" && <QuantRegime />}
    </div>
  );
}

function PreviewBuildNotice() {
  return (
    <Card className="mx-auto max-w-2xl">
      <CardHeader>
        <CardTitle>Sign in to run a backtest</CardTitle>
        <CardDescription>
          Backtesting runs on your saved portfolio.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 text-sm">
        {/* Dev-only: this build lacks the NEXT_PUBLIC_SUPABASE_* env vars.
            Real deployments always set them, so end users never see this. */}
        <p className="text-muted-foreground">
          Accounts aren&apos;t available on this preview build. You can still try
          the public demo below.
        </p>
        <Link href="/score">
          <Button variant="outline">Try the public /score demo</Button>
        </Link>
      </CardContent>
    </Card>
  );
}

function PageSkeleton() {
  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <Skeleton className="h-8 w-40" />
      <Skeleton className="h-28 w-full" />
      <Skeleton className="h-64 w-full" />
    </div>
  );
}
