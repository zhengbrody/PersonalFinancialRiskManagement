"""Bull and bear points: every sentence is ours, a model may only pick the order."""

from __future__ import annotations

import inspect
import json

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.schemas import research as R
from backend.app.schemas.earnings import EarningsComparisonOutput, EarningsPeriod
from backend.app.schemas.valuation import DCFScenario, DCFValuationOutput
from backend.app.services import ai_eval, llm_client
from backend.app.services import research_thesis as rt


def _facts(**over) -> R.FactPack:
    return R.FactPack(
        **{
            "ticker": "AAPL",
            "price": 200.0,
            "valuation": R.ValuationBlock(pe=34.0, peer_median_pe=28.0, band="rich"),
            "quality": R.QualityBlock(operating_margin=0.30, debt_to_equity=2.5),
            "growth": R.GrowthBlock(revenue_cagr=0.05, periods=5),
            "analyst": R.AnalystBlock(target_consensus=180.0, implied_upside_pct=-0.10),
            "drivers": ["Strong returns on equity (50%)"],
            "risk_flags": ["High leverage — debt/equity 2.5×"],
            **over,
        }
    )


def _dcf(bear=75.0, base=98.0, bull=135.0, price=200.0) -> DCFValuationOutput:
    return DCFValuationOutput.model_construct(
        valid=True,
        current_price=price,
        scenarios=[
            DCFScenario.model_construct(name=name, implied_value_per_share=value)
            for name, value in (("bear", bear), ("base", base), ("bull", bull))
        ],
    )


def _earnings(**over) -> EarningsComparisonOutput:
    period = {"period": "2025-Q3", "revenue_yoy": 0.06, "eps_yoy": -0.10, "eps_beat": True}
    period |= {"eps_surprise_pct": 0.042} | over
    return EarningsComparisonOutput(ticker="AAPL", periods=[EarningsPeriod(**period)])


NOTHING = {"fp": R.FactPack(ticker="AAPL"), "dcf": None, "earn": None}


def _thesis(**over):
    evidence = {"fp": _facts(), "dcf": _dcf(), "earn": _earnings()} | over
    return rt.build_thesis("aapl", **evidence)


def _all_text(t) -> str:
    return " ".join(
        [
            *t.bull_case,
            *t.bear_case,
            t.key_debate or "",
            *t.what_would_change_view,
            *t.monitor_next_quarter,
            *t.questions_for_management,
            *t.warnings,
        ]
    )


# ── the sentences ───────────────────────────────────────────────────


def test_every_part_is_written_from_the_evidence():
    t = _thesis()
    bull, bear = " ".join(t.bull_case), " ".join(t.bear_case)
    assert t.ticker == "AAPL" and t.ai_generated is False
    assert "Strong returns on equity (50%)" in bull
    assert "Revenue grew 6% from a year earlier in 2025-Q3" in bull
    assert "beat the analyst estimate by 4.2%" in bull
    assert "High leverage — debt/equity 2.5×" in bear
    assert "Earnings per share fell 10% from a year earlier in 2025-Q3" in bear
    assert "Even our high case, $135, is below the $200 price" in bear
    assert "10% below the price" in bear  # the average analyst target
    assert "P/E of 34 against a peer median of 28" in bear
    assert "$98" in t.key_debate and "51% below" in t.key_debate and "$200" in t.key_debate
    assert "30%" in " ".join(t.monitor_next_quarter)  # the last operating margin
    assert "5%" in " ".join(t.questions_for_management)
    assert "2.5 times" in " ".join(t.questions_for_management)
    assert not ai_eval.detect_direct_advice(_all_text(t))


def test_the_same_facts_the_other_way_round():
    t = _thesis(
        fp=_facts(
            drivers=[],
            risk_flags=[],
            valuation=R.ValuationBlock(pe=20.0, peer_median_pe=28.0, band="cheap"),
            analyst=R.AnalystBlock(),
            growth=R.GrowthBlock(revenue_cagr=-0.08),
        ),
        dcf=_dcf(bear=210.0, base=250.0, bull=300.0),
        earn=_earnings(revenue_yoy=-0.06, eps_yoy=0.1, eps_beat=False, eps_surprise_pct=-0.03),
    )
    bull, bear = " ".join(t.bull_case), " ".join(t.bear_case)
    assert "Even our low case, $210, is above the $200 price" in bull
    assert "Earnings per share grew 10%" in bull
    assert "Revenue fell 6%" in bear and "missed the analyst estimate by 3.0%" in bear
    assert "25% above" in t.key_debate
    assert "8% fall in revenue" in " ".join(t.questions_for_management)


def test_a_risk_flag_is_not_said_twice():
    flag = "Rich valuation — P/E 44 vs peer median 28"
    t = _thesis(
        fp=_facts(
            risk_flags=[flag],
            valuation=R.ValuationBlock(pe=44.0, peer_median_pe=28.0, band="rich"),
        )
    )
    assert [s for s in t.bear_case if "44" in s] == [f"{flag}."]


def test_a_model_value_of_zero_or_less_is_said_in_words():
    t = _thesis(dcf=_dcf(bear=-20.0, base=-5.0, bull=3.0))
    assert "$-" not in _all_text(t) and "-5" not in _all_text(t) and "102%" not in _all_text(t)
    assert "no positive value" in t.key_debate


def test_small_prices_keep_their_cents():
    t = _thesis(dcf=_dcf(bear=1.1, base=2.35, bull=4.1, price=4.35))
    assert "$2.35" in t.key_debate and "$4.35" in t.key_debate


def test_no_evidence_gives_no_case_and_says_so():
    t = rt.build_thesis("AAPL", **NOTHING)
    assert (t.bull_case, t.bear_case, t.monitor_next_quarter) == ([], [], [])
    assert (t.questions_for_management, t.what_would_change_view) == ([], [])
    assert t.key_debate is None
    assert t.warnings == ["There is not enough data to make a case either way."]


def test_only_known_figures_become_questions():
    t = rt.build_thesis("AAPL", fp=_facts(growth=R.GrowthBlock()), dcf=None, earn=None)
    joined = " ".join(t.questions_for_management)
    assert "revenue" not in joined and "operating margin" in joined


def test_old_clients_still_get_the_fields_they_read():
    t = _thesis()
    assert t.flagged_numbers == [] and t.red_flags == []


# ── the order ───────────────────────────────────────────────────────


def _answer(payload):
    return lambda **kw: payload if isinstance(payload, str) else json.dumps(payload)


def test_a_model_can_only_move_our_sentences():
    plain = _thesis()
    assert len(plain.bear_case) >= 3
    out = rt.order_thesis(plain, _answer({"order": ["bear_3", "bull_2"]}))
    assert out.ai_generated is True
    assert out.bear_case[0] == plain.bear_case[2] and out.bull_case[0] == plain.bull_case[1]
    # Nothing it left out is dropped, and nothing it did not choose is added.
    assert sorted(out.bear_case) == sorted(plain.bear_case)
    assert sorted(out.bull_case) == sorted(plain.bull_case)
    assert out.key_debate == plain.key_debate


@pytest.mark.parametrize(
    "answer",
    [
        "Sorry, I cannot do that.",
        {"order": ["bull_1", "bull_99"]},
        {"order": ["bull_1", "bull_1"]},
        {"order": ["bull_2"], "bull_case": ["Fair value is $999 per share. Buy now."]},
        {"order": ["Fair value is $999 per share"]},
        {"order": []},
        {"bull_case": ["Fair value is $999 per share"]},
    ],
)
def test_anything_else_leaves_our_order_untouched(answer):
    plain = _thesis()
    out = rt.order_thesis(plain, _answer(answer))
    assert out == plain
    # generated_at is a clock reading and can contain "999" by chance.
    assert "999" not in out.model_dump_json(exclude={"generated_at"})


def test_a_failed_call_leaves_our_order_untouched():
    def broken(**kw):
        raise TimeoutError

    plain = _thesis()
    assert rt.order_thesis(plain, broken) == plain


def test_building_the_case_takes_no_model():
    assert "llm_callable" not in inspect.signature(rt.build_thesis).parameters


# ── the endpoint ────────────────────────────────────────────────────


class _Meter:
    """A fake model, with every credit check and cost record it causes."""

    def __init__(self, monkeypatch, answer):
        self.calls, self.checks, self.rows = [], [], []
        used: list[str] = []

        def call(**kw):
            self.calls.append(kw)
            used.append("deepseek-flash")
            return json.dumps(answer)

        served = llm_client._metered("deepseek", call, used)
        monkeypatch.setattr(llm_client, "get_llm_callable", lambda *a, **k: served)
        monkeypatch.setattr(
            "libs.billing.usage.check_credits", lambda *a, **k: self.checks.append(1)
        )
        monkeypatch.setattr(
            "libs.billing.usage.record_event",
            lambda user_id, kind, **kw: self.rows.append({"kind": kind, **kw}),
        )


@pytest.fixture
def post(test_client, mint_token, monkeypatch):
    def _post(evidence=None):
        evidence = evidence or {"fp": _facts(), "dcf": _dcf(), "earn": _earnings()}
        monkeypatch.setattr(rt, "_gather", lambda tk: evidence)
        resp = test_client.post(
            "/api/v1/research/AAPL/thesis", headers={"Authorization": f"Bearer {mint_token()}"}
        )
        assert resp.status_code == 200, resp.json()
        return resp.json()["data"]["thesis"]

    return _post


def test_the_button_pays_once_for_one_small_call(post, monkeypatch):
    meter = _Meter(monkeypatch, {"order": ["bear_2"]})
    first = post()
    assert first["ai_generated"] is True
    assert first["bear_case"][0] == _thesis().bear_case[1]
    (call,) = meter.calls
    assert call["max_tokens"] == 200
    (row,) = meter.rows
    assert row["kind"] == "analysis" and row["model"] == "deepseek-flash"
    assert row["tokens_out"] <= 200
    # The same sentences again: no call, no check, no cost.
    assert post() == first
    assert (len(meter.calls), len(meter.checks), len(meter.rows)) == (1, 1, 1)


def test_a_changed_figure_is_never_answered_from_the_cache(post, monkeypatch):
    """Only the main question names the base case, and the model cannot move it."""
    _Meter(monkeypatch, {"order": ["bear_2"]})
    assert "$98" in post()["key_debate"]
    later = post({"fp": _facts(), "dcf": _dcf(base=90.0), "earn": _earnings()})
    assert "$90" in later["key_debate"]


def test_an_answer_kept_under_older_rules_is_not_served(post, monkeypatch):
    meter = _Meter(monkeypatch, {"order": ["bear_2"]})
    post()
    monkeypatch.setattr(rt, "THESIS_VERSION", "research-thesis-next")
    post()
    assert len(meter.calls) == 2


def test_a_refused_answer_is_paid_for_but_not_kept(post, monkeypatch):
    meter = _Meter(monkeypatch, {"order": ["nonsense"]})
    assert post()["ai_generated"] is False
    assert len(meter.rows) == 1
    post()
    assert len(meter.calls) == 2


def test_nothing_to_order_means_nothing_to_pay(post, monkeypatch):
    meter = _Meter(monkeypatch, {"order": ["bull_1"]})
    assert post(NOTHING)["ai_generated"] is False
    assert (meter.calls, meter.checks, meter.rows) == ([], [], [])


def test_without_a_model_the_case_is_still_complete(post, monkeypatch):
    monkeypatch.setattr(llm_client, "get_llm_callable", lambda *a, **k: None)
    assert post()["bull_case"] == _thesis().bull_case


def test_thesis_endpoint_requires_auth():
    client = TestClient(create_app())
    assert client.post("/api/v1/research/AAPL/thesis").status_code == 401
