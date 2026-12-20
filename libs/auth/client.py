"""
libs/auth/client.py

Lazy-initialized Supabase client. Reads URL + anon key from env or
Streamlit secrets. Cached at module level so we don't re-create on every
rerun (Streamlit reruns the script top-to-bottom on every interaction).

Why anon key only (no service-role here):
  - Anon key is INTENDED to be public — Supabase's Row Level Security
    enforces per-user data access at the database level. The anon key
    just lets a client say "I am the anon user" until they sign in.
  - Service-role key would bypass RLS and is for back-end tasks; never
    instantiate it in the same module that pages import. If we later
    need it (admin scripts, Lambda data-seeders), put it in a separate
    `admin_client.py` so it can't be accidentally imported into the UI.
"""

from __future__ import annotations

import os
from functools import lru_cache
from typing import Optional

# `supabase-py` v2 client. Imported lazily inside get_supabase() so that
# pages which don't need auth (e.g. when SUPABASE_URL isn't configured)
# don't pay the import cost.
_client_cache: Optional[object] = None


class AuthError(RuntimeError):
    """Raised on configuration or sign-in failures.

    Caller should display the message to the user; details are user-safe
    (e.g. "Invalid login credentials" — Supabase's own wording).
    """


def _read_secret(key: str) -> str:
    """Pull a secret from env first, then st.secrets if available.

    Env beats secrets so a `.env`-style local override always wins
    over the deployed secrets.toml.
    """
    val = os.environ.get(key)
    if val:
        return val
    try:
        import streamlit as st  # imported lazily; this module is also Lambda-importable

        return st.secrets.get(key, "")
    except Exception:
        return ""


@lru_cache(maxsize=1)
def _tls():
    """The CA certificates, read once for the whole process. Reading them is
    almost all of the cost of a client, and requests that did it at the same
    time held each other up. Holds nothing about a user."""
    import httpx

    return httpx.create_ssl_context()


def _build_client(access_token: Optional[str] = None):
    """Construct a Supabase client. Lazy imports keep this module
    importable on hosts that don't have supabase-py installed.

    When ``access_token`` is supplied, the returned client has the
    user's JWT pre-attached on its PostgREST connection so all reads
    are RLS-filtered to that caller. The FastAPI backend uses this
    path — Streamlit uses the cached no-arg form.
    """
    url = _read_secret("SUPABASE_URL")
    key = _read_secret("SUPABASE_ANON_KEY")
    if not url or not key:
        raise AuthError(
            "Supabase not configured. Set SUPABASE_URL and SUPABASE_ANON_KEY "
            "in env or .streamlit/secrets.toml."
        )

    try:
        import httpx
        from supabase.client import ClientOptions

        from supabase import create_client
    except ImportError as e:
        raise AuthError("supabase-py not installed. Run `pip install supabase`.") from e

    # flow_type="pkce" makes OAuth return a one-time `?code=...` query param
    # instead of an `#access_token=...` URL fragment. Critical for Streamlit:
    # the framework strips inline <script> tags so we can't run JS to read
    # fragments, but query params are server-readable via st.query_params.
    # supabase-py stashes the PKCE code_verifier in the client's in-memory
    # storage (which we cache here), so it survives the redirect round-trip
    # as long as the Streamlit process is the same (it always is for a
    # single-instance EC2 deploy).
    options = ClientOptions(flow_type="pkce")
    # Our own HTTP client per call, set up as the library would: only the
    # certificates are shared between users.
    options.httpx_client = httpx.Client(
        verify=_tls(),
        timeout=options.postgrest_client_timeout,
        follow_redirects=True,
        http2=True,
    )
    client = create_client(url, key, options=options)
    if access_token:
        client.postgrest.auth(access_token)
    return client


def get_supabase(access_token: Optional[str] = None):
    """Return a Supabase client.

    Two modes:

    * **No argument (Streamlit):** returns a module-cached singleton
      bound to the current Streamlit session. The cache survives
      script reruns so widget interactions don't rebuild the HTTP
      session every click.

    * **With ``access_token`` (FastAPI):** returns a fresh per-call
      client with the given JWT pre-attached. NOT cached, because the
      backend serves multiple users in one process — caching would
      cross-pollinate JWTs.

    Raises ``AuthError`` if env config is missing.
    """
    if access_token:
        return _build_client(access_token=access_token)

    global _client_cache
    if _client_cache is not None:
        return _client_cache
    _client_cache = _build_client()
    return _client_cache


def reset_client_cache() -> None:
    """Drop the cached client. Useful for tests + when secrets rotate."""
    global _client_cache
    _client_cache = None
