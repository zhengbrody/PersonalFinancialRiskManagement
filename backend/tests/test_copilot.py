"""The portfolio the Copilot answers about, and the credit gate on a question.

Hermetic: fakes for the portfolio resolver, the price history and the ledger.
"""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest

from backend.app.core.responses import APIError
from backend.app.services.copilot_context import load_positions_and_score


@pytest.fixture(autouse=True)
def neutral_confirmed_risk_profile(monkeypatch):
    from backend.app.services import copilot_preferences

    monkeypatch.setattr(
        copilot_preferences,
        "get_confirmed_strict",
        lambda access_token, user_id: None,
    )


@pytest.fixture
def fake_active_portfolio(monkeypatch):
    """Patch the atomic portfolio context so Copilot never hits Supabase."""

    class _Stub:
        def __init__(self) -> None:
            self.holdings: dict[str, dict] = {}
            self.calls: list[str | None] = []

        def set(self, holdings: dict[str, dict]) -> None:
            self.holdings = holdings

        def __call__(self, access_token=None):
            from libs.auth.active_portfolio import ActivePortfolioContext

            self.calls.append(access_token)
            return ActivePortfolioContext(
                portfolio_id="p1" if self.holdings else None,
                holdings=dict(self.holdings),
                cash_balance=0.0,
                margin_loan=0.0,
                contributed_capital=0.0,
            )

    stub = _Stub()
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(ap, "get_active_portfolio_context", stub)
    return stub


@pytest.fixture
def fake_price_history(monkeypatch):
    """Patch ``backend.app.services.market_data.get_price_history``."""

    class _Stub:
        def __init__(self) -> None:
            self.frame: pd.DataFrame = pd.DataFrame()
            self.calls: list[list[str]] = []

        def set(self, frame: pd.DataFrame) -> None:
            self.frame = frame

        def __call__(self, tickers, *, days=365, cache_provider=None):
            self.calls.append(list(tickers))
            cols = [t for t in tickers if t in self.frame.columns]
            return self.frame[cols] if cols else pd.DataFrame()

    stub = _Stub()
    from backend.app.services import market_data as md

    monkeypatch.setattr(md, "get_price_history", stub)
    return stub


def _make_history(tickers: list[str], days: int = 260) -> pd.DataFrame:
    """Deterministic price history — geometric random walk around 100."""
    rng = np.random.default_rng(7)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=days)
    data: dict[str, np.ndarray] = {}
    for tk in tickers:
        returns = rng.normal(0.0003, 0.01, days)
        data[tk] = 100.0 * np.exp(np.cumsum(returns))
    return pd.DataFrame(data, index=idx)


def _user(sub: str = "user-1", token: str = "token-1"):
    return SimpleNamespace(id=sub, access_token=token, email="a@example.com")


# ── the active portfolio ───────────────────────────────────────────


def test_no_active_portfolio_has_its_own_code(fake_active_portfolio):
    fake_active_portfolio.set({})  # signed in, no holdings
    with pytest.raises(APIError) as exc:
        load_positions_and_score(_user())
    assert (exc.value.status, exc.value.code) == (422, "no_active_portfolio")


def test_no_prices_has_its_own_code(fake_active_portfolio, fake_price_history):
    fake_active_portfolio.set({"SPY": {"shares": 100}})
    with pytest.raises(APIError) as exc:
        load_positions_and_score(_user())
    assert (exc.value.status, exc.value.code) == (422, "no_market_data")


def test_the_callers_own_portfolio_is_read_and_scored(fake_active_portfolio, fake_price_history):
    fake_active_portfolio.set(
        {
            "SPY": {"shares": 100, "avg_cost": 400.0},
            "BND": {"shares": 50, "avg_cost": 70.0},
        }
    )
    fake_price_history.set(_make_history(["BND", "SPY"]))

    positions, score = load_positions_and_score(_user(token="the-callers-token"))

    assert fake_active_portfolio.calls == ["the-callers-token"]
    assert {p.ticker for p in positions} == {"SPY", "BND"}
    assert 0 <= score.overall_score <= 1000


def test_the_score_copilot_reads_has_a_beta(fake_active_portfolio, fake_price_history):
    """Questions about beta and about the market both need one."""
    fake_active_portfolio.set({"SPY": {"shares": 100}})
    fake_price_history.set(_make_history(["SPY"]))
    _, score = load_positions_and_score(_user())
    assert score.metrics.beta_to_benchmark == pytest.approx(1.0)


def test_having_a_beta_never_lowers_what_an_answer_can_support(
    fake_active_portfolio, fake_price_history
):
    """Comparison bands count against an answer's coverage. A band for beta would
    have cost an account with a loan a level of confidence."""
    from backend.app.services import copilot_router as cr

    def coverage(prices, sub):
        fake_price_history.set(prices)
        positions, score = load_positions_and_score(_user(sub))
        shown = cr._score_evidence(score) + cr._risk_reference_evidence(score, positions)
        has_beta = any(e.label == cr._BETA_LABEL for e in shown)
        return has_beta, cr._answer_confidence(shown).critical_coverage

    prices = _make_history(["AAPL", "SPY"])
    fake_active_portfolio.set({"AAPL": {"shares": 100}})
    without, before = coverage(prices[["AAPL"]], "user-without")
    with_beta, after = coverage(prices, "user-with")
    assert (without, with_beta) == (False, True)
    assert after >= before


# ── the credit gate ────────────────────────────────────────────────


def test_a_question_past_the_budget_is_refused_before_a_model_is_built(
    test_client, mint_token, monkeypatch
):
    import backend.app.api.v1.copilot as copilot_api
    import libs.billing.usage as usage

    def deny(user_id, *, email=None, estimated_cost_usd=0.0):
        raise usage.QuotaExceeded(
            kind="credits", plan="free", used=25, limit=25, message="Out of AI credits."
        )

    built: list[int] = []
    monkeypatch.setattr(usage, "check_credits", deny)
    monkeypatch.setattr(copilot_api, "get_llm_callable", lambda: built.append(1))

    resp = test_client.post(
        "/api/v1/copilot/ask",
        json={"message": "diagnose my risk"},
        headers={"Authorization": f"Bearer {mint_token()}"},
    )
    assert resp.status_code == 429
    assert resp.json()["error"]["code"] == "quota_exceeded"
    assert built == []


def test_a_coin_that_is_not_listed_is_never_priced_as_a_stock(
    fake_active_portfolio, fake_price_history
):
    fake_active_portfolio.set(
        {
            "SPY": {"shares": 100},
            "BTC-USD": {"shares": 0.5, "asset_type": "crypto"},
            "FOO-USD": {"shares": 9, "asset_type": "crypto"},
        }
    )
    fake_price_history.set(_make_history(["SPY", "BTC-USD", "FOO-USD"]))
    positions, _ = load_positions_and_score(_user())
    assert fake_price_history.calls == [["BTC-USD", "SPY"], ["SPY"]]
    assert {p.ticker for p in positions} == {"SPY", "BTC-USD"}


def test_a_book_of_unlisted_coins_has_nothing_to_price(fake_active_portfolio, fake_price_history):
    fake_active_portfolio.set({"FOO-USD": {"shares": 9, "asset_type": "crypto"}})
    with pytest.raises(APIError) as exc:
        load_positions_and_score(_user())
    assert (exc.value.status, exc.value.code) == (422, "no_priced_holdings")
    assert fake_price_history.calls == []
