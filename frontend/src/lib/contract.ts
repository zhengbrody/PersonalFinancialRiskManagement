/**
 * Compile-time contract alignment.
 *
 * Responses are now typed in OpenAPI (backend routes use
 * `response_model=Envelope[X]`), so the generated `api-types.ts` is the
 * authoritative contract. The hand-written zod schemas in `schemas.ts` stay as
 * the RUNTIME guard; these type-level assertions pin them to the generated
 * contract so a backend type change (e.g. `overall_score` → string) fails `tsc`
 * here until the zod schema follows. The CI regen-diff gate catches undocumented
 * BACKEND drift; this catches FRONTEND (zod) drift. Extend as more schemas
 * migrate onto the generated types.
 */

import type { components } from "./api-types";
import type {
  AccountComparison,
  AccountOverview,
  AccountPlanReview,
  AccountValueHistory,
  SavedAccountPlan,
} from "./account-schemas";
import type { ScoreResponse } from "./schemas";

// A mismatch is `false`, not `never`: `never` satisfies every constraint, so
// `Assert<never>` would compile and check nothing.
type Eq<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
type Assert<T extends true> = T;

type ApiScoreResponse = components["schemas"]["ScoreResponse"];

// Load-bearing scalars must match the generated contract exactly.
export type ScoreOverallAligned = Assert<
  Eq<ScoreResponse["overall_score"], ApiScoreResponse["overall_score"]>
>;
export type ScoreVersionAligned = Assert<
  Eq<
    NonNullable<ScoreResponse["score_version"]>,
    NonNullable<ApiScoreResponse["score_version"]>
  >
>;
export type RiskPreferenceAligned = Assert<
  Eq<ScoreResponse["risk_preference"], ApiScoreResponse["risk_preference"]>
>;

// The account pages read these whole, so every field the pages use must be one
// the server really sends, with a type the page can handle.
// OpenAPI marks a field with a default as optional; the server always sends it.
type Sent<T> = T extends (infer U)[]
  ? Sent<U>[]
  : T extends object
    ? { [K in keyof T]-?: Sent<T[K]> }
    : T;
type Reads<Page, Api> = [Sent<Api>] extends [Page] ? true : false;
type Api = components["schemas"];
export type AccountOverviewAligned = Assert<Reads<AccountOverview, Api["AccountOverview"]>>;
export type AccountHistoryAligned = Assert<Reads<AccountValueHistory, Api["AccountValueHistory"]>>;
export type AccountComparisonAligned = Assert<Reads<AccountComparison, Api["AccountComparison"]>>;
export type SavedAccountPlanAligned = Assert<Reads<SavedAccountPlan, Api["SavedAccountPlan"]>>;
export type AccountPlanReviewAligned = Assert<Reads<AccountPlanReview, Api["AccountPlanReview"]>>;
