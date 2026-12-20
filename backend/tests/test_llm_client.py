"""The provider client: which callable is built, and what it sends.

No network, no SDK and no key: every client is a fake.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest


class _Settings:
    llm_provider = "anthropic"
    anthropic_api_key = "sk-ant-test"
    deepseek_api_key = ""
    deepseek_base_url = "https://api.deepseek.com/v1"
    deepseek_model = "deepseek-chat"
    deepseek_reasoning_effort = "none"


@pytest.mark.parametrize("provider", ["anthropic", "deepseek"])
def test_get_llm_callable_degrades_to_none_without_key(monkeypatch, provider):
    """No client → None, so the caller shows the server-written text."""
    from backend.app.services import llm_client as lc

    monkeypatch.setattr(lc, "get_settings", lambda: SimpleNamespace(llm_provider=provider))
    monkeypatch.setattr(lc, f"_get_{provider}_client", lambda: None)
    assert lc.get_llm_callable() is None


def test_anthropic_call_sends_no_tools(monkeypatch):
    """A model gets the prompt and nothing else: no tool it could call."""
    from backend.app.services import llm_client as lc

    class _PlainClient:
        def __init__(self):
            class _M:
                def create(_s, **kwargs):
                    assert "tools" not in kwargs
                    return SimpleNamespace(content=[SimpleNamespace(type="text", text="hi")])

            self.messages = _M()

    monkeypatch.setattr(lc, "get_settings", lambda: _Settings())
    monkeypatch.setattr(lc, "_get_anthropic_client", lambda: _PlainClient())
    llm = lc.get_llm_callable()
    assert llm("p", "s", 500, 0.1) == "hi"


def test_deepseek_provider_uses_openai_compatible_chat_client(monkeypatch):
    from backend.app.services import llm_client as lc

    class _DeepSeekSettings(_Settings):
        llm_provider = "deepseek"
        deepseek_api_key = "sk-deepseek-test"

    class _Message:
        content = "deepseek answer"

    class _Choice:
        message = _Message()

    class _Resp:
        choices = [_Choice()]

    class _DeepSeekClient:
        def __init__(self):
            self.calls = []

            class _Completions:
                def create(_s, **kwargs):
                    self.calls.append(kwargs)
                    return _Resp()

            class _Chat:
                pass

            _Chat.completions = _Completions()
            self.chat = _Chat()

    fake = _DeepSeekClient()
    monkeypatch.setattr(lc, "get_settings", lambda: _DeepSeekSettings())
    monkeypatch.setattr(lc, "_get_deepseek_client", lambda: fake)

    llm = lc.get_llm_callable()
    assert llm is not None
    assert llm("portfolio?", "be grounded", 700, 0.2) == "deepseek answer"
    assert fake.calls[0]["model"] == "deepseek-chat"
    assert fake.calls[0]["messages"] == [
        {"role": "system", "content": "be grounded"},
        {"role": "user", "content": "portfolio?"},
    ]
    # v4 reasoning tokens count against max_tokens; with reasoning on, the
    # larger prompts truncated mid-JSON and silently fell back to templates.
    assert fake.calls[0]["reasoning_effort"] == "none"


def test_deepseek_reasoning_effort_can_be_disabled(monkeypatch):
    """Blank DEEPSEEK_REASONING_EFFORT sends no parameter at all, so a provider
    or model that rejects it can be reached without a code change."""
    from backend.app.services import llm_client as lc

    class _Settings2:
        llm_provider = "deepseek"
        anthropic_api_key = ""
        deepseek_api_key = "sk-deepseek-test"
        deepseek_base_url = "https://api.deepseek.com/v1"
        deepseek_model = "deepseek-v4-flash"
        deepseek_reasoning_effort = ""

    class _Message:
        content = "answer"

    class _Choice:
        message = _Message()

    class _Resp:
        choices = [_Choice()]

    calls: list[dict] = []

    class _Client:
        def __init__(self):
            class _Completions:
                def create(_s, **kwargs):
                    calls.append(kwargs)
                    return _Resp()

            class _Chat:
                pass

            _Chat.completions = _Completions()
            self.chat = _Chat()

    monkeypatch.setattr(lc, "get_settings", lambda: _Settings2())
    monkeypatch.setattr(lc, "_get_deepseek_client", lambda: _Client())

    llm = lc.get_llm_callable()
    assert llm is not None
    assert llm("q", "sys", 400, 0.2) == "answer"
    assert "reasoning_effort" not in calls[0]
    assert calls[0]["model"] == "deepseek-v4-flash"
