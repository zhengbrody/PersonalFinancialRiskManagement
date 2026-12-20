"use client";

/**
 * Headlines, press releases and filings about one company, each with its source.
 */

import { Skeleton } from "@/components/ui/skeleton";
import {
  useTickerNews,
  type UnifiedNewsItem,
  type TickerNews as TickerNewsData,
} from "@/lib/queries";

const TYPE_LABEL: Record<string, string> = {
  news: "News",
  press_release: "Press release",
  earnings_transcript: "Transcript",
  filing: "Filing",
  macro: "Economy",
};

export function TickerNews({
  ticker,
  data,
}: {
  ticker: string | null;
  data?: TickerNewsData;
}) {
  const news = useTickerNews(data ? null : ticker);
  if (!ticker && !data) return null;
  if (!data && news.isPending) return <Skeleton className="h-16" />;
  const items = (data ?? news.data)?.items;
  if (!items) {
    return <p className="text-sm text-muted-foreground">News could not be loaded. Try again later.</p>;
  }
  if (items.length === 0) {
    return <p className="text-sm text-muted-foreground">No news or filings were found.</p>;
  }
  return (
    <ul className="divide-y divide-border">
      {items.map((item, i) => (
        <li key={item.url ?? i}>
          <NewsRow item={item} />
        </li>
      ))}
    </ul>
  );
}

function NewsRow({ item }: { item: UnifiedNewsItem }) {
  const about = [
    TYPE_LABEL[item.type] ?? "News",
    item.source_label,
    item.site !== item.source_label ? item.site : null,
    item.published?.slice(0, 10),
  ];
  const body = (
    <>
      <span className="block break-words text-sm">{item.title}</span>
      <span className="block text-xs text-muted-foreground">{about.filter(Boolean).join(" · ")}</span>
    </>
  );
  return item.url ? (
    <a
      href={item.url}
      target="_blank"
      rel="noopener noreferrer"
      className="block min-h-11 py-2.5 hover:text-primary"
    >
      {body}
    </a>
  ) : (
    <div className="py-2.5">{body}</div>
  );
}
