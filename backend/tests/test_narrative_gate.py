"""Copilot text: each figure stands next to its own metric, stock, currency and
direction, because the server writes the sentence. What a model writes is dropped."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from backend.app.schemas.copilot2 import EvidenceItem
from backend.app.services import copilot_router as cr

FACTS = [
    ("Health score", "720/1000"),
    ("Today's mix, average past return per year (not the account's gain or loss)", "-12.0%"),
    ("Annual volatility", "22.1%"),
    ("Sharpe ratio", "0.85"),
    ("Max drawdown", "18.0%"),
    ("Daily VaR (95%)", "2.1%"),
    (cr._BETA_LABEL, "1.10"),
    ("Portfolio value", "$25,000"),
    ("Risk reference — Annual volatility", "22.1% vs 6-12% annualized is a common band (high)"),
    ("Risk reference — Daily VaR (95%)", "2.1% vs 1-2% a day is a common limit (above it)"),
    ("Risk reference — Largest position (AAPL)", "82.2% vs names near 5-10% (above it)"),
    ("AAPL weight in your book", "40.0%"),
    ("MSFT weight in your book", "24.0%"),
    ("Score change (since last snapshot)", "-40 pts"),
    ("↳ Holdings-driven", "+9 pts"),
    ("TSLA in your book", "not held"),
    ("NVDA Revenue CAGR", "35.0%"),
]


def ask(question: str, monkeypatch, reply: str):
    evidence = [EvidenceItem(label=k, value=v, source="engine") for k, v in FACTS]
    monkeypatch.setattr(cr, "_gather", lambda *a, **k: (evidence, 1.0))
    return cr.answer(question, user=SimpleNamespace(), llm_callable=lambda **_: reply)


@pytest.mark.parametrize(
    "row, en, zh",
    [
        ("Health score", "score is 720/1000", "评分为 720/1000"),
        ("Today's mix", "returned -12.0% a year", "平均每年回报为 -12.0%"),
        ("Annual volatility", "by about 22.1% (volatility)", "22.1%（年化波动率）"),
        ("Sharpe ratio", "unit of risk, is 0.85", "夏普比率为 0.85"),
        ("Max drawdown", "from a high was 18.0% (max drawdown)", "18.0%（最大回撤）"),
        ("Daily VaR (95%)", "the loss is 2.1% or more", "达到或超过 2.1%（95% 日 VaR）"),
        ("Beta to market", "market is 1.10, with any loan and cash", "贝塔为 1.10（含融资"),
        ("Portfolio value", "used here is $25,000", "组合市值为 $25,000"),
        ("AAPL weight", "AAPL is 40.0% of your portfolio", "AAPL 占您组合的 40.0%"),
        ("MSFT weight", "MSFT is 24.0% of your portfolio", "MSFT 占您组合的 24.0%"),
        ("Score change", "changed by -40 pts", "变化为 -40 pts"),
        # A label without its own sentence still names what the figure is.
        ("Risk reference — Annual", "Your yearly swing is about 22.1%. A", "年化波动约为 22.1%。"),
        ("Risk reference — Daily", "(one day in twenty) is 2.1% or more.", "会亏损 2.1% 或更多。"),
        (
            "Risk reference — Largest",
            "AAPL, your largest holding, is 82.2% of your invested money",
            "您最大的持仓 AAPL 占投资金额的 82.2%。",
        ),
        ("↳ Holdings-driven", "Your own changes account for +9 pts", "您的调仓带来 +9 pts"),
        ("TSLA", "You do not hold TSLA.", "您没有持有 TSLA。"),
        ("NVDA Revenue", "NVDA: Sales changed by 35.0% a year", "NVDA：营收平均每年变化 35.0%。"),
    ],
)
def test_a_chosen_figure_keeps_its_metric_stock_and_sign(monkeypatch, row, en, zh):
    number = next(i for i, (label, _) in enumerate(FACTS, 1) if label.startswith(row))
    reply = json.dumps({"direct_answer": [f"E{number}"]})
    for question, expected in (("how risky is my portfolio", en), ("我的组合风险高吗？", zh)):
        direct = ask(question, monkeypatch, reply).sections[0]
        assert direct.ai_generated is True
        assert expected in direct.markdown


@pytest.mark.parametrize(
    "text",
    [
        # right number, wrong metric
        "Your max drawdown was 22.1%.",
        "Your volatility is only 18.0%.",
        "Sharpe is 1.10.",
        "An 18.0% annual volatility is mild.",
        "您的最大回撤为22.1%。",
        "The conditional VaR is 2.1%.",
        # the reference band shown as the user's own figure
        "Your volatility is 12%.",
        # small whole numbers are still figures next to a metric
        "Your beta is 3.",
        "您的条件在险价值为2.1%。",  # the 2.1% is VaR, not CVaR
        "Your score moved 7 points.",
        # right number, wrong stock, or a stock nobody computed
        "MSFT is 40.0% of your holdings.",
        "SGOV would steady this portfolio.",
        "持有TSLA让组合更集中。",
        # wrong date, wrong currency
        "As of 2025-03-01 your volatility is 22.1%.",
        "Since March 3, 2024 the Sharpe ratio is 0.85.",
        "This looks like 2008 again.",
        "Your portfolio value is €25,000.",
        "您的组合市值为 25,000元。",
        # reversed direction
        "Your score rose 40 points.",
        "Today's mix gained 12.0% a year.",
        "Your own changes cost 9 points.",
        "自上次以来评分上升了40分。",
        # a trade in other words
        "Trim AAPL before the next report.",
        "Sell 20 shares to raise cash.",
        "Consider selling some of it.",
        "You should really reduce $2,000 of AAPL.",
        "可以卖出一部分AAPL。",
    ],
)
def test_a_misused_figure_or_a_trade_is_dropped(monkeypatch, text):
    heads = ("Direct answer", "直接回答", "What would change this conclusion")
    prose = "\n\n".join(f"**{h}**\n{text}" for h in heads)
    mixed = json.dumps({"direct_answer": ["E1", text], "what_would_change": text})
    for reply in (prose, mixed):
        ans = ask("how risky is my portfolio", monkeypatch, reply)
        assert text not in ans.answer_markdown
        assert ans.data_only is True
