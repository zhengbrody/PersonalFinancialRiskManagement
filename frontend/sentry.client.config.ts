// Browser-side Sentry init (loaded by withSentryConfig). Captures client JS
// errors / unhandled rejections. Errors-only (no perf, no replay) for now.
import * as Sentry from "@sentry/nextjs";
import { SENTRY_DSN, SENTRY_ENABLED, SENTRY_IGNORE_ERRORS } from "@/lib/sentry";
import { scrubSentryEvent } from "@/lib/sentry-scrub";

Sentry.init({
  dsn: SENTRY_DSN,
  enabled: SENTRY_ENABLED,
  sendDefaultPii: false,
  beforeSend: scrubSentryEvent,
  ignoreErrors: SENTRY_IGNORE_ERRORS,
  tracesSampleRate: 0,
  replaysSessionSampleRate: 0,
  replaysOnErrorSampleRate: 0,
});
