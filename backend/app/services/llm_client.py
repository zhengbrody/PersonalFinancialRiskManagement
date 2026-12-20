"""The one place that talks to a language model provider.

``get_llm_callable()`` returns a callable with the signature
``(prompt, system, max_tokens, temperature) -> str``, or ``None`` when there is
no key for the configured provider or its SDK cannot be imported. Callers pass
the result on as it is: ``None`` selects the server-written text, so every
feature works without a key, and tests can exercise both cases by replacing
this one function.
"""

from __future__ import annotations

import logging
from typing import Callable, Literal, Optional

from ..core.config import get_settings

_log = logging.getLogger(__name__)

# max_tokens at/below this routes to the cheaper/faster Haiku; larger
# generations (full analyses) go to Sonnet.
_HAIKU_MAX_TOKENS = 1024
_HAIKU_MODEL = "claude-haiku-4-5-20251001"
_SONNET_MODEL = "claude-sonnet-4-6"

# Module-level caches: build SDK clients once per process. ``None`` means "not
# yet attempted"; we (re)build lazily in get_llm_callable.
_anthropic_client = None
_deepseek_client = None


def _get_anthropic_client():
    """Return the cached Anthropic client, or ``None`` if we can't build
    one (no key / SDK import failure). This is the single gate behind the
    degrade-to-None contract."""
    global _anthropic_client

    api_key = get_settings().anthropic_api_key
    if not api_key:
        # No key configured → degrade to templates silently. Logged at
        # debug so we don't spam a (legitimately) key-less deployment.
        _log.debug("llm_client.no_api_key — Copilot will use templates")
        return None

    if _anthropic_client is None:
        try:
            import anthropic
        except Exception as exc:  # pragma: no cover - SDK installed in CI
            _log.warning("llm_client.sdk_import_failed err=%s", type(exc).__name__)
            return None
        _anthropic_client = anthropic.Anthropic(api_key=api_key)

    return _anthropic_client


def _get_deepseek_client():
    """Return the cached OpenAI-compatible DeepSeek client, or ``None``."""
    global _deepseek_client

    settings = get_settings()
    if not settings.deepseek_api_key:
        _log.debug("llm_client.no_deepseek_key — Copilot will use templates")
        return None

    if _deepseek_client is None:
        try:
            from openai import OpenAI
        except Exception as exc:  # pragma: no cover - SDK installed in CI
            _log.warning("llm_client.openai_sdk_import_failed err=%s", type(exc).__name__)
            return None
        _deepseek_client = OpenAI(
            api_key=settings.deepseek_api_key,
            base_url=settings.deepseek_base_url,
        )

    return _deepseek_client


def _metered(provider: str, fn, used: list[str]):
    """Tag a callable with who serves it and the models it has actually called.

    The list is owned by one callable, and a callable is built per request, so
    it is request-local. An entry is appended once the provider has accepted
    a call (returned), never before: the list records spend, not intent.
    """
    fn.provider = provider
    fn.models_used = used
    return fn


def served_by(llm) -> Optional[tuple[str, str]]:
    """``(provider, model)`` of the last call ``llm`` completed, or ``None``
    when it never reached a provider (no key, every call failed, a test double).
    Cost records read this instead of naming a model themselves: the model is
    chosen here, by configuration and by request size, and nowhere else."""
    provider = getattr(llm, "provider", None)
    models = getattr(llm, "models_used", None)
    if not provider or not models:
        return None
    return provider, models[-1]


def _make_plain_callable(client) -> Callable[[str, str, int, float], str]:
    """Build the Anthropic callable (Haiku/Sonnet by max_tokens)."""
    used: list[str] = []

    def _call(prompt: str, system: str, max_tokens: int, temperature: float) -> str:
        model = _HAIKU_MODEL if max_tokens <= _HAIKU_MAX_TOKENS else _SONNET_MODEL
        resp = client.messages.create(
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            system=system,
            messages=[{"role": "user", "content": prompt}],
        )
        used.append(model)
        return resp.content[0].text

    return _metered("anthropic", _call, used)


def _make_deepseek_plain_callable(client) -> Callable[[str, str, int, float], str]:
    """Build an OpenAI-compatible DeepSeek callable."""
    settings = get_settings()
    model = settings.deepseek_model
    reasoning_effort = (settings.deepseek_reasoning_effort or "").strip()
    used: list[str] = []

    def _call(prompt: str, system: str, max_tokens: int, temperature: float) -> str:
        messages = []
        if system:
            messages.append({"role": "system", "content": system})
        messages.append({"role": "user", "content": prompt})
        extra: dict = {}
        if reasoning_effort:
            # v4 reasoning tokens count against max_tokens; leaving them on
            # truncated the larger prompts mid-JSON. Older models ignore this
            # parameter, so it is safe to send if DEEPSEEK_MODEL is rolled back.
            extra["reasoning_effort"] = reasoning_effort
        resp = client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            temperature=temperature,
            messages=messages,
            **extra,
        )
        used.append(model)
        choice = (getattr(resp, "choices", None) or [None])[0]
        message = getattr(choice, "message", None)
        return (getattr(message, "content", "") or "").strip()

    return _metered("deepseek", _call, used)


def get_llm_callable(
    *, with_tools: Literal[False] = False
) -> Optional[Callable[[str, str, int, float], str]]:
    """Return the configured provider's callable, or ``None`` to signal "use the
    server-written text" (no API key, or the SDK import failed). There is no
    tool-using variant, so ``with_tools`` can only be ``False``."""
    if get_settings().llm_provider == "deepseek":
        client = _get_deepseek_client()
        return None if client is None else _make_deepseek_plain_callable(client)

    client = _get_anthropic_client()
    return None if client is None else _make_plain_callable(client)
