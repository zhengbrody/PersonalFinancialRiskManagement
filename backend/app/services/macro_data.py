"""Macro data orchestrator — FRED + US Treasury, both completely free.

Why these two:

* **FRED (Federal Reserve Bank of St. Louis)** — every US macro series
  worth showing (DFF, CPIAUCSL, UNRATE, GDP, …). The public CSV
  download endpoint requires no API key and has no rate limit we've
  ever hit at retail scale. Costs us nothing and never expires.

* **US Treasury daily yield curve** — the canonical risk-free curve.
  FMP's premium tier was charging for this; the Treasury publishes
  the same CSV for free.

Two helpers, mirrored on the existing ``market_data`` shape:

* ``get_fred_series(series_id, days)`` — last N days of one series.
* ``get_yield_curve()`` — latest full curve (1M … 30Y).

Both calls go through a small in-process LRU + 1h TTL cache. Macro
series update daily (FRED) or daily (Treasury), so a 1h TTL is plenty
without giving up freshness. The cache also protects us if either
upstream goes down briefly — stale-but-recent is much better than 500.

FRED's keyless CSV endpoint answers our production server with 403. With
``FRED_API_KEY`` configured the series come from the official FRED API
instead; and whether or not FRED answers, the two series the Treasury
publishes itself (the 10-year yield, and 10-year minus 2-year) fall back
to the Treasury's daily par yield curve. Each result says which source
served it.
"""

from __future__ import annotations

import io
import json
import logging
import math
import re
import time
from dataclasses import dataclass, replace
from typing import Iterable, Optional
from urllib.parse import urlencode

import pandas as pd
import requests

from ..core.config import get_settings

_logger = logging.getLogger(__name__)

FRED_SOURCE = "FRED"
TREASURY_SOURCE = "U.S. Treasury"

# ── tunables ───────────────────────────────────────────────────────

# HTTP timeout — FRED is consistently <1s. Treasury.gov measured at
# 8-9s from EC2 us-east-1 during Phase 5 staging (the upstream itself
# is slow, not the network path). 20s gives a comfortable margin while
# still failing fast if the upstream is truly down. Per the cache
# layer above, a successful response stays warm for 1h, so this
# timeout only bites on cache misses.
_HTTP_TIMEOUT = 20

# 1h is a sweet spot: FRED publishes once per business day, the Treasury
# curve updates once per day. Within an hour we're guaranteed identical
# data; the cache just dampens the load.
_CACHE_TTL_SECONDS = 60 * 60
CACHE_TTL_SECONDS = _CACHE_TTL_SECONDS

# How far past its TTL a cached value may still be served when the
# upstream is down (see ``get_yield_curve(allow_stale=True)``). The
# Treasury publishes once per business day, so a copy from the last 24h
# is still the most recent curve that exists — serving it flagged
# ``stale`` beats failing. Past a day we'd be guessing, so we stop.
STALE_MAX_SECONDS = 24 * 60 * 60

# FRED series ID format — uppercase letters, digits, underscore, dot.
# Examples: DFF, CPIAUCSL, GDPC1, T10Y2Y, UNRATE.
_SERIES_ID_RE = re.compile(r"^[A-Z0-9._]{1,40}$")

# Lock down what we accept — the public list of FRED series is huge,
# but for the dashboard we only need a handful. Constraining the
# whitelist server-side stops a misconfigured client (or scraper)
# from turning our backend into a free FRED proxy.
ALLOWED_FRED_SERIES: dict[str, str] = {
    "DFF": "Federal Funds Effective Rate (daily)",
    "DGS10": "10-Year Treasury Constant Maturity Rate (daily)",
    "CPIAUCSL": "Consumer Price Index — All Urban Consumers (monthly)",
    "UNRATE": "Civilian Unemployment Rate (monthly)",
    "T10Y2Y": "10Y minus 2Y Treasury spread (daily)",
    "VIXCLS": "CBOE Volatility Index — VIX (daily)",
}

# Yearly Treasury files read for one series: a window of up to two years
# touches three of them.
_TREASURY_YEARS = 3

# Series the Treasury's own daily par yield curve already carries, as
# (minuend column, subtrahend column or None). FRED's DGS10 is the 10-year
# constant-maturity yield from that curve and T10Y2Y is its 10-year minus
# 2-year spread, so when FRED fails these two need not go blank.
_TREASURY_DERIVED: dict[str, tuple[str, Optional[str]]] = {
    "DGS10": ("10 Yr", None),
    "T10Y2Y": ("10 Yr", "2 Yr"),
}

_FRED_API_URL = "https://api.stlouisfed.org/fred/series/observations"
_FRED_CSV_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv"


# ── result shapes ──────────────────────────────────────────────────


@dataclass(frozen=True)
class SeriesPoint:
    """One observation of a FRED series."""

    date: str  # ISO YYYY-MM-DD
    value: float


@dataclass(frozen=True)
class SeriesResult:
    """Latest window of a FRED series + the human-readable label."""

    series_id: str
    label: str
    latest_value: Optional[float]
    latest_date: Optional[str]
    points: list[SeriesPoint]
    # Who actually served these numbers: FRED_SOURCE, or TREASURY_SOURCE
    # when FRED failed and the Treasury's own curve stood in.
    source: str = FRED_SOURCE


@dataclass(frozen=True)
class YieldCurvePoint:
    """One tenor on the Treasury yield curve."""

    tenor: str  # e.g. "1M", "3M", "2Y", "10Y"
    yield_pct: float


@dataclass(frozen=True)
class YieldCurveResult:
    as_of: str
    points: list[YieldCurvePoint]
    # True when the upstream failed and this is a previously-cached copy
    # served past its TTL. ``as_of`` still says which day the curve is
    # from; this says "we could not confirm it is the latest".
    stale: bool = False


# ── internal cache ─────────────────────────────────────────────────


@dataclass
class _CacheEntry:
    value: object
    expires_at: float
    stored_at: float


_cache: dict[str, _CacheEntry] = {}


def _cache_get(key: str):
    entry = _cache.get(key)
    if entry is None or entry.expires_at < time.monotonic():
        return None
    return entry.value


def _cache_set(key: str, value: object) -> None:
    now = time.monotonic()
    _cache[key] = _CacheEntry(value=value, expires_at=now + _CACHE_TTL_SECONDS, stored_at=now)


def _cache_peek_expired(key: str, max_age_seconds: float):
    """Return a cached value *ignoring* its TTL, provided it is younger
    than ``max_age_seconds``. Only for upstream-failure fallbacks — the
    normal read path is ``_cache_get``, which respects the TTL."""
    entry = _cache.get(key)
    if entry is None:
        return None
    if time.monotonic() - entry.stored_at > max_age_seconds:
        return None
    return entry.value


def reset_cache() -> None:
    """Test/maintenance escape hatch; not used by routes."""
    _cache.clear()


# ── HTTP plumbing ──────────────────────────────────────────────────


def _http_get(url: str) -> str:
    """Plain GET → text, no retry. FRED + Treasury are CDNs with
    high availability; if they fail, surface fast rather than block.

    Separated so tests can monkeypatch this single function instead
    of monkeypatching ``requests`` globally."""
    from . import metrics

    # FRED vs Treasury, derived from the host so both upstreams count separately.
    provider = "treasury" if "treasury" in url.lower() else "fred"
    try:
        resp = requests.get(
            url,
            timeout=_HTTP_TIMEOUT,
            headers={
                # Identify ourselves so upstream operators can contact
                # if a usage pattern looks abusive. Both endpoints are
                # public and don't gate by UA.
                "User-Agent": "MindMarketBackend/1.0 (contact@mindmarket.app)"
            },
        )
        resp.raise_for_status()
    except Exception:
        metrics.record_provider(provider, "error")
        raise
    metrics.record_provider(provider, "ok")
    return resp.text


# ── FRED ───────────────────────────────────────────────────────────


def _validate_series_id(series_id: str) -> str:
    s = (series_id or "").strip().upper()
    if not _SERIES_ID_RE.match(s):
        raise ValueError(f"Invalid FRED series id: {series_id!r}")
    if s not in ALLOWED_FRED_SERIES:
        raise ValueError(
            f"Series {s} is not on the allow-list. Add it to "
            "ALLOWED_FRED_SERIES if it belongs in the dashboard."
        )
    return s


class FredUnavailable(RuntimeError):
    """A FRED API request failed.

    Deliberately carries no URL and no chained exception: the API key travels
    in the query string, and ``requests`` errors quote the full URL — which
    would put the key in our logs."""


def _series_result(sid: str, points: list[SeriesPoint], source: str) -> SeriesResult:
    return SeriesResult(
        series_id=sid,
        label=ALLOWED_FRED_SERIES[sid],
        latest_value=points[-1].value if points else None,
        latest_date=points[-1].date if points else None,
        points=points,
        source=source,
    )


def _fred_csv_points(sid: str, start: str) -> list[SeriesPoint]:
    """FRED's keyless public CSV download."""
    text = _http_get(f"{_FRED_CSV_URL}?id={sid}&cosd={start}")

    df = pd.read_csv(io.StringIO(text))
    if df.empty or df.shape[1] < 2:
        return []

    # FRED uses "." as a sentinel for "no value reported"; coerce to NaN
    # and drop. Older FRED CSVs also use lower-case column names.
    date_col = df.columns[0]
    val_col = df.columns[1]
    df[val_col] = pd.to_numeric(df[val_col], errors="coerce")
    df = df.dropna(subset=[val_col]).copy()

    points: list[SeriesPoint] = []
    for _, row in df.iterrows():
        try:
            d = pd.Timestamp(row[date_col]).strftime("%Y-%m-%d")
            v = float(row[val_col])
        except Exception:
            continue
        points.append(SeriesPoint(date=d, value=v))
    return points


def _fred_api_points(sid: str, start: str, api_key: str) -> list[SeriesPoint]:
    """FRED's official API (needs a free key). Same "." sentinel as the CSV."""
    query = urlencode(
        {
            "series_id": sid,
            "api_key": api_key,
            "file_type": "json",
            "observation_start": start,
        }
    )
    try:
        observations = json.loads(_http_get(f"{_FRED_API_URL}?{query}"))["observations"]
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        detail = f" (HTTP {status})" if status else ""
        raise FredUnavailable(f"FRED API request failed: {type(exc).__name__}{detail}") from None

    points: list[SeriesPoint] = []
    for obs in observations if isinstance(observations, list) else []:
        try:
            d = pd.Timestamp(obs["date"]).strftime("%Y-%m-%d")
            v = float(obs["value"])
        except (KeyError, TypeError, ValueError):
            continue  # "." = no value reported that day
        if math.isfinite(v):
            points.append(SeriesPoint(date=d, value=v))
    return points


def _fetch_fred(sid: str, start: str) -> SeriesResult:
    api_key = get_settings().fred_api_key
    if api_key:
        points = _fred_api_points(sid, start, api_key)
    else:
        points = _fred_csv_points(sid, start)
    return _series_result(sid, points, FRED_SOURCE)


def get_fred_series(series_id: str, *, days: int = 365) -> SeriesResult:
    """Return the trailing window of a FRED series.

    ``days`` clamps to a reasonable max so a buggy caller can't ask
    for "all history since 1947". Window is approximate — FRED
    publishes weekdays only for daily series; we send back whatever
    they return.

    When FRED fails, a series in ``_TREASURY_DERIVED`` is rebuilt from
    the Treasury's daily par yield curve (``source`` says so). Any other
    series, or a Treasury that fails too, raises FRED's error.
    """
    sid = _validate_series_id(series_id)
    window = max(30, min(days, 365 * 10))
    cache_key = f"fred::{sid}::{window}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached  # type: ignore[return-value]

    start = (pd.Timestamp.today().normalize() - pd.Timedelta(days=window)).strftime("%Y-%m-%d")
    try:
        result = _fetch_fred(sid, start)
    except Exception as fred_exc:
        if sid not in _TREASURY_DERIVED:
            raise
        try:
            result = _series_from_treasury(sid, start)
        except Exception as treasury_exc:
            _logger.warning("macro.fred.treasury_fallback_failed sid=%s err=%s", sid, treasury_exc)
            raise fred_exc from None
        _logger.warning("macro.fred.served_from_treasury sid=%s fred_err=%s", sid, fred_exc)

    _cache_set(cache_key, result)
    return result


def get_fred_series_batch(series_ids: Iterable[str], *, days: int = 365) -> list[SeriesResult]:
    """Convenience: pull several series, dedup + validate first."""
    seen: set[str] = set()
    out: list[SeriesResult] = []
    for raw in series_ids:
        sid = _validate_series_id(raw)
        if sid in seen:
            continue
        seen.add(sid)
        try:
            out.append(get_fred_series(sid, days=days))
        except Exception as exc:
            _logger.warning("macro.fred.series_failed sid=%s err=%s", sid, exc)
    return out


# ── Treasury yield curve ───────────────────────────────────────────


# Treasury's CSV uses verbose column labels; map them to compact tenors
# the frontend wants.
_TENOR_MAP: dict[str, str] = {
    "1 Mo": "1M",
    "2 Mo": "2M",
    "3 Mo": "3M",
    "4 Mo": "4M",
    "6 Mo": "6M",
    "1 Yr": "1Y",
    "2 Yr": "2Y",
    "3 Yr": "3Y",
    "5 Yr": "5Y",
    "7 Yr": "7Y",
    "10 Yr": "10Y",
    "20 Yr": "20Y",
    "30 Yr": "30Y",
}


def _download_treasury_year(year: int) -> pd.DataFrame:
    """One calendar year of the Treasury's daily par yield curve CSV,
    newest row first. Raises on any network/parse failure."""
    url = (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year}/all?"
        "type=daily_treasury_yield_curve"
        f"&field_tdr_date_value={year}&page&_format=csv"
    )
    return pd.read_csv(io.StringIO(_http_get(url)))


def _treasury_year_cached(year: int) -> pd.DataFrame:
    """``_download_treasury_year`` behind the module cache. The series
    fallback reads it; callers must not mutate the frame. A year with no
    business day yet (early January) is an empty frame, not an error."""
    cache_key = f"treasury::rates::{year}"
    cached = _cache_get(cache_key)
    if cached is not None:
        return cached  # type: ignore[return-value]
    try:
        frame = _download_treasury_year(year)
    except pd.errors.EmptyDataError:
        frame = pd.DataFrame()
    _cache_set(cache_key, frame)
    return frame


def _series_from_treasury(sid: str, start: str) -> SeriesResult:
    """Rebuild a ``_TREASURY_DERIVED`` series for the window starting at
    ``start`` from the Treasury's yearly files, at most the last
    ``_TREASURY_YEARS`` of them: in January a 380-day window starts two
    calendar years back. Older windows come back shorter; the points' dates
    say so. Raises when nothing usable comes back."""
    minuend, subtrahend = _TREASURY_DERIVED[sid]
    start_ts = pd.Timestamp(start)
    this_year = pd.Timestamp.today().year
    first_year = max(start_ts.year, this_year - _TREASURY_YEARS + 1)
    years = range(min(first_year, this_year), this_year + 1)
    frame = pd.concat([_treasury_year_cached(y) for y in years], ignore_index=True)

    dates = pd.to_datetime(frame["Date"], format="%m/%d/%Y", errors="coerce")
    values = pd.to_numeric(frame[minuend], errors="coerce")
    if subtrahend is not None:
        values = values - pd.to_numeric(frame[subtrahend], errors="coerce")
    series = pd.Series(values.to_numpy(), index=dates)
    keep = series.index.notna() & series.notna().to_numpy() & (series.index >= start_ts)
    series = series[keep]
    series = series.sort_index()
    series = series[~series.index.duplicated(keep="last")]

    # The Treasury publishes two decimals; round away float noise from the
    # subtraction (4.98 - 4.81 = 0.17000000000000037).
    points = [
        SeriesPoint(date=d.strftime("%Y-%m-%d"), value=round(float(v), 2))
        for d, v in series.items()
    ]
    if not points:
        raise ValueError(f"no Treasury observations for {sid} since {start}")
    return _series_result(sid, points, TREASURY_SOURCE)


def _fetch_yield_curve(year: int) -> YieldCurveResult:
    """Download + parse one calendar year's Treasury CSV. Raises on any
    network/parse failure; caching and fallback live in the caller."""
    df = _download_treasury_year(year)

    if df.empty:
        return YieldCurveResult(as_of="", points=[])

    # Treasury CSV is newest-row-first; pick the head.
    row = df.iloc[0]
    as_of_raw = str(row["Date"])
    try:
        as_of = pd.Timestamp(as_of_raw).strftime("%Y-%m-%d")
    except Exception:
        as_of = as_of_raw

    points: list[YieldCurvePoint] = []
    for col, tenor in _TENOR_MAP.items():
        if col not in row:
            continue
        try:
            v = float(row[col])
        except (TypeError, ValueError):
            continue
        if pd.isna(v):
            continue
        points.append(YieldCurvePoint(tenor=tenor, yield_pct=v))

    return YieldCurveResult(as_of=as_of, points=points)


def get_yield_curve(*, force_refresh: bool = False, allow_stale: bool = False) -> YieldCurveResult:
    """Return today's (or the most recent published) Treasury curve.

    The Treasury publishes the CSV per calendar year. We pull the
    current year's file and use the most recent row.

    ``allow_stale`` opts into the fallback this module's docstring
    promises: when the upstream fails, serve the last good copy (up to
    ``STALE_MAX_SECONDS`` old) flagged ``stale=True`` instead of
    propagating the error. Off by default so existing callers — which
    have their own fail-soft handling — keep their exact behaviour.
    """
    year = pd.Timestamp.today().year
    cache_key = f"treasury::yc::{year}"
    if not force_refresh:
        cached = _cache_get(cache_key)
        if cached is not None:
            return cached  # type: ignore[return-value]

    try:
        result = _fetch_yield_curve(year)
    except Exception as exc:
        if not allow_stale:
            raise
        last_good = _cache_peek_expired(cache_key, STALE_MAX_SECONDS)
        if not isinstance(last_good, YieldCurveResult):
            raise
        _logger.warning("macro.yield_curve.serving_stale err=%s as_of=%s", exc, last_good.as_of)
        return replace(last_good, stale=True)

    _cache_set(cache_key, result)
    return result
