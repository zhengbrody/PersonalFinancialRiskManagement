"""FastAPI app instance for MindMarket.

Run locally::

    uvicorn backend.app.main:app --reload --port 8000

This file ONLY wires things up; every behaviour lives in a child
module (``core/`` for cross-cutting concerns, ``api/v1/`` for routes).
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
import threading
import time
from contextlib import asynccontextmanager, contextmanager

from fastapi import FastAPI, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware

from .api.v1 import (
    account,
    account_compare,
    account_overview,
    billing,
    copilot,
    copilot_compare,
    copilot_runs,
    data,
    digest,
    feedback,
    health,
    institutions,
    ledger,
    macro,
    market,
    ml,
    options,
    portfolios,
    public_risk,
    quant,
    regime_summary,
    reports,
    research,
    risk,
    risk_limits,
    risk_plans,
    share_cards,
)
from .core.config import get_settings
from .core.cors import cors_kwargs
from .core.responses import (
    APIError,
    api_error_handler,
    http_exception_handler,
    not_found_handler,
    validation_exception_handler,
)


def _running_under_pytest() -> bool:
    """Hard guard for monitoring. Local shells can inherit production env vars;
    pytest/TestClient must never emit production Sentry events.

    ``PYTEST_CURRENT_TEST`` is only set *during* a test, not while the module-level
    ``app = create_app()`` runs at import/collection time, and ``sys.argv[0]`` is
    ``__main__.py`` (not "pytest") under ``python -m pytest`` — so neither alone is
    enough. ``"pytest" in sys.modules`` is true the moment pytest is the runner,
    regardless of how it was invoked, and covers the import-time init path."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return True
    if "pytest" in sys.modules:
        return True
    return any("pytest" in os.path.basename(arg) for arg in sys.argv)


class MetricsMiddleware:
    """Pure-ASGI request-metrics middleware.

    Records ``method · matched-route · status · latency`` into the in-process
    ``services.metrics`` registry for the owner live-activity dashboard. Written
    as raw ASGI (not Starlette's ``BaseHTTPMiddleware``) on purpose: that base
    class buffers the response body.
    This wrapper only intercepts ``http.response.start`` to read the status and
    times the call — the body bytes stream straight through untouched. For an
    event stream that is the time until it opened: it stays open for minutes by
    design, which is not latency."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        from .services import metrics

        start = time.perf_counter()
        status = {"code": 500, "opened": None}

        async def _send(message):
            if message.get("type") == "http.response.start":
                status["code"] = message.get("status", 500)
                kind = dict(message.get("headers") or ()).get(b"content-type", b"")
                if kind.startswith(b"text/event-stream"):
                    status["opened"] = time.perf_counter()
            await send(message)

        try:
            await self.app(scope, receive, _send)
        finally:
            # ``scope["route"]`` is populated by Starlette's router during the
            # call above, so it's available here. Use the route TEMPLATE
            # (`/portfolios/{id}`) to bound cardinality; fall back to raw path.
            route = scope.get("route")
            path = getattr(route, "path", None) or scope.get("path", "?")
            metrics.record_request(
                scope.get("method", "?"),
                path,
                status["code"],
                ((status["opened"] or time.perf_counter()) - start) * 1000.0,
            )


def _quiet_expected_provider_noise() -> None:
    """Free upstreams can log expected misses at ERROR level (Yahoo crumb,
    delisted symbols). Routes already return partial data + warnings; avoid
    turning provider log spam into Sentry issues."""
    logging.getLogger("yfinance").setLevel(logging.CRITICAL)


def _maybe_init_sentry(settings) -> None:
    """Initialise Sentry — PRODUCTION ONLY, so dev/CI/test never send events.
    The FastAPI integration (sentry-sdk[fastapi]) auto-captures unhandled
    exceptions; deliberate ``raise server_error(...)`` 500s never reach it
    (they are handled), so responses.api_error_handler reports those.
    Errors-only (no perf tracing) to keep cost bounded. Never raises."""
    if _running_under_pytest() or settings.environment != "production" or not settings.sentry_dsn:
        return
    try:
        import sentry_sdk

        from .core.responses import NotProvisioned
        from .services.sentry_scrub import before_send

        sentry_sdk.init(
            dsn=settings.sentry_dsn,
            environment=settings.environment,
            release=settings.app_version,
            traces_sample_rate=0.0,  # error tracking only for now
            send_default_pii=False,  # don't ship user PII to Sentry
            # Privacy Policy: error reports carry stack traces + request
            # metadata, NEVER request bodies (a failing POST /copilot/ask
            # would otherwise attach the user's prompt text).
            max_request_body_size="never",
            # A documented degradation state (e.g. a feature whose migration
            # isn't applied) is the system working as specified. Reporting it
            # buries the real signal — this one alone logged 30 events/month.
            ignore_errors=[NotProvisioned],
            before_send=before_send,
        )
    except Exception:  # noqa: BLE001 - monitoring must never break boot
        pass


@contextmanager
def _streams_end_on_stop(watchers):
    """uvicorn lets open responses finish before it runs the shutdown half of
    the lifespan, and a stream that never ends would hold it there until the
    container is killed. So the streams are ended by the stop signal itself."""
    if threading.current_thread() is not threading.main_thread():
        yield  # signals belong to the main thread; a test server has none
        return
    loop = asyncio.get_running_loop()

    def stop(number, frame):
        loop.call_soon_threadsafe(watchers.close)
        previous[number](number, frame)

    previous = {}
    for number in (signal.SIGTERM, signal.SIGINT):
        handler = signal.getsignal(number)
        if callable(handler):
            previous[number] = handler
            signal.signal(number, stop)
    try:
        yield
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


@asynccontextmanager
async def _lifespan(app):
    from .services.copilot_jobs import Dispatcher
    from .services.run_events import RunWatchers

    watchers = app.state.run_watchers = RunWatchers()
    app.state.copilot_dispatcher = Dispatcher(notify=watchers.publish)
    try:
        with _streams_end_on_stop(watchers):
            yield
    finally:
        watchers.close()
        app.state.copilot_dispatcher.shutdown()


def create_app() -> FastAPI:
    """Build a fresh FastAPI app. Factory pattern lets tests spin
    up an isolated app with a swapped Settings instance, instead of
    importing the module-level ``app`` and inheriting its config."""
    settings = get_settings()
    _quiet_expected_provider_noise()
    _maybe_init_sentry(settings)

    app = FastAPI(
        title=settings.app_name,
        lifespan=_lifespan,
        version=settings.app_version,
        # OpenAPI docs are useful in dev; locked behind the deploy
        # boundary in production (Caddy can refuse /docs externally).
        docs_url="/docs",
        redoc_url=None,
        openapi_url="/openapi.json",
    )

    # CORS first — same kwargs hand-built in core.cors so the
    # production allow-list is auditable in one place.
    app.add_middleware(CORSMiddleware, **cors_kwargs(settings))

    # Live request metrics (in-process counters → owner /admin/metrics). Cheap,
    # fail-soft, streaming-safe (pure ASGI). Added after CORS so CORS preflights
    # are still counted.
    app.add_middleware(MetricsMiddleware)

    # Routers. Each router carries its own ``prefix`` and ``tags`` so
    # this file stays a directory of imports.
    app.include_router(health.router)
    app.include_router(account.router)
    app.include_router(account_compare.router)
    app.include_router(account_overview.router)
    app.include_router(public_risk.router)
    app.include_router(risk.router)
    app.include_router(risk_plans.router)
    app.include_router(risk_limits.router)
    app.include_router(share_cards.router)
    app.include_router(portfolios.router)
    app.include_router(ledger.router)
    app.include_router(market.router)
    app.include_router(macro.router)
    app.include_router(regime_summary.router)
    app.include_router(billing.router)
    app.include_router(copilot.router)
    app.include_router(copilot_compare.router)
    from .api.v1 import copilot_jobs, copilot_put, funding_plans, funding_scenarios

    app.include_router(copilot_jobs.router)
    from .api.v1 import copilot_task_state

    app.include_router(copilot_task_state.router)
    app.include_router(copilot_put.router)
    app.include_router(funding_scenarios.router)
    app.include_router(funding_plans.router)
    from .api.v1 import copilot_saved_plans

    app.include_router(copilot_saved_plans.router)
    app.include_router(copilot_runs.router)
    app.include_router(quant.router)
    app.include_router(options.router)
    app.include_router(research.router)
    app.include_router(reports.router)
    app.include_router(institutions.router)
    app.include_router(feedback.router)
    app.include_router(data.router)
    app.include_router(ml.router)
    app.include_router(digest.router)

    # Envelope-aware exception handlers. Order matters: register the
    # narrower types first so FastAPI's resolver picks them over the
    # generic Exception fallback.
    app.add_exception_handler(APIError, api_error_handler)
    app.add_exception_handler(HTTPException, http_exception_handler)
    app.add_exception_handler(RequestValidationError, validation_exception_handler)
    # Starlette emits a bare 404 response (not an HTTPException) when no
    # route matches — register a status-code handler so unknown paths
    # still produce our envelope.
    app.add_exception_handler(404, not_found_handler)

    return app


# Module-level instance for ``uvicorn backend.app.main:app``. Tests
# build their own via ``create_app()`` to keep isolation tight.
app = create_app()
