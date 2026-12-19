"""Latest-price rows in the real shape, at one fixed moment.

Wednesday 16 Dec 2026, noon in New York: the last finished close is Tuesday's.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pandas as pd

from backend.app.services.market_data import LatestPrice

NOON = datetime(2026, 12, 16, 17, 0, tzinfo=timezone.utc)
LAST_CLOSE = "2026-12-15"


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return NOON if tz is None else NOON.astimezone(tz)


def latest_rows(frame: pd.DataFrame, tickers, quotes=None) -> list[LatestPrice]:
    """What ``get_latest_prices`` returns for ``frame``'s closes, plus a trade
    at noon for every ticker in ``quotes``."""
    rows = []
    for ticker in tickers:
        series = frame[ticker].dropna() if ticker in frame.columns else pd.Series(dtype=float)
        if series.empty:
            continue
        closes = tuple((day.date().isoformat(), float(v)) for day, v in series.items())[-20:]
        quote = (quotes or {}).get(ticker)
        rows.append(
            LatestPrice(
                ticker=ticker,
                price=closes[-1][1] if quote is None else quote,
                as_of=closes[-1][0] if quote is None else NOON.date().isoformat(),
                source="yfinance",
                quote_time=None if quote is None else NOON,
                closes=closes,
                close_source="yfinance",
            )
        )
    return rows
