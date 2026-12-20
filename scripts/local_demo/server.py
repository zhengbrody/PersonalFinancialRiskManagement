"""The real API with made-up prices and no way out to the internet.

Started by ``scripts/run_local_demo.py``; production never imports this. Auth,
row security, calculations and signing are the real ones.
"""

import os
import socket
from pathlib import Path

if os.environ.get("MM_LOCAL_DEMO") != "1" or "127.0.0.1" not in os.environ.get("SUPABASE_URL", ""):
    raise RuntimeError("Local demo only")

_real_lookup = socket.getaddrinfo
_log = Path(os.environ["MM_DEMO_STATE"]) / "blocked-hosts.log"


def _loopback_only(host, *args, **kwargs):
    name = host.decode() if isinstance(host, bytes) else host
    if name not in (None, "", "127.0.0.1", "localhost", "::1"):
        with _log.open("a") as log:
            log.write(f"{name}\n")
        raise socket.gaierror(socket.EAI_NONAME, "The local demo has no internet access")
    return _real_lookup(host, *args, **kwargs)


socket.getaddrinfo = _loopback_only

import yfinance  # noqa: E402

from scripts.local_demo import market  # noqa: E402

yfinance.download = market.download
yfinance.Ticker = market.Ticker

import market_intelligence  # noqa: E402
import volatility_scanner  # noqa: E402
from backend.app.main import app  # noqa: E402,F401
from backend.app.services import macro_data, research_peers  # noqa: E402

macro_data._http_get = market.public_file
market_intelligence._fetch_fear_greed_uncached = market.fear_greed
market_intelligence.get_all_macro_news = market.headlines
# Only the fictional companies are ranked: no made-up move is given to a real one.
volatility_scanner.SP500_LIQUID_100 = list(market.LAST_CLOSE)
research_peers._CURATED_BY_TICKER = {
    one: [other for other in market.COMPANIES if other != one] for one in market.COMPANIES
}
