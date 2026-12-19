"""Made-up daily prices for the local demo. No network.

AAA, BBB and CCC are fictional and end at $100, $60 and $40. DDD is held but
never has a price. Index and factor funds get synthetic paths so every tool has
something to read. Nothing here is real market data.
"""

from __future__ import annotations

import os
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

NEW_YORK = ZoneInfo("America/New_York")
LAST_CLOSE = {"AAA": 100.0, "BBB": 60.0, "CCC": 40.0}
# The final day's move, so "since previous close" has something to show.
LAST_MOVE = {"AAA": -0.012, "BBB": 0.004, "CCC": 0.009}
BETA = {"AAA": 1.5, "BBB": 0.9, "CCC": 0.6, "QQQ": 1.2, "IWM": 1.15, "TLT": -0.2, "GLD": 0.05}
FUNDS = {"SPY", "QQQ", "IWM", "TLT", "GLD", "VTV", "IWD", "VUG", "MTUM", "HYG", "UUP", "USO"}
START = "2007-01-02"
# Rough shape of past crises, so the replay tools show a fall and a recovery.
CRISES = [
    ("2007-10-09", "2009-03-09", -0.55),
    ("2009-03-10", "2012-03-01", 1.0),
    ("2018-09-20", "2018-12-24", -0.19),
    ("2018-12-26", "2019-04-12", 0.23),
    ("2020-02-19", "2020-03-23", -0.33),
    ("2020-03-24", "2020-08-18", 0.5),
    ("2022-01-03", "2022-10-12", -0.25),
    ("2022-10-13", "2024-01-19", 0.33),
]


def last_session() -> pd.Timestamp:
    """The latest weekday whose close has passed in New York."""
    now = datetime.now(NEW_YORK)
    day = now.date() if (now.hour, now.minute) >= (16, 15) else now.date() - timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return pd.Timestamp(day)


def moves() -> dict[str, float]:
    """MM_DEMO_MOVE="AAA=-0.05,BBB=0.02" adds one later day, for trying a review."""
    raw = os.environ.get("MM_DEMO_MOVE", "")
    return {k: float(v) for k, v in (part.split("=") for part in raw.split(",") if part)}


def closes(ticker: str) -> pd.Series | None:
    if ticker not in LAST_CLOSE and ticker not in FUNDS:
        return None
    days = pd.bdate_range(START, last_session())
    market = np.random.default_rng(7).normal(0.0002, 0.006, len(days))
    for start, end, total in CRISES:
        window = (days >= start) & (days <= end)
        market[window] += np.log1p(total) / window.sum()
    noise = np.random.default_rng(zlib.crc32(ticker.encode())).normal(0, 0.008, len(days))
    if ticker == "SPY":
        noise[:] = 0
    steps = BETA.get(ticker, 1.0) * market + noise
    steps[-1] = np.log1p(LAST_MOVE.get(ticker, 0.001))
    path = np.exp(np.cumsum(steps))
    path *= LAST_CLOSE.get(ticker, 250.0) / path[-1]
    moved = moves()
    if moved:
        path = np.append(path[1:], path[-1] * (1 + moved.get(ticker, 0.0)))
    return pd.Series(path, index=days, name=ticker)


def download(tickers, start=None, end=None, period=None, interval="1d", **_kwargs) -> pd.DataFrame:
    """Stands in for yfinance.download, with the same column shape."""
    names = [tickers] if isinstance(tickers, str) else list(tickers)
    if interval != "1d":
        return pd.DataFrame()  # no live quotes in the demo: everything uses closes
    columns: dict[tuple[str, str], pd.Series] = {}
    for name in names:
        series = closes(str(name).upper())
        if series is None:
            continue
        if period:
            series = series.tail(5)
        series = series[start:end] if (start or end) else series
        for field in ("Close", "High", "Low", "Open"):
            columns[(field, name)] = series
        columns[("Volume", name)] = pd.Series(1_000_000.0, index=series.index)
    if not columns:
        return pd.DataFrame()
    frame = pd.DataFrame(columns)
    frame.columns = pd.MultiIndex.from_tuples(frame.columns, names=["Price", "Ticker"])
    frame.index.name = "Date"
    return frame


class Ticker:
    """Stands in for yfinance.Ticker: no profile, no option chain, no news."""

    options: tuple = ()
    news: list = []
    info: dict = {}
    fast_info: dict = {}

    def __init__(self, ticker, *_args, **_kwargs):
        self.ticker = ticker

    def option_chain(self, *_args, **_kwargs):
        raise ValueError("No option chain in the local demo")

    def history(self, period=None, start=None, end=None, **_kwargs):
        frame = download(self.ticker, start=start, end=end, period=period)
        return frame if frame.empty else frame.droplevel("Ticker", axis=1)

    def __getattr__(self, _name):
        return pd.DataFrame()
