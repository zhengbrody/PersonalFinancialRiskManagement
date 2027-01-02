"""Runtime configuration for the FastAPI service.

All settings come from environment variables, read under their plain
names. Service-specific secrets (``ANTHROPIC_API_KEY``,
``STRIPE_SECRET_KEY``, ``SUPABASE_*``, ...) keep the names their
providers document, and the app's own knobs use a ``MINDMARKET_``
prefix (``MINDMARKET_ENV``, ``MINDMARKET_LLM_PROVIDER``,
``MINDMARKET_ALLOWED_ORIGINS``, ...). There is no
``MINDMARKET_BACKEND_`` namespace — an earlier version of this
docstring claimed one, but nothing ever read such a variable.

Design notes
------------
- We deliberately do NOT depend on ``pydantic-settings`` here so the
  backend remains importable with just ``pydantic>=2`` already in
  ``requirements.txt``. This file is therefore a hand-rolled settings
  object rather than a framework one; it has grown with the service
  and now covers the whole backend surface (auth, providers, LLM,
  billing, feature flags, signing secrets).
- ``allowed_origins`` is environment-aware:
    * dev / test  → http://localhost:3000 (Next.js default port)
    * production  → strict allow-list from ``MINDMARKET_ALLOWED_ORIGINS``
      (comma-separated). No wildcard ever.
- Reading secrets is lazy: a missing optional secret produces ``None``
  rather than raising at import time, so importing this file in tests
  doesn't require any env at all.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Literal

Environment = Literal["dev", "staging", "production"]
LLMProvider = Literal["deepseek", "anthropic"]


def _env_str(key: str, default: str = "") -> str:
    """Read an environment variable, returning ``default`` when unset
    or whitespace-only."""
    val = os.environ.get(key)
    return val.strip() if isinstance(val, str) and val.strip() else default


def _env_float(key: str, default: float = 0.0) -> float:
    """Read an env var as a float, returning ``default`` when unset or invalid."""
    raw = _env_str(key)
    try:
        return float(raw) if raw else default
    except ValueError:
        return default


def _env_csv(key: str) -> list[str]:
    """Read a comma-separated env var as a clean list."""
    raw = _env_str(key)
    if not raw:
        return []
    return [item.strip() for item in raw.split(",") if item.strip()]


def _detect_environment() -> Environment:
    """Default to ``dev`` so a forgotten env var doesn't accidentally
    expose production CORS rules on a laptop run."""
    env = _env_str("MINDMARKET_ENV", "dev").lower()
    if env in ("prod", "production"):
        return "production"
    if env in ("stage", "staging"):
        return "staging"
    return "dev"


def _detect_llm_provider() -> LLMProvider:
    """Default to DeepSeek while Claude/Anthropic quota is constrained.

    Operators can temporarily restore Claude with
    ``MINDMARKET_LLM_PROVIDER=anthropic`` without a code change.
    """
    provider = _env_str("MINDMARKET_LLM_PROVIDER", "deepseek").lower()
    if provider in ("anthropic", "claude"):
        return "anthropic"
    return "deepseek"


@dataclass(frozen=True)
class Settings:
    """Immutable settings snapshot. Read once at app startup."""

    environment: Environment = field(default_factory=_detect_environment)

    # ── Public (no-signup) portfolio risk check ─────────────────────
    # FEATURE-FLAGGED, DEFAULT OFF. Serving anonymous, arbitrary-ticker
    # analysis amplifies unofficial-market-data usage and shares the box's
    # egress IP with the core product (abuse → throttling hurts signed-in
    # features). Enable only after an explicit data-licensing decision:
    # PUBLIC_RISK_CHECK_ENABLED=true on the backend env.
    public_risk_check_enabled: bool = field(
        default_factory=lambda: _env_str("PUBLIC_RISK_CHECK_ENABLED", "false").lower() == "true"
    )
    async_analysis_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_ASYNC_ANALYSIS_ENABLED", "false").lower()
        == "true"
    )
    funding_scenarios_save_enabled: bool = field(
        default_factory=lambda: _env_str(
            "MINDMARKET_FUNDING_SCENARIOS_SAVE_ENABLED", "false"
        ).lower()
        == "true"
    )
    funding_scenarios_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_FUNDING_SCENARIOS_ENABLED", "false").lower()
        == "true"
    )
    cash_secured_put_save_enabled: bool = field(
        default_factory=lambda: _env_str(
            "MINDMARKET_CASH_SECURED_PUT_SAVE_ENABLED", "false"
        ).lower()
        == "true"
    )
    cash_secured_put_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_CASH_SECURED_PUT_ENABLED", "false").lower()
        == "true"
    )
    decision_support_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_DECISION_SUPPORT_ENABLED", "false").lower()
        == "true"
    )
    # Research experiment (docs/jev-intent-experiment.md): an optional
    # TypeSafe "Jev" intent classifier, used ONLY for shadow comparison
    # against the deterministic router. Off by default; the key is read
    # here and nowhere else.
    jev_intent_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_JEV_INTENT_ENABLED", "false").lower() == "true"
    )
    typesafe_api_key: str = field(default_factory=lambda: _env_str("TYPESAFE_API_KEY"), repr=False)
    # Durable foreground checks require migration 0014 and an independent key.
    # Off by default: preparing code never provisions production storage.
    copilot_runs_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_COPILOT_RUNS_ENABLED", "false").lower()
        == "true"
    )
    risk_run_signing_secret: str = field(
        default_factory=lambda: _env_str("MINDMARKET_RISK_RUN_SIGNING_SECRET"), repr=False
    )
    # Portable calculation receipts; no DB writes. Enable separately after key review.
    copilot_comparison_replay_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_COMPARISON_REPLAY_ENABLED", "false").lower()
        == "true"
    )
    # Requires migration 0015 AND replay signing; never enabled implicitly.
    copilot_comparison_save_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_COMPARISON_SAVE_ENABLED", "false").lower()
        == "true"
    )
    # Cross-device saved-plan history + versioned metric review. Read-only over
    # existing evidence (no migration); each plan kind still needs its own
    # save flag for its evidence to authenticate. Off by default.
    plan_history_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_PLAN_HISTORY_ENABLED", "false").lower()
        == "true"
    )
    # Checks a loss limit the user asked us to watch after each new common
    # close. Requires migration 0024. Off: nothing runs and the page says so.
    risk_monitor_enabled: bool = field(
        default_factory=lambda: _env_str("MINDMARKET_RISK_MONITOR_ENABLED", "false").lower()
        == "true"
    )
    # Shared secret of whoever schedules the checks. Blank: the trigger is closed.
    risk_monitor_cron_token: str = field(
        default_factory=lambda: _env_str("RISK_MONITOR_CRON_TOKEN"), repr=False
    )
    # Trust the CF-Connecting-IP header for rate-limit identity. ONLY safe
    # when the deployment guarantees Cloudflare-only ingress (our prod SG
    # admits only Cloudflare ranges); anywhere else the header is
    # client-forgeable and must be ignored.
    trust_cf_connecting_ip: bool = field(
        default_factory=lambda: _env_str("TRUST_CF_CONNECTING_IP", "false").lower() == "true"
    )

    # Application identity (surfaced in /health, response meta).
    app_name: str = "mindmarket-backend"
    app_version: str = "0.1.0"

    # CORS allow-list. Dev/test default to localhost:3000 (Next.js dev
    # server). Production reads from env — never wildcard.
    _dev_origins: tuple[str, ...] = (
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    )

    # Supabase. URL is public (used by the frontend too); the JWT
    # secret is server-side only and used to verify incoming tokens.
    supabase_url: str = field(default_factory=lambda: _env_str("SUPABASE_URL"))
    supabase_jwt_secret: str = field(default_factory=lambda: _env_str("SUPABASE_JWT_SECRET"))

    # Optional: anon key is required only by the frontend in Phase 2.
    # We surface it here so the same Settings object is reusable.
    supabase_anon_key: str = field(default_factory=lambda: _env_str("SUPABASE_ANON_KEY"))

    # HMAC key for stateless, privacy-preserving risk-card share tokens. This
    # must be independent from Supabase/JWT credentials and at least 32 bytes;
    # the share service fails closed when it is absent or too short.
    share_signing_secret: str = field(
        default_factory=lambda: _env_str("MINDMARKET_SHARE_SIGNING_SECRET")
    )

    # AI provider for Copilot / AI-backed explanations. DeepSeek is the default
    # because Anthropic quota can be exhausted independently of beta demand.
    llm_provider: LLMProvider = field(default_factory=_detect_llm_provider)

    # Provider API keys. Optional by design: when the selected provider key is
    # blank, the app degrades to deterministic templates instead of 500ing.
    deepseek_api_key: str = field(default_factory=lambda: _env_str("DEEPSEEK_API_KEY"))
    deepseek_base_url: str = field(
        default_factory=lambda: _env_str("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
    )
    # DeepSeek renames its fast model on its own schedule: deepseek-chat ->
    # deepseek-v4-flash -> deepseek-flash (2026-12-14). Each old name keeps
    # answering as an alias for a while and then stops, so the default follows
    # the listed name (services/llm_readiness.py reports the drift). Checked on
    # this app's real prompts at their real max_tokens before each switch. The
    # default must have an entry in libs/billing/costs.py.
    deepseek_model: str = field(
        default_factory=lambda: _env_str("DEEPSEEK_MODEL", "deepseek-flash")
    )
    # v4 models emit reasoning tokens that COUNT AGAINST max_tokens — with
    # reasoning on, risk_explain truncated at its 900-token budget and returned
    # unparseable JSON, silently degrading that surface to its template. This
    # app's LLM only rephrases a deterministic skeleton, so reasoning is pure
    # cost + latency here. Env-overridable ("low"/"minimal"/"" to send nothing)
    # so it can be tuned without a deploy.
    deepseek_reasoning_effort: str = field(
        default_factory=lambda: _env_str("DEEPSEEK_REASONING_EFFORT", "none")
    )

    anthropic_api_key: str = field(default_factory=lambda: _env_str("ANTHROPIC_API_KEY"))

    # ── Weekly risk digest email (Resend) ───────────────────────────────
    # All optional: blank key → the digest run reports "skipped" and sends
    # nothing. DIGEST_FROM must be a Resend-verified sender; the default
    # onboarding@resend.dev only delivers to the Resend account owner (good
    # for testing before the domain is verified). DIGEST_CRON_TOKEN gates the
    # POST /digest/run endpoint (shared secret with the GitHub cron).
    resend_api_key: str = field(default_factory=lambda: _env_str("RESEND_API_KEY"))
    digest_cron_token: str = field(default_factory=lambda: _env_str("DIGEST_CRON_TOKEN"))
    digest_from: str = field(
        default_factory=lambda: _env_str("DIGEST_FROM", "MindMarket <onboarding@resend.dev>")
    )
    digest_site_url: str = field(
        default_factory=lambda: _env_str("DIGEST_SITE_URL", "https://mindmarket.app")
    )

    # ── API-balance tracking (owner /admin "API balance" card) ──────────
    # DeepSeek exposes a real balance API (`/user/balance`); Anthropic does NOT,
    # so the owner records the Claude credit they topped up here and we count
    # down our tracked Claude spend from `*_SINCE`. Update TOPUP (+ SINCE) after
    # each Anthropic top-up. All optional → the card degrades to "not configured".
    anthropic_topup_usd: float = field(default_factory=lambda: _env_float("ANTHROPIC_TOPUP_USD"))
    anthropic_topup_since: str = field(
        default_factory=lambda: _env_str("ANTHROPIC_TOPUP_SINCE")
    )  # ISO date; blank → start of current month
    deepseek_balance_url: str = field(
        default_factory=lambda: _env_str(
            "DEEPSEEK_BALANCE_URL", "https://api.deepseek.com/user/balance"
        )
    )
    # DeepSeek's API gives the live remaining but not the original top-up, so its
    # low-balance alert is an ABSOLUTE floor in the account currency (CNY/USD):
    # warn when remaining < floor, critical when < 40% of it.
    deepseek_low_balance: float = field(
        default_factory=lambda: _env_float("DEEPSEEK_LOW_BALANCE", 5.0)
    )
    # Claude has a known top-up (the owner set it), so its alert is a fraction of
    # that top-up.
    anthropic_warn_pct: float = field(
        default_factory=lambda: _env_float("ANTHROPIC_WARN_PCT", 0.20)
    )
    anthropic_critical_pct: float = field(
        default_factory=lambda: _env_float("ANTHROPIC_CRITICAL_PCT", 0.08)
    )

    # /api/v1/ml/health `freshness`: the served regime model is reported STALE
    # once it is older than this many days. Independent of the drift verdict
    # (a stale model can be drift-healthy, and vice versa). Weekly retrains +
    # one human review/merge/deploy cycle fit comfortably inside 21 days.
    ml_model_stale_days: float = field(
        default_factory=lambda: _env_float("MINDMARKET_ML_STALE_DAYS", 21.0)
    )

    # FMP (Financial Modeling Prep) key for the equity dossier fetch. Optional:
    # when blank the dossier still builds from the free (yfinance) legs and FMP
    # premium fields are simply null — Ticker Research degrades, never 500s.
    # See libs/analysis/equity_research.build_company_dossier.
    fmp_api_key: str = field(default_factory=lambda: _env_str("FMP_API_KEY"))

    # FRED API key (free, from fred.stlouisfed.org). Optional: FRED's keyless
    # public CSV download answers our server with 403, so with a key the macro
    # series come from the official FRED API instead. Blank → the CSV attempt,
    # and the 10-year yield + 10Y−2Y spread can still come from the U.S.
    # Treasury (services/macro_data.py). Never logged or returned.
    fred_api_key: str = field(default_factory=lambda: _env_str("FRED_API_KEY"))

    # Optional Redis URL for the shared JSON cache (services/cache.py). When
    # blank — or when the `redis` package isn't installed / the server is
    # unreachable — the cache transparently falls back to an in-process TTL+LRU
    # store. So this is purely an upgrade: set it to share cache across workers.
    redis_url: str = field(default_factory=lambda: _env_str("REDIS_URL"))

    # Sentry DSN for backend error tracking. The DSN is a write-only ingest
    # endpoint (not a secret), so we bake the project default and allow an env
    # override. Init is gated to production in app/main.py.
    sentry_dsn: str = field(
        default_factory=lambda: _env_str(
            "SENTRY_DSN",
            "https://be2e3fb7de7215080f092d86a884d8ec@o4511493492178944.ingest.us.sentry.io/4511494042550272",
        )
    )

    @property
    def allowed_origins(self) -> list[str]:
        """Environment-aware CORS allow-list. Never returns ``["*"]``
        in production; an empty list is acceptable and produces 403
        for cross-origin requests."""
        if self.environment == "production":
            explicit = _env_csv("MINDMARKET_ALLOWED_ORIGINS")
            return explicit
        # Dev / staging: extend the prod list with the local Next.js
        # default. Staging environments can still override the env var
        # to lock down further.
        explicit = _env_csv("MINDMARKET_ALLOWED_ORIGINS")
        if explicit:
            return explicit
        return list(self._dev_origins)


_cached: Settings | None = None


def get_settings() -> Settings:
    """Module-level cache so the dataclass is built once per process.

    The cache is module-state, not a Settings class attribute, so a
    test can monkeypatch ``get_settings`` to return a different
    instance for a single test without touching the import order.
    """
    global _cached
    if _cached is None:
        _cached = Settings()
    return _cached


def reset_settings_cache() -> None:
    """Test-only escape hatch: drop the cached Settings so the next
    ``get_settings()`` call re-reads the environment. Safe to call
    in production but pointless there."""
    global _cached
    _cached = None
