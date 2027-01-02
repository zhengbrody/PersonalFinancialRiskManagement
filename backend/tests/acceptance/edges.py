"""Stand-ins for the outside world: the clock, yfinance, Massive and PostgREST.

Nothing inside the app is replaced. The app is driven over HTTP and these edges
behave as the real services do (an exclusive ``end`` date, UTC minute bars,
row-level security by token, the checks of migration 0015), so the tests do not
depend on how the app is organised.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import uuid
from types import SimpleNamespace

import jwt
import numpy as np
import pandas as pd

UTC = dt.timezone.utc
_DATETIME, _DATE = dt.datetime, dt.date
_PD_NOW = pd.Timestamp.now

NYSE_HOLIDAYS = {
    "2025-01-01", "2025-01-20", "2025-02-17", "2025-04-18", "2025-05-26", "2025-06-19",
    "2025-07-04", "2025-09-01", "2025-11-27", "2025-12-25", "2026-01-01", "2026-01-19",
    "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03", "2026-09-07",
    "2026-11-26", "2026-12-25",
}  # fmt: skip


def sessions(end: str, count: int = 320) -> list[str]:
    """The last ``count`` New York trading days up to and including ``end``."""
    days = pd.bdate_range(end=end, periods=count + 30).strftime("%Y-%m-%d")
    return [d for d in days if d not in NYSE_HOLIDAYS][-count:]


def closes(end: str, *tail: float, count: int = 320, wave: int = 1) -> dict[str, float]:
    """Calm, repeatable closes whose last values are exactly ``tail``."""
    days = sessions(end, count)
    path = tail[0] * np.exp(0.008 * np.sin(np.arange(count) * (0.9 + 0.37 * wave)))
    out = dict(zip(days, path.tolist()))
    out.update(zip(days[-len(tail) :], tail))
    return out


# ── clock ──────────────────────────────────────────────────────────


class Clock:
    """The time the app sees. Naive local time is UTC, as in the container."""

    current: dt.datetime | None = None

    @classmethod
    def now(cls) -> dt.datetime:
        return cls.current or _DATETIME.now(UTC)

    @classmethod
    def set(cls, iso: str) -> None:
        cls.current = _DATETIME.fromisoformat(iso.replace("Z", "+00:00"))

    @classmethod
    def advance(cls, **delta) -> None:
        cls.current = cls.now() + dt.timedelta(**delta)


class _AnyDatetime(type):
    def __instancecheck__(cls, obj):
        return isinstance(obj, _DATETIME)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, _DATETIME)


class _AnyDate(type):
    def __instancecheck__(cls, obj):
        return isinstance(obj, _DATE)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, _DATE)


class FakeDatetime(_DATETIME, metaclass=_AnyDatetime):
    @classmethod
    def now(cls, tz=None):
        stamp = Clock.now().astimezone(tz or UTC)
        return stamp if tz else stamp.replace(tzinfo=None)

    @classmethod
    def utcnow(cls):
        return Clock.now().astimezone(UTC).replace(tzinfo=None)

    @classmethod
    def today(cls):
        return cls.now()


class FakeDate(_DATE, metaclass=_AnyDate):
    @classmethod
    def today(cls):
        return Clock.now().astimezone(UTC).date()


def freeze(monkeypatch, iso: str) -> None:
    Clock.set(iso)

    def stamp(_cls, tz=None):
        now = pd.Timestamp(Clock.now())
        return now.tz_convert(tz) if tz else now.tz_convert("UTC").tz_localize(None)

    monkeypatch.setattr(pd.Timestamp, "now", classmethod(stamp))
    monkeypatch.setattr(pd.Timestamp, "today", classmethod(stamp))
    monkeypatch.setattr(dt, "datetime", FakeDatetime)
    monkeypatch.setattr(dt, "date", FakeDate)
    ours = ("backend.app", "libs.", "engine", "domain", "data_provider", "risk_engine")
    for name, module in list(sys.modules.items()):
        if not name.startswith(ours) or module is None:
            continue
        for attr, value in list(vars(module).items()):
            if value is _DATETIME:
                monkeypatch.setattr(module, attr, FakeDatetime)
            elif value is _DATE:
                monkeypatch.setattr(module, attr, FakeDate)


# ── yfinance and Massive ───────────────────────────────────────────


class Market:
    def __init__(self) -> None:
        self.daily: dict[str, pd.Series] = {}
        self.quotes: dict[str, list[tuple[str, float]]] = {}
        self.chains: dict[tuple[str, str], list[dict]] = {}
        self.massive: dict[str, dict[str, float]] = {}
        self.dividends: dict[str, tuple[str, float]] = {}
        self.downloads = 0
        self.minute_downloads = 0

    def close(self, ticker: str, bars: dict[str, float] | list[tuple[str, float]]) -> None:
        pairs = list(bars.items()) if isinstance(bars, dict) else list(bars)
        self.daily[ticker] = pd.Series(
            [p for _, p in pairs], index=pd.DatetimeIndex([d for d, _ in pairs]), dtype=float
        )

    def add_close(self, day: str, **prices: float) -> None:
        for ticker, price in prices.items():
            bars = {d.strftime("%Y-%m-%d"): p for d, p in self.daily[ticker].items()}
            self.close(ticker, {**bars, day: price})

    def quote(self, ticker: str, iso: str, price: float) -> None:
        self.quotes.setdefault(ticker, []).append((iso, price))

    def option(self, underlying: str, expiry: str, kind: str, strike: float, **row) -> None:
        self.chains.setdefault((underlying, expiry), []).append(
            {"kind": kind, "strike": strike, **row}
        )

    def dividend(self, ticker: str, ex_day: str, amount: float) -> None:
        self.dividends[ticker] = (ex_day, amount)

    def _less_dividends(self, ticker: str, bars: pd.Series) -> pd.Series:
        """Yahoo's adjusted close: days before a dividend are scaled down by it."""
        if ticker not in self.dividends:
            return bars
        ex_day, amount = self.dividends[ticker]
        before = bars.index < pd.Timestamp(ex_day)
        return bars.where(~before, bars * (1 - amount / bars[before].iloc[-1]))

    # -- yfinance surface --------------------------------------------------

    def _series(self, ticker, interval, start, end, period) -> pd.Series:
        if interval.endswith(("m", "h")):
            rows = self.quotes.get(ticker, [])
            index = pd.DatetimeIndex([pd.Timestamp(t).tz_convert("UTC") for t, _ in rows])
            return pd.Series([p for _, p in rows], index=index, dtype=float)
        bars = self.daily.get(ticker, pd.Series(dtype=float, index=pd.DatetimeIndex([])))
        bars = bars[bars.index <= pd.Timestamp(Clock.now().date())]
        if start is not None:
            bars = bars[bars.index >= pd.Timestamp(str(start)[:10])]
        if end is not None:  # yfinance: the end date is not included
            bars = bars[bars.index < pd.Timestamp(str(end)[:10])]
        if start is None and period and period.endswith("d"):
            bars = bars.iloc[-int(period[:-1]) :]
        return bars

    def download(
        self, tickers, start=None, end=None, period=None, interval="1d", auto_adjust=True, **kw
    ):
        self.downloads += 1
        self.minute_downloads += interval != "1d"
        self.adjusted = getattr(self, "adjusted", {})
        names = tickers.replace(",", " ").split() if isinstance(tickers, str) else list(tickers)
        parts = {}
        for ticker in names:
            bars = self._series(ticker, interval, start, end, period)
            if bars.empty:
                continue
            adjusted = bars
            if interval == "1d":
                self.adjusted[ticker] = auto_adjust  # True: dividends are in the price
                adjusted = self._less_dividends(ticker, bars)
            shown = adjusted if auto_adjust else bars
            fields = {k: shown for k in ("Open", "High", "Low", "Close")}
            fields["Volume"] = pd.Series(1_000_000, index=bars.index)
            if not auto_adjust:
                fields["Adj Close"] = adjusted
            frame = pd.DataFrame(fields)
            if kw.get("multi_level_index", True) or len(names) > 1:
                frame.columns = pd.MultiIndex.from_tuples(
                    [(c, ticker) for c in frame.columns], names=["Price", "Ticker"]
                )
            parts[ticker] = frame
        if not parts:
            return pd.DataFrame()
        return next(iter(parts.values())) if len(parts) == 1 else pd.concat(parts.values(), axis=1)

    def ticker(self, symbol: str):
        market = self

        class _Ticker:
            info: dict = {}
            fast_info: dict = {}
            options = tuple(e for u, e in market.chains if u == symbol)

            def history(self, period=None, interval="1d", start=None, end=None, **_):
                bars = market._series(symbol, interval, start, end, period or "30d")
                return pd.DataFrame({"Close": bars, "Volume": 1_000_000})

            def option_chain(self, expiry):
                rows = market.chains.get((symbol, expiry))
                if not rows:
                    raise ValueError(f"Expiration {expiry} cannot be found")
                frames = {}
                for kind in ("call", "put"):
                    frames[kind] = pd.DataFrame(
                        [
                            {
                                "contractSymbol": f"{symbol}{kind}{r['strike']}",
                                "strike": r["strike"],
                                "bid": r.get("bid", 0.0),
                                "ask": r.get("ask", 0.0),
                                "lastPrice": r.get("last", 0.0),
                                "impliedVolatility": r.get("iv", 0.3),
                                "openInterest": 100,
                                "volume": 10,
                                "lastTradeDate": pd.Timestamp(Clock.now()),
                            }
                            for r in rows
                            if r["kind"] == kind
                        ]
                    )
                return SimpleNamespace(calls=frames["call"], puts=frames["put"])

        return _Ticker()

    # -- Massive surface ---------------------------------------------------

    def massive_get(self, path: str, params=None):
        ticker = path.split("/ticker/")[-1].split("/")[0]
        rows = [
            {"t": int(pd.Timestamp(d, tz="America/New_York").timestamp() * 1000), "c": p}
            for d, p in self.massive.get(ticker, {}).items()
        ]
        return {"status": "OK", "results": rows}


# ── PostgREST ──────────────────────────────────────────────────────


class DBError(Exception):
    pass


class Database:
    """Tables with per-user row security, and the RPC of migration 0015."""

    def __init__(self) -> None:
        self.rows: dict[str, list[dict]] = {}
        self.lose_response = False

    def table(self, name: str) -> list[dict]:
        return self.rows.setdefault(name, [])

    def client(self, access_token=None):
        return _Client(self, access_token)

    def portfolio(self, user: str, pid: str | None = None, **fields) -> str:
        pid = pid or str(uuid.uuid4())
        self.table("portfolios").append(
            {
                "id": pid,
                "user_id": user,
                "name": "Acceptance book",
                "holdings": {},
                "cash_balance": 0.0,
                "margin_loan": 0.0,
                "contributed_capital": 0.0,
                "is_default": True,
                "comparison_revision": str(uuid.uuid4()),
                "created_at": "2026-01-02T00:00:00+00:00",
                "updated_at": "2026-01-02T00:00:00+00:00",
                **fields,
            }
        )
        return pid

    def edit(self, pid: str, **fields) -> None:
        row = next(r for r in self.table("portfolios") if r["id"] == pid)
        row.update(fields, comparison_revision=str(uuid.uuid4()))


class _Client:
    def __init__(self, db: Database, token: str | None) -> None:
        self.db = db
        self.uid = jwt.decode(token, options={"verify_signature": False})["sub"] if token else None

    def table(self, name):
        return _Query(self.db, self.uid, name)

    from_ = table

    def rpc(self, name, params=None):
        return SimpleNamespace(execute=lambda: self._rpc(name, params or {}))

    def _rpc(self, name, params):
        if name != "confirm_copilot_comparison":
            raise DBError(f"PGRST202 could not find the function public.{name} in the schema cache")
        data = [dict(_confirm(self.db, self.uid, params["p_record"], params["p_signature"]))]
        if self.db.lose_response:
            raise DBError("connection reset by peer")
        return SimpleNamespace(data=data)


def _confirm(db: Database, uid: str, record: str, signature: str) -> dict:
    """supabase/migrations/0015_comparison_confirmations.sql, line by line."""
    proof = json.loads(record)
    snap = json.loads(proof["receipt"]["record"])
    result = snap["result"]
    book, rid = proof["portfolio_id"], proof["plan_id"]
    if (
        len(record.encode()) > 768000
        or not {proof["user_id"], snap["user_id"]} == {uid}
        or not {snap["account"]["portfolio_id"], result["portfolio_id"]} == {book}
        or result["result_id"] != rid
        or not re.fullmatch("[a-f0-9]{64}", signature)
    ):
        raise DBError("comparison_conflict")
    for prior in db.table("comparison_confirmations"):
        if prior["plan_id"] == rid:
            same = json.loads(prior["record"])["receipt"]["record"] == proof["receipt"]["record"]
            if not same or prior["portfolio_id"] != book:
                raise DBError("comparison_conflict")
            return prior
    owned = [p for p in db.table("portfolios") if p["user_id"] == uid]
    current = next((p for p in owned if p["id"] == book), None)
    if current is None or current["comparison_revision"] != snap["portfolio_revision"]:
        raise DBError("comparison_stale")
    active = max(owned, key=lambda p: (p["is_default"], p["created_at"]))
    now = Clock.now()
    captured = pd.Timestamp(snap["captured_at"])
    confirmed = pd.Timestamp(proof["confirmed_at"])
    if (
        active["id"] != book
        or not now - dt.timedelta(minutes=15) <= captured <= now
        or not captured <= confirmed <= now
        or confirmed < now - dt.timedelta(seconds=60)
    ):
        raise DBError("comparison_stale")
    if any(p["id"] == rid for p in db.table("risk_plans")):
        raise DBError("comparison_conflict")
    assumptions = result.get("assumptions")
    if not isinstance(assumptions, dict) or assumptions.get("ticker") is None:
        raise DBError('null value in column "title" of relation "risk_plans" violates not-null')
    stamp = now.isoformat()
    db.table("risk_plans").append(
        {
            "id": rid,
            "user_id": uid,
            "portfolio_id": book,
            "title": "Test reducing " + str(assumptions["ticker"])[:12],
            "status": "draft",
            "source": "copilot",
            "hypothesis": "User-confirmed hypothetical comparison. No execution or holdings change.",
            "baseline": {"captured_comparison": result.get("baseline")},
            "proposed_changes": assumptions,
            "expected_impact": {"captured_comparison": result.get("candidate")},
            "data_confidence": {"calculation_id": rid},
            "review_at": None,
            "created_at": stamp,
            "updated_at": stamp,
        }
    )
    row = {
        "plan_id": rid,
        "user_id": uid,
        "portfolio_id": book,
        "record": record,
        "signature": signature,
    }
    db.table("comparison_confirmations").append(row)
    return row


class _Query:
    def __init__(self, db: Database, uid: str | None, name: str) -> None:
        self.db, self.uid, self.name = db, uid, name
        self.op, self.payload, self.columns = "select", None, "*"
        self.tests: list = []
        self.sorts: list[tuple[str, bool]] = []
        self.bounds: tuple[int, int | None] = (0, None)
        self.one = False

    def select(self, *columns, **_):
        self.columns = ",".join(columns) or "*"
        return self

    def insert(self, payload, **_):
        self.op, self.payload = "insert", payload
        return self

    def upsert(self, payload, on_conflict="id", ignore_duplicates=False, **_):
        self.op, self.payload = "upsert", payload
        self.keys, self.ignore = on_conflict.split(","), ignore_duplicates
        return self

    def update(self, payload, **_):
        self.op, self.payload = "update", payload
        return self

    def delete(self, **_):
        self.op = "delete"
        return self

    def _where(self, column, test):
        self.tests.append((column, test))
        return self

    def eq(self, c, v):
        return self._where(c, lambda x: str(x) == str(v))

    def neq(self, c, v):
        return self._where(c, lambda x: x != v)

    def gt(self, c, v):
        return self._where(c, lambda x: x is not None and x > v)

    def gte(self, c, v):
        return self._where(c, lambda x: x is not None and x >= v)

    def lt(self, c, v):
        return self._where(c, lambda x: x is not None and x < v)

    def lte(self, c, v):
        return self._where(c, lambda x: x is not None and x <= v)

    def in_(self, c, values):
        return self._where(c, lambda x: x in values)

    def is_(self, c, v):
        return self._where(c, lambda x: x is None if v in (None, "null") else x is v)

    def order(self, column, desc=False, **_):
        self.sorts.append((column, desc))
        return self

    def limit(self, n, **_):
        self.bounds = (self.bounds[0], n)
        return self

    def range(self, first, last, **_):
        self.bounds = (first, last - first + 1)
        return self

    def single(self):
        self.one = True
        return self

    maybe_single = single

    def _visible(self) -> list[dict]:
        rows = [r for r in self.db.table(self.name) if r.get("user_id") == self.uid]
        return [r for r in rows if all(t(r.get(c)) for c, t in self.tests)]

    def _insert(self, row: dict) -> dict:
        if row.get("user_id", self.uid) != self.uid or (
            "portfolio_id" in row
            and not any(
                p["id"] == row["portfolio_id"] and p["user_id"] == self.uid
                for p in self.db.table("portfolios")
            )
        ):
            raise DBError("42501 new row violates row-level security policy")
        if self.name == "comparison_confirmations":  # 0015: the plan must exist first
            plans = {p["id"]: p for p in self.db.table("risk_plans")}
            if plans.get(row.get("plan_id"), {}).get("portfolio_id") != row.get("portfolio_id"):
                raise DBError("42501 new row violates row-level security policy")
        stamp = Clock.now().isoformat()
        base = {"id": str(uuid.uuid4()), "user_id": self.uid, "created_at": stamp}
        stored = json.loads(json.dumps({**base, "updated_at": stamp, **row}, allow_nan=False))
        self.db.table(self.name).append(stored)
        return stored

    def execute(self):
        if self.uid is None:
            return SimpleNamespace(data=[], count=0)
        guarded = self.name == "comparison_confirmations"
        if self.op in ("insert", "upsert"):
            payload = self.payload if isinstance(self.payload, list) else [self.payload]
            out = []
            for row in payload:
                prior = None
                if self.op == "upsert":
                    prior = next(
                        (
                            r
                            for r in self.db.table(self.name)
                            if all(
                                r.get(k) == {"user_id": self.uid, **row}.get(k) for k in self.keys
                            )
                        ),
                        None,
                    )
                if prior is None:
                    out.append(self._insert(row))
                elif not self.ignore:
                    prior.update(row)
                    out.append(prior)
            return SimpleNamespace(data=[dict(r) for r in out], count=len(out))
        rows = self._visible()
        if self.op == "update":
            if guarded:
                raise DBError("42501 permission denied")
            for row in rows:
                row.update(json.loads(json.dumps(self.payload, allow_nan=False)))
                if self.name == "portfolios":
                    row["comparison_revision"] = str(uuid.uuid4())
        elif self.op == "delete":
            if guarded:
                raise DBError("42501 permission denied")
            self.db.rows[self.name] = [r for r in self.db.table(self.name) if r not in rows]
        for column, desc in reversed(self.sorts):
            rows = sorted(
                rows, key=lambda r: (r.get(column) is not None, r.get(column)), reverse=desc
            )
        first, count = self.bounds
        rows = rows[first : None if count is None else first + count]
        if self.columns != "*" and self.op == "select":
            wanted = [c.strip() for c in self.columns.split(",")]
            rows = [{c: r.get(c) for c in wanted} for r in rows]
        data = json.loads(json.dumps(rows))
        return SimpleNamespace(
            data=(data[0] if data else None) if self.one else data, count=len(data)
        )
