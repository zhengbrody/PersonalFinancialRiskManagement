"""AI cost records name the model that ran, not a model somebody typed.

Every recorder used to pass a Claude model constant while production served
DeepSeek, so each call was priced about ten times too high, drew down the
user's budget at that rate, and counted against the Claude balance. And the
risk explanation's own kind was rejected by the database, so it was never
recorded at all.
"""

from __future__ import annotations

import ast
import json
import logging
import pathlib
import re
import types

import pytest

from backend.app.services import ai_telemetry, llm_client
from libs.billing import usage
from libs.billing.costs import estimate_cost_usd

REPO = pathlib.Path(__file__).resolve().parents[2]


# ── the callable knows what it called ──────────────────────────────────────


class _DeepseekClient:
    def __init__(self, fail: bool = False):
        self.fail = fail
        self.chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=self._create))

    def _create(self, **kw):
        if self.fail:
            raise RuntimeError("provider down")
        msg = types.SimpleNamespace(content="ok")
        return types.SimpleNamespace(choices=[types.SimpleNamespace(message=msg)])


class _AnthropicClient:
    def __init__(self):
        self.models: list[str] = []
        self.messages = types.SimpleNamespace(create=self._create)

    def _create(self, **kw):
        self.models.append(kw["model"])
        block = types.SimpleNamespace(type="text", text="ok")
        return types.SimpleNamespace(content=[block], stop_reason="end_turn")


def _settings(monkeypatch, provider: str, model: str = "deepseek-v4-flash"):
    fake = types.SimpleNamespace(
        llm_provider=provider, deepseek_model=model, deepseek_reasoning_effort="none"
    )
    monkeypatch.setattr(llm_client, "get_settings", lambda: fake)


def test_deepseek_callable_reports_the_configured_model_after_a_call(monkeypatch):
    _settings(monkeypatch, "deepseek")
    monkeypatch.setattr(llm_client, "_get_deepseek_client", lambda: _DeepseekClient())
    llm = llm_client.get_llm_callable()
    assert llm_client.served_by(llm) is None  # nothing has run yet
    llm(prompt="p", system="s", max_tokens=200, temperature=0.2)
    assert llm_client.served_by(llm) == ("deepseek", "deepseek-v4-flash")


def test_a_call_the_provider_rejected_is_not_reported_as_served(monkeypatch):
    _settings(monkeypatch, "deepseek")
    monkeypatch.setattr(llm_client, "_get_deepseek_client", lambda: _DeepseekClient(fail=True))
    llm = llm_client.get_llm_callable()
    with pytest.raises(RuntimeError):
        llm(prompt="p", system="s", max_tokens=200, temperature=0.2)
    assert llm_client.served_by(llm) is None


def test_two_requests_do_not_share_a_record(monkeypatch):
    _settings(monkeypatch, "deepseek")
    monkeypatch.setattr(llm_client, "_get_deepseek_client", lambda: _DeepseekClient())
    first, second = llm_client.get_llm_callable(), llm_client.get_llm_callable()
    first(prompt="p", system="s", max_tokens=200, temperature=0.2)
    assert llm_client.served_by(second) is None


@pytest.mark.parametrize(
    ("max_tokens", "model"),
    [(1024, llm_client._HAIKU_MODEL), (1025, llm_client._SONNET_MODEL)],
)
def test_anthropic_callable_reports_the_model_its_size_rule_chose(monkeypatch, max_tokens, model):
    _settings(monkeypatch, "anthropic")
    client = _AnthropicClient()
    monkeypatch.setattr(llm_client, "_get_anthropic_client", lambda: client)
    llm = llm_client.get_llm_callable()
    llm(prompt="p", system="s", max_tokens=max_tokens, temperature=0.2)
    assert llm_client.served_by(llm) == ("anthropic", model)
    assert client.models == [model]  # reported == sent


def test_anthropic_tool_callable_reports_sonnet(monkeypatch):
    _settings(monkeypatch, "anthropic")
    monkeypatch.setattr(llm_client, "_get_anthropic_client", lambda: _AnthropicClient())
    llm = llm_client.get_llm_callable(with_tools=True)
    llm(prompt="p", system="s", max_tokens=200, temperature=0.2)
    assert llm_client.served_by(llm) == ("anthropic", llm_client._SONNET_MODEL)


def test_deepseek_streamer_reports_what_its_callable_called(monkeypatch):
    _settings(monkeypatch, "deepseek", "deepseek-v4-pro")
    monkeypatch.setattr(llm_client, "_get_deepseek_client", lambda: _DeepseekClient())
    streamer = llm_client.get_answer_streamer()
    assert llm_client.served_by(streamer) is None
    assert list(streamer("p", "s", 3500, 0.3)) == ["ok"]
    assert llm_client.served_by(streamer) == ("deepseek", "deepseek-v4-pro")


# ── the record uses it ─────────────────────────────────────────────────────


@pytest.fixture
def events(monkeypatch):
    rows: list[dict] = []
    monkeypatch.setattr(
        "libs.billing.usage.record_event",
        lambda user_id, kind, **kw: rows.append({"user_id": user_id, "kind": kind, **kw}),
    )
    return rows


def _ran(provider: str, model: str):
    return llm_client._metered(provider, lambda **k: "", [model])


def test_record_prices_the_model_that_ran(events):
    ai_telemetry.record_ai_call(
        "u", "chat", llm=_ran("deepseek", "deepseek-v4-flash"), tokens_in=1500, tokens_out=800
    )
    (row,) = events
    assert (row["provider"], row["model"]) == ("deepseek", "deepseek-v4-flash")
    assert row["cost_usd"] == pytest.approx(
        estimate_cost_usd("deepseek", "deepseek-v4-flash", tokens_in=1500, tokens_out=800)
    )
    claude = estimate_cost_usd("anthropic", "claude-sonnet-4-6", tokens_in=1500, tokens_out=800)
    assert row["cost_usd"] < claude / 5  # the old record charged this instead


@pytest.mark.parametrize("llm", [None, lambda **k: "template"])
def test_an_answer_no_model_wrote_costs_nothing(events, llm):
    ai_telemetry.record_ai_call("u", "chat", llm=llm, tokens_in=1500, tokens_out=800)
    (row,) = events
    assert row["model"] == "none" and row["provider"] is None
    assert (row["tokens_in"], row["tokens_out"], row["cost_usd"]) == (0, 0, 0.0)


def test_latency_is_left_out_when_it_was_not_measured(events):
    ai_telemetry.record_ai_call("u", "chat", llm=None, tokens_in=1, tokens_out=1)
    assert "latency_ms" not in events[0]["metadata"]


# ── the two free explanations are recorded, under their own kinds ──────────

_RISK_JSON = json.dumps(
    {
        "headline": "Concentration is your main risk right now.",
        "summary_bullets": ["One holding dominates.", "Returns lag the risk taken."],
        "watch_items": [],
        "suggested_actions": [],
        "caveats": ["Educational only."],
    }
)
_OPTION_JSON = json.dumps({"headline": "Short gamma leads.", "summary_bullets": ["Watch it."]})


def _serving(monkeypatch, text: str):
    used: list[str] = []

    def call(**kw):
        used.append("deepseek-v4-flash")
        return text

    served = llm_client._metered("deepseek", call, used)
    monkeypatch.setattr(llm_client, "get_llm_callable", lambda *a, **k: served)
    monkeypatch.setattr("libs.billing.usage.check_spend_limit", lambda *a, **k: {})
    return served


def test_risk_explanation_is_recorded_as_risk_explain(test_client, mint_token, monkeypatch, events):
    from backend.tests.test_risk_explain import _payload

    _serving(monkeypatch, _RISK_JSON)
    resp = test_client.post(
        "/api/v1/risk/explain",
        json=_payload().model_dump(),
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200 and resp.json()["data"]["ai_generated"] is True
    (row,) = events
    assert row["kind"] == "risk_explain"
    assert row["model"] == "deepseek-v4-flash" and row["cost_usd"] > 0


def test_option_explanation_is_recorded_as_options_explain(
    test_client, mint_token, monkeypatch, events
):
    from backend.tests.test_options_explain import _exp_body

    _serving(monkeypatch, _OPTION_JSON)
    resp = test_client.post(
        "/api/v1/options/explain",
        json=_exp_body(),
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200 and resp.json()["data"]["ai_generated"] is True
    (row,) = events
    assert row["kind"] == "options_explain" and row["model"] == "deepseek-v4-flash"


def test_a_template_explanation_records_nothing(test_client, mint_token, monkeypatch, events):
    from backend.tests.test_options_explain import _exp_body

    monkeypatch.setattr(llm_client, "get_llm_callable", lambda *a, **k: None)
    resp = test_client.post(
        "/api/v1/options/explain",
        json=_exp_body(),
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200 and events == []


# ── the database accepts every kind the code writes ────────────────────────


def _allowed_kinds() -> set[str]:
    """The kind CHECK as the newest migration that defines it leaves it."""
    defining = [
        p
        for p in sorted((REPO / "supabase" / "migrations").glob("*.sql"))
        if "add constraint usage_events_kind_check" in p.read_text()
    ]
    body = defining[-1].read_text().split("add constraint usage_events_kind_check", 1)[1]
    return set(re.findall(r"'([a-z_]+)'", body.split(";", 1)[0]))


def _written_kinds() -> set[str]:
    """Every kind passed to a recorder anywhere in the shipped code. A kind
    that is not a string literal cannot be checked, so it fails here; the one
    exception is the ledger module forwarding its own ``kind`` parameter."""
    recorders = {"record_event", "record_ai_call", "record_explanation"}
    found: set[str] = set()
    for root in (REPO / "backend" / "app", REPO / "libs", REPO / "agents"):
        for path in root.rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                if not isinstance(node, ast.Call):
                    continue
                name = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if name not in recorders:
                    continue
                kind = node.args[1] if len(node.args) >= 2 else None
                for kw in node.keywords:
                    if kw.arg == "kind":
                        kind = kw.value
                if isinstance(kind, ast.Constant) and isinstance(kind.value, str):
                    found.add(kind.value)
                    continue
                forwarded = isinstance(kind, ast.Name) and kind.id == "kind"
                where = f"{path.relative_to(REPO)}:{node.lineno}"
                assert forwarded and path.name in {"usage.py", "ai_telemetry.py"}, where
    return found


def test_every_recorded_kind_is_admitted_by_the_database():
    written = _written_kinds()
    assert {"chat", "analysis", "risk_explain", "options_explain", "anthropic_topup"} <= written
    assert written <= _allowed_kinds()
    assert usage.UNCHARGED_KINDS <= _allowed_kinds()


def test_only_the_llm_client_names_a_model():
    """The model is chosen in llm_client (and its default in config). A model
    literal anywhere else is a record, or a response field, waiting to disagree
    with what actually ran."""
    chooses = {"llm_client.py", "config.py"}
    for path in (REPO / "backend" / "app").rglob("*.py"):
        if path.name not in chooses:
            assert not re.search(r"[\"'](claude|deepseek)-", path.read_text()), path.name


# ── free means free ────────────────────────────────────────────────────────


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def __getattr__(self, _name):
        return lambda *a, **k: self

    def execute(self):
        return types.SimpleNamespace(data=self.rows)


def test_free_explanations_do_not_draw_down_the_users_budget(monkeypatch):
    rows = [
        {"kind": "chat", "cost_usd": 0.02},
        {"kind": "analysis", "cost_usd": 0.03},
        {"kind": "risk_explain", "cost_usd": 5.0},
        {"kind": "options_explain", "cost_usd": 5.0},
        {"kind": "anthropic_topup", "cost_usd": 0.0},
    ]
    monkeypatch.setattr(usage, "_cost_client", lambda: (_Rows(rows), True))
    assert usage.get_user_cost_since("u", "2026-12-01T00:00:00Z") == pytest.approx(0.05)


def test_a_rejected_write_does_not_log_the_row(monkeypatch, caplog):
    class Rejected(Exception):
        code = "23514"

    def boom():
        raise Rejected("Failing row contains (7f3c0b1e-user-id, risk_explain, ...)")

    monkeypatch.setattr(usage, "_cost_client", boom)
    with caplog.at_level(logging.WARNING):
        usage.record_event("7f3c0b1e-user-id", "risk_explain")
    assert "7f3c0b1e-user-id" not in caplog.text and "Failing row" not in caplog.text
    assert "kind=risk_explain" in caplog.text and "code=23514" in caplog.text


# ── a paid call is recorded even when its output is thrown away ────────────


def test_an_explanation_the_parser_rejected_is_still_recorded(
    test_client, mint_token, monkeypatch, events
):
    from backend.tests.test_risk_explain import _payload

    _serving(monkeypatch, "not json")
    resp = test_client.post(
        "/api/v1/risk/explain",
        json=_payload().model_dump(),
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.json()["data"]["ai_generated"] is False  # the template answered
    (row,) = events
    assert row["kind"] == "risk_explain" and row["cost_usd"] > 0


# ── the free explanations stop at the platform spend limit ─────────────────


@pytest.mark.parametrize("path", ["/api/v1/risk/explain", "/api/v1/options/explain"])
@pytest.mark.parametrize("failure", ["limit", "unreadable"])
def test_explanations_use_the_template_past_the_spend_limit(
    test_client, mint_token, monkeypatch, events, path, failure
):
    from backend.tests.test_options_explain import _exp_body
    from backend.tests.test_risk_explain import _payload

    served = _serving(monkeypatch, _RISK_JSON if "risk" in path else _OPTION_JSON)

    def refuse(*a, **k):
        if failure == "limit":
            raise usage.CostLimitExceeded(
                scope="daily", current_cost=2.0, estimated_cost=0.0, limit=2.0
            )
        raise RuntimeError("ledger unreadable")

    monkeypatch.setattr("libs.billing.usage.check_spend_limit", refuse)
    body = _payload().model_dump() if "risk" in path else _exp_body()
    resp = test_client.post(path, json=body, headers={"Authorization": f"Bearer {mint_token()}"})
    assert resp.status_code == 200 and resp.json()["data"]["ai_generated"] is False
    assert served.models_used == [] and events == []  # the model was never asked


# ── every endpoint hands its own callable to the record ────────────────────


def _allow_credits(monkeypatch):
    monkeypatch.setattr("libs.billing.usage.check_credits", lambda *a, **k: {})


def test_ask_records_and_reports_the_model_that_phrased_it(
    test_client, mint_token, monkeypatch, events
):
    from backend.app.api.v1 import copilot as copilot_api
    from backend.app.services import copilot_router
    from backend.app.services.ai_cache import ask_cache

    ask_cache.reset()
    used: list[str] = []
    served = llm_client._metered("deepseek", lambda **k: "", used)
    monkeypatch.setattr(copilot_api, "get_llm_callable", lambda *a, **k: served)
    _allow_credits(monkeypatch)

    class _Answer:
        data_only = True  # no section survived the gate; the call was still paid
        intent, evidence, sections, answer_markdown = "macro_rates", [], [], "text"

        def model_dump(self, **k):
            return {"intent": "macro_rates", "answer_markdown": "text"}

    def fake_answer(message, *, user, llm_callable, route=None, ticker=None):
        used.append("deepseek-v4-flash")
        assert copilot_router._model_name(llm_callable) == "deepseek-v4-flash"
        return _Answer()

    monkeypatch.setattr(copilot_router, "answer", fake_answer)
    resp = test_client.post(
        "/api/v1/copilot/ask",
        json={"message": "What do rates mean for markets?"},
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200, resp.json()
    (row,) = events
    assert row["kind"] == "chat" and row["model"] == "deepseek-v4-flash"


def test_an_untagged_callable_names_no_model():
    from backend.app.services import copilot_router

    assert copilot_router._model_name(lambda **k: "x") is None
    assert copilot_router._model_name(None) is None


def test_verdict_records_the_model_that_ran(test_client, mint_token, monkeypatch, events):
    from backend.app.services import research_factpack
    from backend.app.services.ai_cache import verdict_cache

    verdict_cache.reset()
    _allow_credits(monkeypatch)
    _serving(monkeypatch, "{}")

    class _Verdict:
        data_only = False

        def model_dump(self):
            return {"rating": "Mixed", "data_only": False}

    def build(fp, llm_callable=None):
        llm_callable(prompt="p", system="s", max_tokens=1100, temperature=0.3)
        return _Verdict()

    monkeypatch.setattr(research_factpack, "build_verdict", build)
    resp = test_client.post(
        "/api/v1/research/verdict",
        json={"fact_pack": {"ticker": "AAPL"}},
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200, resp.json()
    (row,) = events
    assert row["kind"] == "analysis" and row["model"] == "deepseek-v4-flash"


def test_thesis_records_the_model_that_ran(test_client, mint_token, monkeypatch, events):
    from backend.app.services import research_thesis
    from backend.app.services.ai_cache import verdict_cache

    verdict_cache.reset()
    _allow_credits(monkeypatch)
    _serving(monkeypatch, "{}")

    class _Thesis:
        ai_generated = True

        def model_dump(self):
            return {"ticker": "AAPL", "ai_generated": True}

    def build(tk, llm_callable=None, **k):
        llm_callable(prompt="p", system="s", max_tokens=1200, temperature=0.3)
        return _Thesis()

    monkeypatch.setattr(research_thesis, "build_thesis", build)
    resp = test_client.post(
        "/api/v1/research/AAPL/thesis", headers={"Authorization": f"Bearer {mint_token()}"}
    )
    assert resp.status_code == 200, resp.json()
    (row,) = events
    assert row["kind"] == "analysis" and row["model"] == "deepseek-v4-flash"
