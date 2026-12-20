"""One ``World`` per test: a clock, a market, a database and an HTTP client."""

from __future__ import annotations

import importlib
import pkgutil
import shutil
import sys
import uuid

import pytest

from backend.tests.acceptance import edges

# Wednesday 08:00 in New York, before the open: Tuesday 8 December is the last
# completed close however a fetch treats "today".
NOW = "2026-12-09T13:00:00Z"
LAST_CLOSE = "2026-12-08"


class World:
    def __init__(self, http, mint, market, db, tmp_path) -> None:
        self.http, self._mint, self.market, self.db = http, mint, market, db
        self._tmp = tmp_path
        self.clock = edges.Clock
        self.user = str(uuid.uuid4())
        self.pid = None

    def book(self, holdings: dict, *, cash=0.0, loan=0.0, contributed=0.0, user=None) -> str:
        """Create (or replace) the signed-in user's active portfolio."""
        self.pid = self.db.portfolio(
            user or self.user,
            holdings=holdings,
            cash_balance=cash,
            margin_loan=loan,
            contributed_capital=contributed,
        )
        return self.pid

    def fresh_market(self) -> None:
        """Forget cached prices, as hours passing would."""
        shutil.rmtree(self._tmp / ".cache", ignore_errors=True)
        for name, module in list(sys.modules.items()):
            if not name.startswith("backend.app") or module is None:
                continue
            for attr, value in list(vars(module).items()):
                if attr in ("reset_cache", "reset_quote_cache", "reset_all") and callable(value):
                    value()
                elif "cache" in attr.lower() and isinstance(value, dict):
                    value.clear()

    def call(self, method: str, path: str, *, user=None, **kw):
        headers = {
            "Authorization": f"Bearer {self._mint(sub=user or self.user)}",
            **kw.pop("headers", {}),
        }
        return self.http.request(method, f"/api/v1{path}", headers=headers, **kw)

    def overview(self, shock=-0.10, pid=None, prices="latest", **kw):
        path = (
            f"/account/overview?expected_portfolio_id={pid or self.pid}"
            f"&shock_pct={shock}&prices={prices}"
        )
        return self.call("GET", path, **kw)

    def compare(self, *plans, shock=-0.10, limit=None, pid=None, user=None, **extra):
        body = {
            "expected_portfolio_id": pid or self.pid,
            "plans": list(plans),
            "shock_pct": shock,
            "loss_limit_usd": limit,
            **extra,
        }
        return self.call("POST", "/account/compare", json=body, user=user)

    def save(self, plan, *, pid=None, user=None, result_id=None, **over):
        body = {
            "expected_portfolio_id": pid or self.pid,
            "receipt": plan["receipt"],
            "confirmed": True,
            **over,
        }
        path = f"/account/compare/{result_id or plan['result_id']}/save"
        return self.call("POST", path, json=body, user=user)

    def saved(self, plan_id, *, pid=None, user=None):
        path = f"/account/plans/{plan_id}?expected_portfolio_id={pid or self.pid}"
        return self.call("GET", path, user=user)

    def review(self, plan_id, *, pid=None, user=None):
        body = {"expected_portfolio_id": pid or self.pid}
        return self.call("POST", f"/account/plans/{plan_id}/review", json=body, user=user)


def _import_everything() -> None:
    """Modules must exist before the clock is frozen, or they would keep it."""
    import backend.app

    for info in pkgutil.walk_packages(backend.app.__path__, "backend.app."):
        try:
            importlib.import_module(info.name)
        except Exception:  # noqa: BLE001 - training-only modules need extra packages
            continue
    importlib.import_module("data_provider")


@pytest.fixture
def world(monkeypatch, tmp_path, mint_token):
    _import_everything()
    import yfinance
    from fastapi.testclient import TestClient

    from backend.app.core.config import reset_settings_cache
    from backend.app.main import create_app
    from backend.app.services.providers import massive_provider
    from libs.auth import client as auth_client
    from libs.auth import portfolios as auth_portfolios

    for name in ("MASSIVE_API_KEY", "FMP_API_KEY", "DEEPSEEK_API_KEY", "ANTHROPIC_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.delenv("MINDMARKET_ALLOWED_ORIGINS", raising=False)
    monkeypatch.setenv("MINDMARKET_ENV", "dev")
    monkeypatch.setenv(
        "MINDMARKET_RISK_RUN_SIGNING_SECRET", "acceptance-signing-secret-" + "x" * 32
    )
    for flag in ("COMPARISON_REPLAY", "COMPARISON_SAVE", "PLAN_HISTORY"):
        monkeypatch.setenv(f"MINDMARKET_{flag}_ENABLED", "true")
    monkeypatch.chdir(tmp_path)  # the daily price cache is a relative directory
    reset_settings_cache()

    market, db = edges.Market(), edges.Database()
    monkeypatch.setattr(yfinance, "download", market.download)
    monkeypatch.setattr(yfinance, "Ticker", market.ticker)
    monkeypatch.setattr(massive_provider, "_get", market.massive_get)
    monkeypatch.setattr(auth_client, "get_supabase", db.client)
    monkeypatch.setattr(auth_portfolios, "get_supabase", db.client)

    with TestClient(create_app(), raise_server_exceptions=False) as http:
        edges.freeze(monkeypatch, NOW)
        w = World(http, mint_token, market, db, tmp_path)
        w.fresh_market()
        yield w
        w.fresh_market()
    edges.Clock.current = None


STOCKS = {"AAA": 100.0, "BBB": 60.0, "CCC": 40.0}


@pytest.fixture
def prices(world):
    """AAA $100, BBB $60, CCC $40 at the last close, SPY for reference."""
    for i, (ticker, price) in enumerate({**STOCKS, "SPY": 500.0}.items(), 1):
        world.market.close(ticker, edges.closes(LAST_CLOSE, price, count=400, wave=i))
    return world.market


@pytest.fixture
def book1(world, prices):
    """AAA $10,000 + BBB $6,000 + CCC $4,000 + $5,000 cash = $25,000, no loan."""
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000)
    return world


@pytest.fixture
def book2(world, prices):
    """Book 1 with a $3,000 loan: net equity $22,000."""
    world.book({t: {"shares": 100} for t in STOCKS}, cash=5000, loan=3000)
    return world


PUT = {
    "asset_type": "option",
    "underlying": "AAA",
    "option_type": "put",
    "option_side": "long",
    "strike": 90.0,
    "expiry": "2027-03-19",
    "contract_multiplier": 100,
    "shares": 1,
    "avg_cost": 2.5,
}


@pytest.fixture
def book3(world, prices):
    """Book 1 plus a protective put with no quote and a stock with no price."""
    holdings = {t: {"shares": 100} for t in STOCKS}
    holdings["AAA270319P00090000"] = dict(PUT)
    holdings["ZZZ"] = {"shares": 50}
    world.book(holdings, cash=5000)
    return world


def data(response) -> dict:
    assert response.status_code == 200, f"{response.status_code}: {response.text[:400]}"
    return response.json()["data"]


def answered(response) -> bool:
    """False when no such route exists, which a refusal must not be mistaken for."""
    if response.status_code == 405:
        return False
    if response.status_code != 404:
        return True
    return response.json()["error"]["message"] != "Resource not found."


def refused(response, *codes: str) -> str:
    """A 4xx with a message and no data. Returns the message."""
    assert 400 <= response.status_code < 500, f"{response.status_code}: {response.text[:400]}"
    assert response.status_code != 401 and answered(response), response.text[:400]
    body = response.json()
    assert body.get("data") is None
    if codes:
        assert body["error"]["code"] in codes, body["error"]
    return body["error"]["message"]
