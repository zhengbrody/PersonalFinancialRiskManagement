"use client";

import { useEffect } from "react";
import { ApiError } from "@/lib/api";
import { usePortfolioContext } from "@/lib/portfolio-context";

/** The server says another portfolio is active now (changed on another device):
 *  read the list again, which moves this page to that portfolio. */
export function useResyncOnChange(error: unknown) {
  const { reload } = usePortfolioContext();
  const changed = error instanceof ApiError && error.code === "portfolio_changed";
  useEffect(() => {
    if (changed) reload();
  }, [changed, reload]);
}
