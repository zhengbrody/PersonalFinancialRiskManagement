"""The coins the product can value, and when a coin's daily price is final.

A coin is held under its dollar pair (``BTC-USD``), never its bare symbol:
``BTC``, ``ETH`` and ``SOL`` are also US-listed tickers, and a user can hold
both. Only pairs whose yfinance daily bars were checked are listed; a coin
that is not listed is a holding the product cannot value.

A pair's daily bar covers one UTC day, so it is final at the next UTC
midnight, not at the US close. Coins trade every day; the product measures
them on stock-market sessions (``market_calendar``).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from typing import Optional


@dataclass(frozen=True)
class CryptoAsset:
    pair: str  # the holding's key and the price symbol, "BTC-USD"
    coin: str  # "BTC"
    name: str  # "Bitcoin"


# Each returned daily yfinance bars, weekend days included, on 2026-12-20.
CRYPTO_ASSETS: dict[str, CryptoAsset] = {
    f"{coin}-USD": CryptoAsset(f"{coin}-USD", coin, name)
    for coin, name in (
        ("BTC", "Bitcoin"),
        ("ETH", "Ethereum"),
        ("SOL", "Solana"),
        ("XRP", "XRP"),
        ("ADA", "Cardano"),
        ("DOGE", "Dogecoin"),
        ("LTC", "Litecoin"),
        ("AVAX", "Avalanche"),
        ("LINK", "Chainlink"),
        ("BCH", "Bitcoin Cash"),
        ("XLM", "Stellar"),
        ("DOT", "Polkadot"),
        ("SHIB", "Shiba Inu"),
        ("ETC", "Ethereum Classic"),
    )
}

SUPPORTED_COINS = ", ".join(asset.coin for asset in CRYPTO_ASSETS.values())


def crypto_asset(ticker: object) -> Optional[CryptoAsset]:
    return CRYPTO_ASSETS.get(str(ticker or "").strip().upper())


def is_crypto_pair(ticker: object) -> bool:
    return crypto_asset(ticker) is not None


def pair_for_coin(coin: object) -> Optional[str]:
    pair = f"{str(coin or '').strip().upper()}-USD"
    return pair if pair in CRYPTO_ASSETS else None


def display_label(ticker: object) -> str:
    """How a holding is named to a person: "Bitcoin (BTC)" for a coin (just "XRP"
    when name and symbol are the same), the ticker itself otherwise."""
    asset = crypto_asset(ticker)
    if asset is None:
        return str(ticker or "")
    return asset.coin if asset.name == asset.coin else f"{asset.name} ({asset.coin})"


def trades_every_day(ticker: object) -> bool:
    """A dollar pair quotes round the clock, whether or not it is listed here."""
    return str(ticker or "").strip().upper().endswith("-USD")


def bar_is_final(day: date, now: datetime) -> bool:
    """Whether a pair's daily bar dated ``day`` can no longer change. ``now``
    must carry a time zone."""
    if now.tzinfo is None:
        raise ValueError("a time without a zone cannot be placed in a UTC day")
    return day < now.astimezone(timezone.utc).date()
