"use client";

/**
 * The full research report as one printable page. It is built when this mounts,
 * so keep it inside a section that opens on request.
 */

import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import { day } from "@/lib/account-format";
import { useAnalystReport } from "@/lib/queries";

export function AnalystReportView({ ticker }: { ticker: string }) {
  const q = useAnalystReport(ticker);
  if (q.isLoading) return <Skeleton className="h-24 w-full" />;
  if (q.isError || !q.data) {
    return (
      <p className="text-sm text-muted-foreground">
        The report could not be built. Try again in a moment.
      </p>
    );
  }
  const r = q.data.report;
  const parts = r.sections.filter((s) => s.included).map((s) => s.title);

  function open(download: boolean) {
    const url = URL.createObjectURL(new Blob([r.html], { type: "text/html" }));
    if (download) {
      const a = document.createElement("a");
      a.href = url;
      a.download = `${r.ticker}-research-report.html`;
      a.click();
    } else {
      window.open(url, "_blank", "noopener");
    }
    // The new tab needs the address until it has loaded.
    setTimeout(() => URL.revokeObjectURL(url), 60_000);
  }

  return (
    <div className="space-y-3">
      <div>
        <p className="font-medium">{r.title}</p>
        <p className="text-sm text-muted-foreground">
          {r.as_of ? `Figures to ${day(r.as_of)}. ` : ""}
          {parts.join(", ")}.
        </p>
      </div>
      <div className="flex flex-wrap gap-2">
        <Button onClick={() => open(false)}>Open</Button>
        <Button variant="outline" onClick={() => open(true)}>
          Download
        </Button>
      </div>
    </div>
  );
}
