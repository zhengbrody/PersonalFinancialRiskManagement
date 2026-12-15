/**
 * The only module allowed to import "zod". Everything else imports `z` from
 * here, so the configuration below has always run before a schema exists.
 *
 * `jitless` turns off Zod v4's JIT validator compiler, which builds validators
 * with `new Function(...)`. Zod decides whether it may do that by calling
 * `Function("")` once, and it does so when the first object schema is
 * CONSTRUCTED, not when it first parses. Our Content-Security-Policy has no
 * `'unsafe-eval'`: the call is refused, Zod catches that and falls back to the
 * interpreted path, and the browser reports a violation anyway.
 *
 * The first attempt set this flag from a side-effect module that "every early
 * parser" imported. Schemas are built at module load, so any module that
 * reached zod without passing through one of those importers ran the probe
 * first: 767 violation reports in two weeks. Import order cannot be the
 * guarantee. A single entry point is, and `zod.test.ts` keeps it single.
 *
 * Adding `'unsafe-eval'` to `script-src` instead was rejected: it re-permits
 * the injection class the policy exists to stop, to speed up validation that
 * is not on a hot path.
 */

import { z } from "zod";

z.config({ jitless: true });

export * from "zod";
