"""The coin registry, when a coin's day is over, and how a coin is measured."""

from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from libs.mindmarket_core.crypto_assets import (
    CRYPTO_ASSETS,
    SUPPORTED_COINS,
    bar_is_final,
    display_label,
    is_crypto_pair,
    pair_for_coin,
)
from libs.mindmarket_core.market_calendar import daily_returns

ROOT = Path(__file__).resolve().parents[2]


def test_the_frontend_lists_the_same_coins():
    text = (ROOT / "frontend/src/lib/crypto-assets.ts").read_text()
    pairs = re.findall(r'\bpair: "([A-Z0-9]+-USD)",', text)
    assert len(pairs) == len(set(pairs))
    assert set(pairs) == set(CRYPTO_ASSETS)


def test_a_coin_is_held_under_its_dollar_pair():
    assert pair_for_coin(" btc ") == "BTC-USD"
    assert pair_for_coin("NOPE") is None
    # "BTC" alone is also a US ticker; only the pair is a coin.
    assert is_crypto_pair("btc-usd") and not is_crypto_pair("BTC")
    assert SUPPORTED_COINS.startswith("BTC, ETH, SOL")


def test_a_coin_is_named_the_way_the_frontend_names_it():
    # Same rule as cryptoLabel in frontend/src/lib/crypto-assets.ts.
    assert display_label("BTC-USD") == "Bitcoin (BTC)"
    assert display_label("XRP-USD") == "XRP"
    # A stock, and a pair we do not list, keep their ticker.
    assert display_label("AAPL") == "AAPL"
    assert display_label("PEPE-USD") == "PEPE-USD"


def test_a_coins_daily_bar_is_final_at_the_next_utc_midnight():
    day = date(2026, 12, 16)
    assert not bar_is_final(day, datetime(2026, 12, 16, 23, 59, 59, tzinfo=timezone.utc))
    assert bar_is_final(day, datetime(2026, 12, 17, 0, 0, tzinfo=timezone.utc))
    # 20:00 in New York is already the next UTC day.
    assert bar_is_final(day, pd.Timestamp("2026-12-16 20:00", tz="America/New_York"))
    with pytest.raises(ValueError):
        bar_is_final(day, datetime(2026, 12, 17, 1, 0))


def _book(rows: dict[str, list[float]], columns=("AAA", "BTC-USD")) -> pd.DataFrame:
    return pd.DataFrame(list(rows.values()), index=pd.to_datetime(list(rows)), columns=columns)


def test_a_coin_gets_one_return_from_friday_to_monday():
    returns = daily_returns(
        _book(
            {
                "2026-12-11": [100.0, 100.0],
                "2026-12-12": [100.0, 110.0],  # a stock row on Saturday is still dropped
                "2026-12-13": [100.0, 120.0],
                "2026-12-14": [101.0, 130.0],
            }
        )
    )
    assert list(returns.index) == list(pd.to_datetime(["2026-12-11", "2026-12-14"]))
    assert returns["BTC-USD"].iloc[1] == pytest.approx(0.30)


def test_a_coin_alone_is_measured_on_sessions_too():
    days = pd.date_range("2026-12-11", "2026-12-14")
    coin = pd.Series([100.0, 110.0, 120.0, 130.0], index=days, name="BTC-USD")
    assert list(daily_returns(coin).dropna()) == pytest.approx([0.30])


def test_a_stock_book_keeps_a_complete_row_on_a_holiday():
    # Christmas Day carries a price for every stock: nothing about that book
    # changes because coins exist.
    frame = _book(
        {"2026-12-24": [100.0, 50.0], "2026-12-25": [101.0, 51.0], "2026-12-28": [102.0, 52.0]},
        columns=("AAA", "BBB"),
    )
    returns = daily_returns(frame)
    assert len(returns) == 3 and not np.isnan(returns.iloc[1]).any()


# ── saving and reading a coin ──────────────────────────────────────


def test_the_write_layer_keeps_a_coins_fraction_and_unknown_cost():
    from libs.auth.portfolios import _sanitize_holdings

    saved = _sanitize_holdings({"BTC-USD": {"shares": 0.12345678, "asset_type": "crypto"}})
    assert saved == {"BTC-USD": {"shares": 0.12345678, "asset_type": "crypto"}}


def test_a_listed_pair_reads_back_as_a_coin_whatever_type_was_saved():
    from libs.auth.active_portfolio import _normalise_portfolio_row

    holdings, _ = _normalise_portfolio_row(
        {
            "holdings": {
                "btc-usd": {"shares": 0.5, "asset_type": "equity"},
                "BTC": {"shares": 3, "asset_type": "public_security"},  # the US ticker
            }
        }
    )
    assert holdings["BTC-USD"]["asset_type"] == "crypto"
    assert holdings["BTC-USD"]["margin_eligible"] is False
    assert holdings["BTC"]["asset_type"] == "public_security"
