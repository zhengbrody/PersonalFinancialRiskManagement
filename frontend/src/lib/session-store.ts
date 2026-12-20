"use client";

import { useSyncExternalStore } from "react";

/** A value shared by every component on the page and kept for this tab only.
 *  Reads fall back to the default when storage is blocked or the value is bad. */
export function createSessionStore<T>(parse: (raw: unknown) => T | null, fallback: T) {
  const listeners = new Set<() => void>();
  const cache = new Map<string, { raw: string | null; value: T }>();

  function read(key: string): T {
    let raw: string | null = null;
    try {
      raw = window.sessionStorage.getItem(key);
    } catch {
      return cache.get(key)?.value ?? fallback;
    }
    const hit = cache.get(key);
    if (hit && hit.raw === raw) return hit.value;
    let value = fallback;
    try {
      if (raw != null) value = parse(JSON.parse(raw)) ?? fallback;
    } catch {
      /* unreadable: use the default */
    }
    cache.set(key, { raw, value });
    return value;
  }

  function write(key: string, value: T | null) {
    const raw = value == null ? null : JSON.stringify(value);
    cache.set(key, { raw, value: value ?? fallback });
    try {
      if (raw == null) window.sessionStorage.removeItem(key);
      else window.sessionStorage.setItem(key, raw);
    } catch {
      /* storage blocked: the cached value still serves this page */
    }
    listeners.forEach((notify) => notify());
  }

  function useStored(key: string): [T, (value: T | null) => void] {
    const value = useSyncExternalStore(
      (notify) => {
        listeners.add(notify);
        return () => listeners.delete(notify);
      },
      () => read(key),
      () => fallback,
    );
    return [value, (next) => write(key, next)];
  }

  return { useStored };
}
