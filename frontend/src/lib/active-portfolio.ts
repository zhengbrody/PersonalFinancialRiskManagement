/** The book every analysis is about: the default one, else the first listed. */
export function activePortfolio<T extends { is_default: boolean }>(
  books: T[] | null | undefined,
): T | null {
  return books?.find((b) => b.is_default) ?? books?.[0] ?? null;
}
