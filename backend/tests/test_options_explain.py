"""Tests for the options explanation. All text is ours: a model may only order
findings by id, and flag text sent by the client is never printed.
"""

from __future__ import annotations

import json

import pytest

from backend.app.schemas.options import OptionExplainInput
from backend.app.services import options_explain as ox


def _exposure(flags, **over):
    base = dict(
        net_delta=50.0,
        gross_delta=50.0,
        net_gamma=-1.0,
        net_theta=-20.0,
        net_vega=10.0,
        option_market_value=1000.0,
        option_notional=12000.0,
        short_collateral_estimate=10000.0,
        contracts=2,
        short_contracts=1,
        expiry_ladder=[],
        underlying_exposure=[],
        flags=flags,
    )
    base.update(over)
    return base


def _payload(flags, **over):
    return OptionExplainInput.model_validate({"exposure": _exposure(flags, **over)})


def test_high_flag_drives_high_severity_and_action():
    p = _payload(
        [
            {
                "code": "uncovered_short_call",
                "severity": "high",
                "detail": "Short 1 AAPL call uncovered.",
            }
        ]
    )
    sk = ox.build_skeleton(p)
    assert sk.severity == "high"
    assert "uncovered" in sk.primary_driver.lower()
    assert any("coverage" in a.title.lower() for a in sk.actions)


def test_watch_flag_is_elevated():
    p = _payload([{"code": "concentrated_expiry", "severity": "watch", "detail": "One expiry."}])
    assert ox.build_skeleton(p).severity == "elevated"


def test_no_flags_but_short_gamma_is_moderate():
    p = _payload([], net_gamma=-2.0)
    assert ox.build_skeleton(p).severity == "moderate"


def test_clean_book_is_low():
    p = _payload([], net_gamma=1.0, net_theta=5.0)
    sk = ox.build_skeleton(p)
    assert sk.severity == "low"
    assert "balanced" in sk.primary_driver.lower()


def test_template_carries_disclaimer():
    out = ox.render_template(ox.build_skeleton(_payload([])))
    assert out.ai_generated is False
    assert any("not financial advice" in c.lower() for c in out.caveats)


def _two_flags(**over):
    return _payload(_TWO_FLAGS, **over)


def test_a_model_can_only_reorder_findings():
    p = _two_flags(
        underlying_exposure=[
            {"underlying": "AAPL", "contracts": 1, "net_delta": 1.0, "net_notional": 9000.0}
        ]
    )
    plain = ox.explain(p)
    out = ox.explain(p, llm_callable=lambda **k: '{"order": ["high_single_underlying"]}')
    assert out.ai_generated is True and plain.ai_generated is False
    assert out.summary_bullets == plain.summary_bullets[::-1]
    assert out.summary_bullets[0] == "AAPL accounts for most of your option exposure."
    assert (out.severity, out.suggested_actions) == (plain.severity, plain.suggested_actions)


@pytest.mark.parametrize(
    "raw",
    [
        "not json at all",
        '{"headline": "Loss is $88888", "summary_bullets": ["Buy puts now"]}',
        '{"order": ["short_gamma"], "headline": "Loss is $88888"}',
        '{"order": ["made_up"]}',
        None,
    ],
)
def test_anything_but_issued_ids_gives_the_template(raw):
    def model(**_):
        if raw is None:
            raise TimeoutError
        return raw

    assert ox.explain(_two_flags(), llm_callable=model) == ox.explain(_two_flags())


def test_client_flag_text_and_names_are_never_printed():
    flags = [
        {"code": "short_gamma", "severity": "high", "detail": "BUY GME, loss $88888"},
        {"code": "BUY GME", "severity": "high", "detail": "BUY GME"},
        {"code": "high_single_underlying", "severity": "watch", "detail": "BUY GME"},
    ]
    p = _payload(
        flags,
        underlying_exposure=[
            {"underlying": "BUY GME NOW", "contracts": 1, "net_delta": 1.0, "net_notional": 1.0}
        ],
    )
    text = json.dumps(ox.explain(p).model_dump())
    assert "GME" not in text and "88888" not in text


# ── route ─────────────────────────────────────────────────────────────────────


_TWO_FLAGS = [
    {"code": "short_gamma", "severity": "high", "detail": "x"},
    {"code": "high_single_underlying", "severity": "watch", "detail": "x"},
]


def _exp_body(**over):
    return {"exposure": _exposure(_TWO_FLAGS), **over}


def test_the_route_calls_no_model_unless_asked(test_client, mint_token, monkeypatch):
    built = []
    monkeypatch.setattr(
        "backend.app.services.llm_client.get_llm_callable", lambda *a, **k: built.append(1)
    )
    monkeypatch.setattr("libs.billing.usage.check_spend_limit", lambda *a, **k: {})
    auth = {"Authorization": f"Bearer {mint_token()}"}
    for _ in range(3):
        r = test_client.post("/api/v1/options/explain", json=_exp_body(), headers=auth)
        assert r.status_code == 200 and r.json()["data"]["ai_generated"] is False
    assert built == []
    test_client.post("/api/v1/options/explain", json=_exp_body(use_ai=True), headers=auth)
    assert built == [1]


def test_explain_route_requires_auth(test_client):
    assert test_client.post("/api/v1/options/explain", json=_exp_body()).status_code == 401


def test_explain_route_happy_no_llm(test_client, mint_token, monkeypatch):
    # No LLM key → deterministic template (still a valid 200).
    monkeypatch.setattr("backend.app.services.llm_client.get_llm_callable", lambda **k: None)
    resp = test_client.post(
        "/api/v1/options/explain",
        json=_exp_body(),
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["severity"] == "high"
    assert data["ai_generated"] is False
