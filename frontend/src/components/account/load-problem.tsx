import { Button } from "@/components/ui/button";

/** One thing failed to load: say which, and retry it where it is. */
export function LoadProblem({
  text,
  onRetry,
  retryLabel = "Try again",
  busy = false,
}: {
  text: string;
  onRetry: () => void;
  retryLabel?: string;
  busy?: boolean;
}) {
  return (
    <div
      role="status"
      className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b border-border py-2 text-sm"
    >
      <p className="min-w-0 text-muted-foreground">{text}</p>
      <Button
        type="button"
        variant="ghost"
        className="-mx-3 min-h-11 px-3 text-primary"
        disabled={busy}
        onClick={onRetry}
      >
        {busy ? "Trying…" : retryLabel}
      </Button>
    </div>
  );
}
