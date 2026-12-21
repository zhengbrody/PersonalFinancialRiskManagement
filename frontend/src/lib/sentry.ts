// Shared Sentry config for the client / server / edge runtimes so the DSN +
// enable-gate live in one place (the DSN is the public browser DSN; baking a
// default is fine, env-overridable via NEXT_PUBLIC_SENTRY_DSN).
export const SENTRY_DSN =
  process.env.NEXT_PUBLIC_SENTRY_DSN ||
  "https://c6ee4dd05a13fb3da4669a5a4db7ba08@o4511493492178944.ingest.us.sentry.io/4511494053560320";

// Errors-only, production-only — dev/test never emit.
export const SENTRY_ENABLED = process.env.NODE_ENV === "production";

// Events that are neither our bug nor fixable by us. Sentry matches these
// against the event message and the exception value; anchored with ^…$ so an
// ordinary error that merely mentions the text still reaches us.
export const SENTRY_IGNORE_ERRORS: RegExp[] = [
  // Microsoft Outlook / Defender SafeLinks scanners open links in an embedded
  // (CEFSharp) Chromium that rejects with this object. Sentry already drops
  // the `MethodName:simulateEvent` variant by default; this is the `update` one.
  /^Non-Error promise rejection captured with value: Object Not Found Matching Id:\d+, MethodName:update, ParamCount:4$/,
];
