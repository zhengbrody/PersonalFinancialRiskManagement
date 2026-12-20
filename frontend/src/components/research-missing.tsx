/** What one research section could not show. Renders nothing when it has it all. */
export function MissingData({ items }: { items: string[] }) {
  if (items.length === 0) return null;
  return (
    <div className="rounded-md bg-amber-500/10 px-3 py-2 text-sm">
      <p className="font-medium text-amber-700 dark:text-amber-300">What is missing here</p>
      <ul className="mt-1 space-y-0.5 text-muted-foreground">
        {items.map((text) => (
          <li key={text}>{text}</li>
        ))}
      </ul>
    </div>
  );
}

/** The server writes the sentence; an older answer only has the name. */
export function missingText(item: { dataset: string; text?: string | null }): string {
  return item.text ?? `${item.dataset.replace(/^subject\./, "").replace(/_/g, " ")}: not available`;
}
