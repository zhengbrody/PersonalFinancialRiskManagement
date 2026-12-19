"""Model-written Copilot text: a figure that exists in the evidence must also be
used for the metric, stock, date, currency and direction the evidence gives it."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from backend.app.schemas.copilot2 import EvidenceItem
from backend.app.services import ai_eval
from backend.app.services import copilot_router as cr

FACTS = [
    ("Health score", "720/1000"),
    ("Today's mix, average past return per year (not the account's gain or loss)", "-12.0%"),
    ("Annual volatility", "22.1%"),
    ("Sharpe ratio", "0.85"),
    ("Max drawdown", "18.0%"),
    ("Daily VaR (95%)", "2.1%"),
    ("Beta to market", "1.10"),
    ("Portfolio value", "$25,000"),
    ("Risk reference — Annual volatility", "0.221 vs 6-12% annualized is a common band (high)"),
    ("AAPL weight in your book", "40.0%"),
    ("MSFT weight in your book", "24.0%"),
    ("Score change (since last snapshot)", "-40 pts"),
    ("↳ Holdings-driven", "+9 pts"),
]


def why(text: str, question: str = "how risky is my portfolio") -> str | None:
    return ai_eval.narrative_problem(text, FACTS, question)


@pytest.mark.parametrize(
    "text",
    [
        "Your health score is 720, with a Sharpe ratio of 0.85.",
        "Volatility is 22.1% a year and the max drawdown was 18.0%.",
        "A 22.1% annual volatility and 18.0% max drawdown describe your own holdings.",
        "Your Daily VaR (95%) is 2.1%, per the MindMarket engine.",
        "Volatility of 22.1% is above the 6-12% reference band.",
        "AAPL is 40.0% of your holdings and MSFT is 24.0%.",
        "The weights are 40.0% in AAPL and 24.0% in MSFT.",
        "Your score fell 40 points since the last snapshot.",
        "Your own changes added 9 points, while the score dropped 40 points overall.",
        "Today's mix lost 12.0% a year on average.",
        "Two of your 5 holdings drive most of the risk.",
        "If you sold AAPL, its 40.0% weight would turn into cash.",
        "We cannot tell you to sell AAPL.",
        "您的夏普比率为 0.85，年化波动率为22.1%，最大回撤18.0%。",
        "AAPL占您持仓的40.0%。自上次以来评分下降了40分。",
        "如果卖出 AAPL，现金会增加。",
    ],
)
def test_a_correct_sentence_passes(text):
    assert why(text) is None


@pytest.mark.parametrize(
    "text, code",
    [
        # right number, wrong metric
        ("Your max drawdown was 22.1%.", "metric"),
        ("Your volatility is only 18.0%.", "metric"),
        ("Sharpe is 1.10.", "metric"),
        ("An 18.0% annual volatility is mild.", "metric"),
        ("您的最大回撤为22.1%。", "metric"),
        ("The conditional VaR is 2.1%.", "metric"),
        # the reference band shown as the user's own figure
        ("Your volatility is 12%.", "metric"),
        # small whole numbers are still figures next to a metric
        ("Your beta is 3.", "metric"),
        ("您的条件在险价值为2.1%。", "metric"),  # the 2.1% is VaR, not CVaR
        ("Your score moved 7 points.", "number"),
        # right number, wrong stock, or a stock nobody computed
        ("MSFT is 40.0% of your holdings.", "symbol"),
        ("SGOV would steady this portfolio.", "symbol"),
        ("持有TSLA让组合更集中。", "symbol"),
        # wrong date, wrong currency
        ("As of 2025-03-01 your volatility is 22.1%.", "date"),
        ("Since March 3, 2024 the Sharpe ratio is 0.85.", "date"),
        ("This looks like 2008 again.", "date"),
        ("Your portfolio value is €25,000.", "currency"),
        ("您的组合市值为 25,000元。", "currency"),
        # reversed direction
        ("Your score rose 40 points.", "direction"),
        ("Today's mix gained 12.0% a year.", "direction"),
        ("Your own changes cost 9 points.", "direction"),
        ("自上次以来评分上升了40分。", "direction"),
        # a trade in other words
        ("Trim AAPL before the next report.", "trade"),
        ("Sell 20 shares to raise cash.", "trade"),
        ("Consider selling some of it.", "trade"),
        ("You should really reduce $2,000 of AAPL.", "trade"),
        ("可以卖出一部分AAPL。", "trade"),
    ],
)
def test_a_misused_figure_or_a_trade_is_dropped(text, code):
    assert why(text) == code


def test_a_number_from_the_question_passes_only_as_the_users_own_assumption():
    question = "My beta is 3 and I have ¥500,000, right?"
    assert why("You provided a beta of 3, which the evidence cannot verify.", question) is None
    assert why("The ¥500,000 you provided cannot be verified.", question) is None
    assert why("Your beta is 3.", question) == "metric"
    assert why("Your account holds ¥500,000.", question) == "currency"


def test_the_router_drops_only_the_bad_section(monkeypatch):
    evidence = [EvidenceItem(label=k, value=v, source="engine") for k, v in FACTS]
    monkeypatch.setattr(cr, "_gather", lambda *a, **k: (evidence, 1.0))
    reply = (
        "**Direct answer**\nYour max drawdown was 22.1%.\n\n"
        "**Why this matters for your portfolio**\nYour volatility is 22.1%.\n\n"
        "**What would change this conclusion**\nSell 20 shares and look again."
    )
    ans = cr.answer(
        "how risky is my portfolio", user=SimpleNamespace(), llm_callable=lambda **_: reply
    )
    written = {s.key: s.ai_generated for s in ans.sections}
    assert written["portfolio_relevance"] is True
    assert written["direct_answer"] is False
    assert written["what_would_change"] is False
    assert "drawdown was 22.1%" not in ans.answer_markdown
    assert "Sell 20" not in ans.answer_markdown
