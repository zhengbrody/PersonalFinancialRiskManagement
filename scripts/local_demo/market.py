"""Made-up daily prices for the local demo. No network.

AAA, BBB and CCC are fictional and end at $100, $60 and $40. DDD is held but
never has a price. BTC-USD, ETH-USD and SOL-USD are made-up paths that, like real
coins, have a close for every calendar day; they start in 2015, so the oldest
crisis shows them as not covered. Index, sector and factor funds, yields and volatility get
synthetic paths so every tool has something to read. Nothing here is real data.
"""

from __future__ import annotations

import os
import re
import zlib
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from libs.mindmarket_core.market_calendar import last_completed_session

NEW_YORK = ZoneInfo("America/New_York")
LAST_CLOSE = {"AAA": 100.0, "BBB": 60.0, "CCC": 40.0}
# The final day's move, so "since previous close" has something to show.
LAST_MOVE = {"AAA": -0.012, "BBB": 0.004, "CCC": 0.009}
BETA = {"AAA": 1.5, "BBB": 0.9, "CCC": 0.6, "QQQ": 1.2, "IWM": 1.15, "TLT": -0.2, "GLD": 0.05}
FUNDS = {"SPY", "QQQ", "IWM", "TLT", "GLD", "VTV", "IWD", "VUG", "MTUM", "HYG", "UUP", "USO"}
FUNDS |= {"XLK", "XLF", "XLE", "XLV", "XLI", "XLC", "XLY", "XLP", "XLU", "XLRE", "XLB"}
# Quoted in points, not dollars: they move around a level instead of compounding.
LEVELS = {"^VIX": 16.0, "^VIX3M": 18.0, "^IRX": 3.9, "^FVX": 4.0, "^TNX": 4.3, "^TYX": 4.6}
START = "2007-01-02"
COIN_CLOSE = {"BTC-USD": 64000.0, "ETH-USD": 3200.0, "SOL-USD": 150.0}
COIN_START = "2015-01-01"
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
    """The latest trading day whose close is final."""
    return pd.Timestamp(last_completed_session(datetime.now(NEW_YORK)))


def moves() -> dict[str, float]:
    """MM_DEMO_MOVE="AAA=-0.05,BBB=0.02" adds one later day, for trying a review."""
    raw = os.environ.get("MM_DEMO_MOVE", "")
    return {k: float(v) for k, v in (part.split("=") for part in raw.split(",") if part)}


def behind() -> dict[str, int]:
    """MM_DEMO_BEHIND="BBB=2" takes a ticker's last two closes away, so its price
    is from an earlier day than the others'."""
    raw = os.environ.get("MM_DEMO_BEHIND", "")
    return {k: int(v) for k, v in (part.split("=") for part in raw.split(",") if part)}


def level(ticker: str, days: pd.DatetimeIndex) -> pd.Series:
    """Slow waves around the level, a little higher during the crises."""
    t = np.arange(len(days))[::-1]
    shape = 0.06 * np.sin(t / 45) + 0.02 * np.sin(t / 7)
    if ticker.startswith("^VIX"):
        for start, end, total in CRISES:
            if total < 0:
                shape[(days >= start) & (days <= end)] += 1.0
    return pd.Series(LEVELS[ticker] * (1 + shape), index=days, name=ticker)


def coin_closes(ticker: str) -> pd.Series:
    """Every calendar day up to the last finished UTC day (a coin's day ends at
    midnight UTC), riding the same market with three times the swing."""
    days = pd.date_range(COIN_START, datetime.now(ZoneInfo("UTC")).date() - timedelta(days=1))
    market = np.random.default_rng(7).normal(0.0002, 0.006, len(days))
    noise = np.random.default_rng(zlib.crc32(ticker.encode())).normal(0, 0.03, len(days))
    path = np.exp(np.cumsum(3 * market + noise))
    return pd.Series(path * COIN_CLOSE[ticker] / path[-1], index=days, name=ticker)


def closes(ticker: str) -> pd.Series | None:
    if ticker in COIN_CLOSE:
        return coin_closes(ticker)
    if ticker not in LAST_CLOSE and ticker not in FUNDS and ticker not in LEVELS:
        return None
    days = pd.bdate_range(START, last_session())
    if ticker in LEVELS:
        return level(ticker, days)
    market = np.random.default_rng(7).normal(0.0002, 0.006, len(days))
    for start, end, total in CRISES:
        window = (days >= start) & (days <= end)
        market[window] += np.log1p(total) / window.sum()
    noise = np.random.default_rng(zlib.crc32(ticker.encode())).normal(0, 0.008, len(days))
    if ticker == "SPY":
        noise[:] = 0
    steps = BETA.get(ticker, 1.0) * market + noise
    if not ticker.startswith("XL"):  # the sector funds keep their own last day
        steps[-1] = np.log1p(LAST_MOVE.get(ticker, 0.001))
    path = np.exp(np.cumsum(steps))
    path *= LAST_CLOSE.get(ticker, 250.0) / path[-1]
    moved = moves()
    if moved:
        path = np.append(path[1:], path[-1] * (1 + moved.get(ticker, 0.0)))
    return pd.Series(path, index=days, name=ticker)


def sessions_in(period: str) -> int:
    """How many sessions yfinance returns for "5d", "90d", "6mo" or "1y"."""
    count, unit = re.fullmatch(r"(\d+)(d|mo|y)", period).groups()
    return int(count) * {"d": 1, "mo": 21, "y": 252}[unit]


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
        series = series.iloc[: len(series) - behind().get(str(name).upper(), 0)]
        if period:
            series = series.tail(sessions_in(period))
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


# name, sector, industry, shares, yearly revenue, yearly growth, net margin, beta
COMPANIES = {
    "AAA": ("Arbor Analytics", "Technology", "Software", 1.0e9, 26e9, 0.12, 0.24, 1.5),
    "BBB": ("Bayline Foods", "Consumer Defensive", "Packaged Foods", 8e8, 34e9, 0.03, 0.11, 0.9),
    "CCC": ("Cedar Grid", "Utilities", "Regulated Electric", 6e8, 9e9, 0.02, 0.14, 0.6),
}


def periods(yearly: bool, count: int = 5) -> list[pd.Timestamp]:
    """Period ends that are already at least 45 days old, newest first."""
    known = last_session() - pd.Timedelta(days=45)
    ends = pd.date_range(end=known, periods=count, freq="YE" if yearly else "QE")
    return list(ends[::-1])


def statements(ticker: str, yearly: bool) -> dict[str, pd.DataFrame]:
    _, _, _, shares, revenue, growth, margin, _ = COMPANIES[ticker]
    if not yearly:
        revenue, growth = revenue / 4, growth / 4
    columns = periods(yearly)
    sales = pd.Series([revenue / (1 + growth) ** i for i in range(len(columns))], index=columns)
    net = sales * margin
    income = {
        "Total Revenue": sales,
        "Gross Profit": sales * (margin + 0.30),
        "Operating Income": net * 1.3,
        "Pretax Income": net * 1.25,
        "Tax Provision": net * 0.25,
        "Net Income": net,
        "Basic EPS": net / shares,
        "Diluted EPS": net / shares,
        "EBITDA": net * 1.5,
        "Basic Average Shares": sales * 0 + shares,
        "Diluted Average Shares": sales * 0 + shares,
        "Interest Expense": sales * 0.01,
    }
    year = sales if yearly else sales * 4
    balance = {
        "Cash And Cash Equivalents": year * 0.2,
        "Total Debt": year * 0.4,
        "Stockholders Equity": year * 0.8,
    }
    cash = {
        "Free Cash Flow": net * 0.9,
        "Capital Expenditure": -sales * 0.05,
        "Depreciation And Amortization": net * 0.2,
        "Change In Working Capital": sales * 0.005,
    }
    return {k: pd.DataFrame(v).T for k, v in (("i", income), ("b", balance), ("c", cash))}


def profile(ticker: str) -> dict:
    """The keys of yfinance's ``info`` that the app reads."""
    name, sector, industry, shares, revenue, growth, margin, beta = COMPANIES[ticker]
    path = closes(ticker)
    price, net, last_year = float(path.iloc[-1]), revenue * margin, path.tail(252)
    return {
        "longName": name,
        "shortName": name,
        "sector": sector,
        "industry": industry,
        "currency": "USD",
        "currentPrice": price,
        "marketCap": price * shares,
        "sharesOutstanding": shares,
        "beta": beta,
        "trailingPE": price * shares / net,
        "forwardPE": price * shares / (net * (1 + growth)),
        "priceToSalesTrailing12Months": price * shares / revenue,
        "priceToBook": price * shares / (revenue * 0.8),
        "enterpriseToEbitda": (price * shares + revenue * 0.2) / (net * 1.5),
        "returnOnEquity": net / (revenue * 0.8),
        "returnOnAssets": net / (revenue * 1.5),
        "grossMargins": margin + 0.30,
        "operatingMargins": margin * 1.3,
        "profitMargins": margin,
        "trailingEps": net / shares,
        "dividendYield": 1.2,  # yfinance gives a percent here
        "revenueGrowth": growth,
        "earningsGrowth": growth,
        "debtToEquity": 50.0,  # and here
        "currentRatio": 1.6,
        "freeCashflow": net * 0.9,
        "fiftyDayAverage": float(path.tail(50).mean()),
        "twoHundredDayAverage": float(path.tail(200).mean()),
        "fiftyTwoWeekHigh": float(last_year.max()),
        "fiftyTwoWeekLow": float(last_year.min()),
        "averageVolume": 900_000.0,
        "recommendationKey": "hold",
        "numberOfAnalystOpinions": 12,
        "targetLowPrice": price * 0.85,
        "targetMeanPrice": price * 1.04,
        "targetHighPrice": price * 1.25,
        "heldPercentInstitutions": 0.61,
    }


def public_file(url: str) -> str:
    """Stands in for the FRED and Treasury downloads, in their file formats."""
    days = pd.bdate_range(end=last_session(), periods=250)
    if "treasury" in url:
        tenors = {"1 Mo": 3.9, "3 Mo": 3.9, "6 Mo": 3.9, "1 Yr": 3.9, "2 Yr": 3.9, "3 Yr": 3.95}
        tenors |= {"5 Yr": 4.0, "7 Yr": 4.15, "10 Yr": 4.3, "20 Yr": 4.7, "30 Yr": 4.6}
        frame = pd.DataFrame(tenors, index=days[-1:])
        return frame.rename_axis("Date").to_csv(date_format="%m/%d/%Y")
    series = re.search(r"id=([A-Z0-9]+)", url).group(1)
    base = {"DFF": 4.1, "DGS10": 4.3, "CPIAUCSL": 325.0, "UNRATE": 4.2, "T10Y2Y": 0.4, "VIXCLS": 16}
    wave = 1 + 0.01 * np.sin(np.arange(len(days)) / 20)
    frame = pd.DataFrame({series: (base[series] * wave).round(2)}, index=days)
    return frame.rename_axis("observation_date").to_csv(date_format="%Y-%m-%d")


def fear_greed(timeout: int = 10) -> dict:
    return {"score": 52.0, "rating": "neutral", "sub_indices": {}}


def headlines(max_items: int = 30) -> list[dict]:
    titles = (
        "Sample headline: central bank leaves its rate unchanged",
        "Sample headline: factory orders rise for a third month",
        "Sample headline: energy prices ease as stocks build",
    )
    published = last_session().strftime("%Y-%m-%d")
    return [{"source": "Sample news", "title": t, "published": published} for t in titles]


class Ticker:
    """Stands in for yfinance.Ticker. Only the fictional companies have facts,
    and nothing has an option chain."""

    options: tuple = ()
    fast_info: dict = {}

    def __init__(self, ticker, *_args, **_kwargs):
        self.ticker = ticker
        known = ticker in COMPANIES
        self.info = profile(ticker) if known else {}
        self.news = [{"title": f"Sample headline about {COMPANIES[ticker][0]}"}] if known else []

    income_stmt = property(lambda self: self._statement("i", True))
    balance_sheet = property(lambda self: self._statement("b", True))
    cashflow = property(lambda self: self._statement("c", True))
    quarterly_income_stmt = property(lambda self: self._statement("i", False))
    quarterly_balance_sheet = property(lambda self: self._statement("b", False))
    quarterly_cashflow = property(lambda self: self._statement("c", False))

    def _statement(self, kind: str, yearly: bool) -> pd.DataFrame:
        if self.ticker not in COMPANIES:
            return pd.DataFrame()
        return statements(self.ticker, yearly)[kind]

    def get_earnings_dates(self, limit: int = 12) -> pd.DataFrame:
        if self.ticker not in COMPANIES:
            return pd.DataFrame()
        eps = statements(self.ticker, False)["i"].loc["Diluted EPS"]
        surprise = [0.03, -0.02, 0.01, 0.04, 0.0]
        frame = pd.DataFrame(
            {"EPS Estimate": eps / (1 + pd.Series(surprise, index=eps.index)), "Reported EPS": eps}
        )
        frame.index = frame.index + pd.Timedelta(days=30)
        return frame.head(limit)

    def option_chain(self, *_args, **_kwargs):
        raise ValueError("No option chain in the local demo")

    def history(self, period=None, start=None, end=None, **_kwargs):
        frame = download(self.ticker, start=start, end=end, period=period)
        return frame if frame.empty else frame.droplevel("Ticker", axis=1)

    def __getattr__(self, _name):
        return pd.DataFrame()
