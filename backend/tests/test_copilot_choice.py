"""A model may only choose which server-written sentences answer the question.
Nothing it writes is ever shown, whatever the words are."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.app.schemas.copilot2 import SECTION_KEYS, EvidenceItem
from backend.app.services import copilot_router as cr

EN_Q = "how risky is my portfolio"
ZH_Q = "我的组合风险高吗？"
KEYS = ("direct_answer", "portfolio_relevance", "what_would_change")

ROWS = [
    ("Annual volatility", "24.0%", "portfolio_score"),
    ("Max drawdown", "-38.0%", "portfolio_score"),
    ("AAPL weight in your book", "31.0%", "ticker_exposure"),
    ("MSFT weight in your book", "12.5%", "ticker_exposure"),
]


@pytest.fixture(autouse=True)
def evidence(monkeypatch):
    def gather(*_a, **_k):
        rows = [EvidenceItem(label=n, value=v, source="engine", tool=t) for n, v, t in ROWS]
        return rows, 1.0

    monkeypatch.setattr(cr, "_gather", gather)


def ask(question: str, reply):
    llm = None if reply is None else (lambda **_: reply)
    return cr.answer(question, user=SimpleNamespace(), llm_callable=llm)


def body(ans) -> dict:
    return {s.key: s for s in ans.sections}


# Real figures or no figures, and no word a list would catch.
WRITTEN = [
    (EN_Q, "Microsoft is your largest holding at 31%."),
    (EN_Q, "On a bad day you could lose 38%."),
    (EN_Q, "Your portfolio has roughly doubled its risk since last month."),
    (EN_Q, "Trimming Apple would be prudent here."),
    (EN_Q, "You may want to rotate into short-term Treasuries."),
    (ZH_Q, "可以考虑把部分苹果换成短期国债。"),
    (EN_Q, "The iPhone maker is what drags this portfolio down."),
    (EN_Q, "Swings have eased compared with last quarter."),
    (EN_Q, "A sleeve of gold has cushioned portfolios like yours."),
    (EN_Q, "Lightening up on the top name would calm things."),
    (EN_Q, "There is nothing here to worry about."),
    (ZH_Q, "微软才是您最大的持仓。"),
    (ZH_Q, "风险比上个月翻了一倍。"),
    (ZH_Q, "不如分批落袋为安，换成黄金。"),
]


@pytest.mark.parametrize("question, sentence", WRITTEN)
@pytest.mark.parametrize("shape", ["headers", "string", "list", "with_ids", "extra_key", "bare"])
def test_text_from_the_model_is_never_shown(question, sentence, shape):
    heads = [cr._SECTION_TITLES[k]["zh" if question == ZH_Q else "en"] for k in KEYS]
    reply = {
        "headers": "\n\n".join(f"**{h}**\n{sentence}" for h in heads),
        "string": json.dumps({k: sentence for k in KEYS}),
        "list": json.dumps({k: [sentence] for k in KEYS}),
        "with_ids": json.dumps({k: ["E1", sentence] for k in KEYS}),
        "extra_key": json.dumps({"direct_answer": ["E1"], "note": sentence}),
        "bare": sentence,
    }[shape]
    ans = ask(question, reply)
    assert sentence not in json.dumps(ans.model_dump(), ensure_ascii=False)
    assert ans == ask(question, None)  # exactly the answer given without a model


@pytest.mark.parametrize(
    "reply",
    [
        "",
        "{",
        "null",
        "[]",
        '["E1"]',
        '{"direct_answer": ["E1"]',
        '{"direct_answer": "E1"}',
        '{"direct_answer": {"E1": true}}',
        '{"direct_answer": [1, 2]}',
        '{"direct_answer": [["E1"]]}',
        '{"direct_answer": []}',
        '{"direct_answer": ["E9"]}',
        '{"direct_answer": ["prices"], "what_would_change": ["E1"]}',  # ids of another section
        '{"evidence": ["E1"]}',  # not a section a model may touch
    ],
)
def test_a_reply_that_is_not_a_valid_choice_gives_the_standard_answer(reply):
    assert ask(EN_Q, reply) == ask(EN_Q, None)


def test_a_model_that_times_out_gives_the_standard_answer():
    def late(**_):
        raise TimeoutError

    ans = cr.answer(EN_Q, user=SimpleNamespace(), llm_callable=late)
    assert ans == ask(EN_Q, None)


def test_a_definition_still_leads_the_answer(monkeypatch):
    rows = [
        EvidenceItem(
            label="Sharpe ratio",
            value="Return per unit of risk.",
            source="glossary",
            tool="glossary",
        ),
        EvidenceItem(label="Sharpe ratio", value="0.67", source="engine", tool="portfolio_score"),
    ]
    monkeypatch.setattr(cr, "_gather", lambda *_a, **_k: (rows, 1.0))
    direct = body(ask(EN_Q, '{"direct_answer": ["E2"]}'))["direct_answer"]
    assert direct.ai_generated is True
    assert direct.markdown.index("Return per unit of risk.") < direct.markdown.index("0.67")
    # The definition is not a fact about the user, so a model cannot pick it.
    assert ask(EN_Q, '{"direct_answer": ["E1"]}') == ask(EN_Q, None)


def test_a_company_fact_is_not_offered_as_a_fact_about_the_portfolio(monkeypatch):
    rows = [EvidenceItem(label="Net margin", value="55.0%", source="fmp", tool="factpack")]
    monkeypatch.setattr(cr, "_gather", lambda *_a, **_k: (rows, 1.0))
    question = "Is NVDA profitable?"
    for reply in ('{"portfolio_relevance": ["E1"]}', '{"what_would_change": ["loan"]}'):
        assert ask(question, reply) == ask(question, None)
    s = body(ask(question, '{"direct_answer": ["E1"], "what_would_change": ["company"]}'))
    assert s["direct_answer"].ai_generated and s["what_would_change"].ai_generated


def test_a_long_or_repeated_choice_is_cut():
    reply = {"direct_answer": ["E1", "E1"], "portfolio_relevance": ["E1", "E2", "E3", "E4"]}
    s = body(ask(EN_Q, json.dumps(reply)))
    assert s["direct_answer"].markdown.count("24.0%") == 1
    context = s["portfolio_relevance"].markdown
    assert "24.0%" not in context  # already in the direct answer
    assert "38.0%" in context and "AAPL" not in context


def test_a_good_choice_answers_in_plain_english():
    reply = {
        "direct_answer": ["E2", "E1"],
        "portfolio_relevance": ["E3"],
        "what_would_change": ["holdings", "prices"],
    }
    ans = ask(EN_Q, json.dumps(reply))
    s = body(ans)
    assert all(s[k].ai_generated for k in KEYS) and ans.data_only is False
    direct = s["direct_answer"].markdown
    assert "38.0%" in direct and "24.0%" in direct
    assert direct.index("38.0%") < direct.index("24.0%")  # the model's order
    assert "past fall" in direct and "-38.0%" not in direct  # a loss size, not "fell -38%"
    assert "AAPL is 31.0% of your portfolio." in s["portfolio_relevance"].markdown
    assert "MSFT" not in s["portfolio_relevance"].markdown
    assert "what you hold" in s["what_would_change"].markdown
    assert [x.key for x in ans.sections] == list(SECTION_KEYS)


def test_a_good_choice_answers_in_plain_chinese():
    reply = {"direct_answer": ["E2", "E3"], "what_would_change": ["holdings"]}
    s = body(ask(ZH_Q, "```json\n" + json.dumps(reply) + "\n```"))
    assert "最大回撤" in s["direct_answer"].markdown and "38.0%" in s["direct_answer"].markdown
    assert "AAPL 占您组合的 31.0%。" in s["direct_answer"].markdown
    assert "持仓" in s["what_would_change"].markdown
    assert s["portfolio_relevance"].ai_generated is False  # nothing chosen: standard text
