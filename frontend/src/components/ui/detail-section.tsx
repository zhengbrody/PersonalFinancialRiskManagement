"use client";

import { useState, type ReactNode } from "react";

/**
 * A closed section that already says its main fact. The body mounts the first
 * time it is opened, so charts measure a visible box and requests wait until
 * someone wants them.
 */
export function DetailSection({
  title,
  fact,
  children,
}: {
  title: string;
  fact?: ReactNode;
  children: ReactNode;
}) {
  const [opened, setOpened] = useState(false);
  return (
    <details
      className="border-t border-border"
      onToggle={(e) => e.currentTarget.open && setOpened(true)}
    >
      <summary className="min-h-11 cursor-pointer py-3 text-[0.9375rem] font-medium">
        {title}
        {fact != null && (
          <>
            {" "}
            <span className="font-normal text-muted-foreground">{fact}</span>
          </>
        )}
      </summary>
      {opened && <div className="space-y-5 pb-5 pt-2">{children}</div>}
    </details>
  );
}
