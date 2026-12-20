"""Tests for the macro-news + per-holding AI-sentiment endpoints.

Hermetic: the RSS aggregator, yfinance headline fetch, LLM seam, active
portfolio, and quota gate are all monkeypatched.
"""

from __future__ import annotations

import json

import pytest


@pytest.fixture(autouse=True)
def _reset_caches():
    from backend.app.services import market_news, market_sentiment

    market_news.reset_cache()
    market_sentiment.reset_cache()
    yield
    market_news.reset_cache()
    market_sentiment.reset_cache()


def _auth(mint_token):
    return {"Authorization": f"Bearer {mint_token()}"}


# ── news (public) ───────────────────────────────────────────────────


def test_news_public_and_shaped(test_client, monkeypatch):
    import market_intelligence as mi

    monkeypatch.setattr(
        mi,
        "get_all_macro_news",
        lambda max_items=30: [
            {
                "source": "Reuters",
                "title": "Fed holds rates",
                "link": "http://x",
                "published": "t",
                "summary": "s",
            },
            {
                "source": "Yahoo Finance (SPY)",
                "title": "Stocks drift after Fed decision",
                "link": "http://y",
                "published": "t",
                "summary": "s",
            },
            {
                "source": "",
                "title": "",
                "link": "",
                "published": "",
                "summary": "",
            },  # dropped (no title)
        ],
    )
    resp = test_client.get("/api/v1/macro/news")
    assert resp.status_code == 200, resp.json()
    data = resp.json()["data"]
    items = data["items"]
    assert len(items) == 2
    assert items[0]["title"] == "Fed holds rates"
    sources = data["sources"]
    assert {s["label"] for s in sources} == {"Reuters", "Yahoo Finance"}
    assert any(s["role"] == "fallback" and s["provider"] == "yfinance" for s in sources)


def test_news_fail_soft(test_client, monkeypatch):
    import market_intelligence as mi

    def boom(max_items=30):
        raise RuntimeError("rss down")

    monkeypatch.setattr(mi, "get_all_macro_news", boom)
    resp = test_client.get("/api/v1/macro/news")
    assert resp.status_code == 200
    assert resp.json()["data"]["items"] == []
    assert resp.json()["data"]["sources"] == []


# ── sentiment (authed + credit-gated) ───────────────────────────────


@pytest.fixture
def fake_active(monkeypatch):
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(
        ap,
        "get_active_holdings",
        lambda access_token=None: {"NVDA": {"shares": 1}, "MSFT": {"shares": 1}},
    )


@pytest.fixture
def fake_headlines(monkeypatch):
    from backend.app.services import market_sentiment as ms

    monkeypatch.setattr(
        ms, "_fetch_headlines", lambda t: [f"{t} beats earnings", f"{t} raises guidance"]
    )


@pytest.fixture
def allow_credits(monkeypatch):
    import libs.billing.usage as usage

    monkeypatch.setattr(usage, "check_credits", lambda *a, **k: {"ok": True})
    monkeypatch.setattr(usage, "record_event", lambda *a, **k: None)


def test_sentiment_requires_bearer(test_client):
    assert test_client.post("/api/v1/market/sentiment").status_code == 401


@pytest.fixture
def scan(test_client, mint_token, fake_active, fake_headlines, allow_credits, monkeypatch):
    """Run one scan with the given model answer and return its rows by ticker."""
    from backend.app.services import llm_client

    def run(answer=None, *, llm="answer"):
        call = None if llm is None else (lambda **_: answer)
        monkeypatch.setattr(llm_client, "get_llm_callable", lambda *a, **k: call)
        resp = test_client.post("/api/v1/market/sentiment", headers=_auth(mint_token))
        assert resp.status_code == 200, resp.json()
        data = resp.json()["data"]
        return data["ai_generated"], {row["ticker"]: row for row in data["sentiments"]}

    return run


def test_without_a_model_nothing_is_scored(scan):
    """It used to answer 50 "Neutral", a number nothing had measured."""
    ai_generated, rows = scan(llm=None)
    assert ai_generated is False
    assert set(rows) == {"NVDA", "MSFT"}
    for ticker, row in rows.items():
        assert row["score"] is None
        assert row["label"] == "Not scored"
        assert row["narrative"] == "Scoring is not available right now."
        assert row["headlines"] == [f"{ticker} beats earnings", f"{ticker} raises guidance"]


@pytest.mark.parametrize(
    "answer",
    [
        "Very bullish!",
        "{}",
        '{"score": "high"}',
        '{"score": "78"}',
        '{"score": true}',
        '{"score": 140}',
        '{"score": -1}',
        '{"score": NaN}',
        "[78]",
        "",
        None,
    ],
)
def test_an_unusable_answer_is_not_a_score(scan, answer):
    ai_generated, rows = scan(answer)
    assert ai_generated is False
    assert rows["NVDA"]["score"] is None
    assert rows["NVDA"]["label"] == "Not scored"
    assert rows["NVDA"]["narrative"] == "The scoring gave no usable answer."


def test_the_models_own_words_never_reach_the_user(scan):
    ai_generated, rows = scan(
        '{"score": 78, "label": "Strong buy", "narrative": "Buy before it doubles to $400."}'
    )
    assert ai_generated is True
    row = rows["NVDA"]
    assert (row["score"], row["label"], row["narrative"]) == (78, "Bullish", "")
    assert row["headlines"] == ["NVDA beats earnings", "NVDA raises guidance"]
    assert "Buy" not in json.dumps(rows) and "400" not in json.dumps(rows)


@pytest.mark.parametrize(
    "found, reason",
    [([], "No recent headlines found."), (None, "The headlines could not be loaded.")],
)
def test_no_headlines_means_no_model_call(monkeypatch, found, reason):
    from backend.app.services import market_sentiment as ms

    monkeypatch.setattr(ms, "_fetch_headlines", lambda t: found)
    calls = []
    (row,) = ms.score_portfolio_sentiment(
        ["NVDA"], llm_callable=lambda **kw: calls.append(kw) or '{"score": 90}'
    )
    assert calls == []
    assert (row["score"], row["narrative"], row["headlines"]) == (None, reason, [])


def test_a_failed_headline_request_is_not_an_empty_news_day(monkeypatch):
    import yfinance as yf

    from backend.app.services import market_sentiment as ms

    class Down:
        def __init__(self, ticker):
            raise RuntimeError("no route")

    monkeypatch.setattr(yf, "Ticker", Down)
    assert ms._fetch_headlines("NVDA") is None


def test_one_failure_does_not_keep_the_others_waiting(monkeypatch, fake_headlines):
    """A score is kept for half an hour, a failure for a minute, each ticker
    on its own."""
    from backend.app.services import market_sentiment as ms

    now = [1000.0]
    monkeypatch.setattr(ms.time, "monotonic", lambda: now[0])
    asked: list[str] = []
    broken = {"MSFT"}

    def llm(*, prompt, **_):
        ticker = "MSFT" if "MSFT" in prompt else "NVDA"
        asked.append(ticker)
        if ticker in broken:
            raise RuntimeError("timeout")
        return '{"score": 70}'

    first = ms.score_portfolio_sentiment(["NVDA", "MSFT"], llm_callable=llm)
    assert [r["score"] for r in first] == [70, None]
    assert first[1]["narrative"] == "The scoring did not answer."

    asked.clear()
    now[0] += 30
    ms.score_portfolio_sentiment(["NVDA", "MSFT"], llm_callable=llm)
    assert asked == []  # neither is asked again straight away

    now[0] += 60
    broken.clear()
    later = ms.score_portfolio_sentiment(["MSFT", "NVDA"], llm_callable=llm)
    assert asked == ["MSFT"]
    assert [r["score"] for r in later] == [70, 70]


def test_a_scan_without_a_model_does_not_block_the_next_one(monkeypatch, fake_headlines):
    from backend.app.services import market_sentiment as ms

    assert ms.score_portfolio_sentiment(["NVDA"])[0]["score"] is None
    (row,) = ms.score_portfolio_sentiment(["NVDA"], llm_callable=lambda **_: '{"score": 55}')
    assert row["score"] == 55


def test_sentiment_quota_exceeded(test_client, mint_token, fake_active, monkeypatch):
    import libs.billing.usage as usage

    def deny(*a, **k):
        raise usage.QuotaExceeded(
            kind="credits", plan="free", used=25, limit=25, message="out of credits"
        )

    monkeypatch.setattr(usage, "check_credits", deny)
    resp = test_client.post("/api/v1/market/sentiment", headers=_auth(mint_token))
    assert resp.status_code == 429


def test_sentiment_empty_portfolio(test_client, mint_token, monkeypatch):
    import libs.auth.active_portfolio as ap

    monkeypatch.setattr(ap, "get_active_holdings", lambda access_token=None: {})
    resp = test_client.post("/api/v1/market/sentiment", headers=_auth(mint_token))
    assert resp.status_code == 200
    assert resp.json()["data"]["sentiments"] == []


def test_only_the_calls_that_ran_are_charged(
    test_client, mint_token, fake_active, fake_headlines, allow_credits, monkeypatch
):
    import libs.billing.usage as usage
    from backend.app.services import llm_client

    rows = []
    monkeypatch.setattr(usage, "record_event", lambda uid, kind, **kw: rows.append((kind, kw)))

    def served(*a, **k):
        used: list[str] = []

        def call(*, prompt, system, max_tokens, temperature):
            used.append("deepseek-v4-flash")
            return '{"score": 60}'

        return llm_client._metered("deepseek", call, used)

    monkeypatch.setattr(llm_client, "get_llm_callable", served)
    for _ in range(2):  # the second scan is answered from the cache
        resp = test_client.post("/api/v1/market/sentiment", headers=_auth(mint_token))
        assert resp.status_code == 200
    ((kind, row),) = rows
    assert kind == "analysis" and row["model"] == "deepseek-v4-flash" and row["cost_usd"] > 0
    assert row["tokens_in"] == 2 * 300


def test_headlines_that_could_not_be_read_are_asked_for_again_soon(monkeypatch):
    import market_intelligence as mi
    from backend.app.services import market_news

    now = [1000.0]
    monkeypatch.setattr(market_news.time, "monotonic", lambda: now[0])
    market_news.reset_cache()
    monkeypatch.setattr(mi, "get_all_macro_news", lambda max_items=30: [])
    assert market_news.get_macro_news()["items"] == []
    monkeypatch.setattr(mi, "get_all_macro_news", lambda max_items=30: [{"title": "Back"}])
    now[0] += 90
    assert [i["title"] for i in market_news.get_macro_news()["items"]] == ["Back"]
    market_news.reset_cache()
