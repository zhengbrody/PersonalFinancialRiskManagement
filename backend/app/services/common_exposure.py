"""What an account's holdings have in common, from returns the risk report already has.

Four plain questions: how strongly do the holdings move with the market now, against the
year before; which of them move together most; which add most of the risk; and how closely
do they move together when the market falls. Each is answered only with enough days.

Pure: nothing is fetched and no report figure changes. It reads price moves only and
knows nothing about what a fund holds.
"""

from __future__ import annotations

from itertools import combinations
from typing import Iterable, Mapping, Optional

import numpy as np
import pandas as pd

from libs.mindmarket_core.portfolio_scoring import account_history

from ..schemas.risk import (
    CommonExposureOut,
    CorrelationByMarketDay,
    MarketLink,
    MovesTogether,
    RiskContributor,
)

YEAR = 252
RECENT = 60  # about a quarter
MIN_BEFORE = 120  # days the recent beta is compared with
MIN_SHARED = 60  # days a pair must share
MIN_MARKET_DAYS = 30  # falling days, and rising days, a pair must share
MIN_MEASURED = 0.5  # of the holdings' value, or nothing is ranked
LARGEST = 15  # pairs are looked for among these, so two tiny holdings never lead
SHOWN = 3


def common_exposure(
    returns: pd.DataFrame,
    weights: Mapping[str, float],
    market: Optional[pd.Series],
    risk_shares: Mapping[str, float],
    *,
    benchmark: str,
    unvalued: Iterable[str] = (),
) -> CommonExposureOut:
    """``returns`` holds the holdings with enough days to count, each on its own days.
    ``weights`` is every valued holding's share, usable prices or not; ``unvalued`` names
    the others, and with any of them the measured share of the whole is unknown."""
    total = sum(weights.values())
    share = {t: weights[t] / total for t in returns.columns if weights.get(t, 0) > 0}
    covered, unvalued = sum(share.values()), set(unvalued)
    base = {
        "benchmark": benchmark,
        "holdings": len({*weights, *unvalued}),
        "measured": len(share),
        "measured_share": None if unvalued else covered,
        "not_measured": sorted({*weights, *unvalued} - set(share)),
        "as_of": returns.index[-1].strftime("%Y-%m-%d") if len(returns) else None,
    }
    if covered < MIN_MEASURED:
        return _unavailable(
            base, "Less than half of your holdings, by value, have enough days of prices."
        )
    account = account_history(share, returns[list(share)])[0]
    if len(account) < MIN_SHARED:
        return _unavailable(
            base, f"Only {len(account)} trading days of prices. {MIN_SHARED} are needed."
        )
    if market is not None:
        market = market.dropna()
    largest = sorted(share, key=share.__getitem__, reverse=True)[:LARGEST]
    year = returns[largest].tail(YEAR)
    return CommonExposureOut(
        status="measured",
        **base,
        market=None if market is None else _market_link(account, market),
        pairs=_pairs(year, share),
        pairs_among=len(largest),
        contributors=_contributors(risk_shares, share),
        correlation=None if market is None else _by_market_day(year, market),
    )


def _unavailable(base: dict, reason: str) -> CommonExposureOut:
    return CommonExposureOut(status="unavailable", reason=reason, **base)


def _market_link(account: pd.Series, market: pd.Series) -> Optional[MarketLink]:
    both = pd.concat([account, market], axis=1, join="inner").dropna().tail(RECENT + YEAR)
    if len(both) < RECENT + MIN_BEFORE:
        return None
    now, now_error = _beta(both.iloc[-RECENT:])
    before, before_error = _beta(both.iloc[:-RECENT])
    if not np.isfinite([now, before, now_error, before_error]).all():
        return None
    change = "about_the_same"
    # Two standard errors: a smaller gap between two betas is ordinary noise.
    if abs(now - before) > 2 * np.hypot(now_error, before_error):
        change = "more" if now > before else "less"
    return MarketLink(
        beta_now=now,
        days_now=RECENT,
        beta_before=before,
        days_before=len(both) - RECENT,
        change=change,
        explained=float(both.corr().iloc[0, 1] ** 2),
    )


def _beta(both: pd.DataFrame) -> tuple[float, float]:
    """Slope of the account on the market, and its standard error."""
    y, x = both.to_numpy().T
    x, y = x - x.mean(), y - y.mean()
    spread = float(x @ x)
    if spread <= 0:
        return float("nan"), float("nan")
    slope = float(x @ y) / spread
    rest = y - slope * x
    return slope, float(np.sqrt(rest @ rest / (len(x) - 2) / spread))


def _pairs(year: pd.DataFrame, share: Mapping[str, float]) -> list[MovesTogether]:
    rows = []
    for a, b in combinations(year.columns, 2):
        both = year[[a, b]].dropna()
        rho = _correlation(both)
        if rho is not None and len(both) >= MIN_SHARED:
            rows.append(
                MovesTogether(
                    a=a,
                    b=b,
                    correlation=rho,
                    days=len(both),
                    share_of_holdings=share[a] + share[b],
                )
            )
    return sorted(rows, key=lambda r: r.correlation, reverse=True)[:SHOWN]


def _correlation(both: pd.DataFrame) -> Optional[float]:
    if len(both) < 2 or (both.std() == 0).any():
        return None
    return float(both.corr().iloc[0, 1])


def _contributors(
    risk_shares: Mapping[str, float], share: Mapping[str, float]
) -> list[RiskContributor]:
    """Only holdings that add risk: a negative share lowers the total."""
    adding = {t: r for t, r in risk_shares.items() if r > 0 and t in share}
    return [
        RiskContributor(ticker=t, share_of_risk=adding[t], share_of_holdings=share[t])
        for t in sorted(adding, key=adding.__getitem__, reverse=True)[:SHOWN]
    ]


def _by_market_day(year: pd.DataFrame, market: pd.Series) -> Optional[CorrelationByMarketDay]:
    """Average correlation of the same pairs on all, falling and rising market days.

    A set of days picked by how the market moved has less market movement in it, which
    lowers any correlation. Falling days therefore compare with rising days, not with all."""
    moved = market.reindex(year.index)
    sets = {"all_days": moved.notna(), "down_days": moved < 0, "up_days": moved > 0}
    found: dict[str, list[float]] = {name: [] for name in sets}
    for pair in combinations(year.columns, 2):
        days = {name: year.loc[rows, list(pair)].dropna() for name, rows in sets.items()}
        if min(len(days["down_days"]), len(days["up_days"])) < MIN_MARKET_DAYS:
            continue
        rho = {name: _correlation(both) for name, both in days.items()}
        if None not in rho.values():
            for name, value in rho.items():
                found[name].append(value)
    if not found["all_days"]:
        return None
    return CorrelationByMarketDay(
        **{name: float(np.mean(values)) for name, values in found.items()},
        days=int(sets["all_days"].sum()),
        days_down=int(sets["down_days"].sum()),
        days_up=int(sets["up_days"].sum()),
        pairs=len(found["all_days"]),
    )
