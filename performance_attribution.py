"""
performance_attribution.py
Performance Attribution Module v1.0
──────────────────────────────────────────────────────────
Each holding against the benchmark · Multi-factor regression attribution
Tracking error · Information ratio · Hit ratio
"""

from typing import Dict, List, Optional, Union

import numpy as np
import pandas as pd

from libs.mindmarket_core.market_calendar import daily_returns
from logging_config import get_logger

logger = get_logger(__name__)

# ══════════════════════════════════════════════════════════════
#  Constants
# ══════════════════════════════════════════════════════════════
TRADING_DAYS = 252

# ══════════════════════════════════════════════════════════════
#  Helper Functions
# ══════════════════════════════════════════════════════════════


def _tracking_error(active_returns: Union[pd.Series, np.ndarray]) -> float:
    """
    Annualized tracking error (standard deviation of active returns).

    Parameters
    ----------
    active_returns : Series or array
        Daily active returns (portfolio minus benchmark).

    Returns
    -------
    float
        Annualized tracking error.
    """
    active = np.asarray(active_returns, dtype=float)
    active = active[np.isfinite(active)]
    if len(active) < 2:
        return 0.0
    return float(np.std(active, ddof=1) * np.sqrt(TRADING_DAYS))


def _information_ratio(active_returns: Union[pd.Series, np.ndarray]) -> float:
    """
    Information ratio: annualized mean active return / annualized tracking error.

    IR = mean(active) / std(active) * sqrt(252)

    Parameters
    ----------
    active_returns : Series or array
        Daily active returns.

    Returns
    -------
    float
        Information ratio, or 0.0 if tracking error is negligible.
    """
    active = np.asarray(active_returns, dtype=float)
    active = active[np.isfinite(active)]
    if len(active) < 2:
        return 0.0
    std = np.std(active, ddof=1)
    if std < 1e-12:
        return 0.0
    return float(np.mean(active) / std * np.sqrt(TRADING_DAYS))


def _hit_ratio(active_returns: Union[pd.Series, np.ndarray]) -> float:
    """
    Hit ratio: percentage of periods with positive active return.

    Parameters
    ----------
    active_returns : Series or array
        Active returns per period.

    Returns
    -------
    float
        Hit ratio in [0, 1].
    """
    active = np.asarray(active_returns, dtype=float)
    active = active[np.isfinite(active)]
    if len(active) == 0:
        return 0.0
    return float(np.sum(active > 0) / len(active))


# ══════════════════════════════════════════════════════════════
#  1. Factor-Based Attribution (Multi-Factor Regression)
# ══════════════════════════════════════════════════════════════


def factor_attribution(
    returns: Union[pd.Series, np.ndarray],
    factor_returns: pd.DataFrame,
    factor_names: Optional[List[str]] = None,
) -> Dict:
    """
    Multi-factor regression attribution.

    R_portfolio = alpha + sum(beta_i * F_i) + epsilon

    Uses OLS via numpy.linalg.lstsq to decompose portfolio returns into
    factor contributions, alpha, and residual.

    Parameters
    ----------
    returns : Series or 1-D array
        Portfolio daily returns (T observations).
    factor_returns : DataFrame
        T x K DataFrame of daily factor returns. Columns are factor names.
    factor_names : list of str, optional
        Subset of columns to use. If None, all columns are used.

    Returns
    -------
    dict
        alpha : float (annualized)
        factor_betas : dict {factor_name: beta}
        factor_contributions : dict {factor_name: annualized contribution}
        r_squared : float
        residual_return : float (annualized)
        attribution_df : DataFrame summarizing per-factor attribution
    """
    logger.info(
        "attribution.factor.start",
        n_observations=len(returns),
        n_factors=factor_returns.shape[1] if factor_names is None else len(factor_names),
    )

    # Align data
    if isinstance(returns, np.ndarray):
        returns = pd.Series(returns)

    if factor_names is not None:
        factor_returns = factor_returns[factor_names]
    else:
        factor_names = list(factor_returns.columns)

    # Align indices — inner join on dates
    common_idx = returns.dropna().index.intersection(factor_returns.dropna().index)
    y = returns.loc[common_idx].values.astype(float)
    X_factors = factor_returns.loc[common_idx].values.astype(float)

    n_obs = len(y)
    n_factors = X_factors.shape[1]

    if n_obs < n_factors + 2:
        logger.warning(
            "attribution.factor.insufficient_data",
            n_observations=n_obs,
            n_factors=n_factors,
        )
        return {
            "alpha": 0.0,
            "factor_betas": {f: 0.0 for f in factor_names},
            "factor_contributions": {f: 0.0 for f in factor_names},
            "r_squared": 0.0,
            "residual_return": 0.0,
            "attribution_df": pd.DataFrame(),
        }

    # OLS: y = X @ b  where X = [1, F1, F2, ...]
    X = np.column_stack([np.ones(n_obs), X_factors])
    coeffs, residuals, rank, sv = np.linalg.lstsq(X, y, rcond=None)
    if rank < X.shape[1]:
        logger.warning("attribution.factor.rank_deficient", rank=rank, expected=X.shape[1])

    alpha_daily = coeffs[0]
    betas = coeffs[1:]

    # Fitted values and residuals
    y_hat = X @ coeffs
    eps = y - y_hat

    # R-squared
    ss_res = np.sum(eps**2)
    ss_tot = np.sum((y - np.mean(y)) ** 2)
    r_squared = 1.0 - ss_res / ss_tot if ss_tot > 1e-16 else 0.0

    # Factor contributions (annualized)
    factor_means = np.mean(X_factors, axis=0)
    factor_contributions = {}
    factor_betas_dict = {}
    rows = []

    for i, fname in enumerate(factor_names):
        beta_i = float(betas[i])
        contrib_daily = beta_i * factor_means[i]
        contrib_annual = contrib_daily * TRADING_DAYS
        factor_betas_dict[fname] = beta_i
        factor_contributions[fname] = contrib_annual
        rows.append(
            {
                "factor": fname,
                "beta": beta_i,
                "factor_mean_daily": factor_means[i],
                "contribution_daily": contrib_daily,
                "contribution_annual": contrib_annual,
            }
        )

    alpha_annual = float(alpha_daily * TRADING_DAYS)
    residual_annual = float(np.mean(eps) * TRADING_DAYS)

    rows.append(
        {
            "factor": "Alpha",
            "beta": np.nan,
            "factor_mean_daily": np.nan,
            "contribution_daily": alpha_daily,
            "contribution_annual": alpha_annual,
        }
    )
    rows.append(
        {
            "factor": "Residual",
            "beta": np.nan,
            "factor_mean_daily": np.nan,
            "contribution_daily": np.mean(eps),
            "contribution_annual": residual_annual,
        }
    )

    attribution_df = pd.DataFrame(rows).set_index("factor")

    logger.info(
        "attribution.factor.complete",
        alpha_annual=round(alpha_annual, 6),
        r_squared=round(r_squared, 4),
        n_factors=n_factors,
    )

    return {
        "alpha": alpha_annual,
        "factor_betas": factor_betas_dict,
        "factor_contributions": factor_contributions,
        "r_squared": float(r_squared),
        "residual_return": residual_annual,
        "attribution_df": attribution_df,
    }


# ══════════════════════════════════════════════════════════════
#  2. High-Level Attribution Summary
# ══════════════════════════════════════════════════════════════


def _against_benchmark(weights: pd.Series, prices: pd.DataFrame, benchmark: str) -> Dict:
    """Each holding's share of the gap from the benchmark: its weight times how
    far its own return was from the benchmark's. With weights that sum to 1 they
    add up to the whole gap.

    There is no split into sector choice and stock choice. That needs the
    benchmark's own sector weights, and one fund's price does not have them.
    """
    if benchmark not in prices.columns:
        return {"portfolio_return": None, "benchmark_return": None, "holdings": []}
    # First price to last: a skipped day still counts in the period
    period = (prices.iloc[-1] / prices.iloc[0] - 1.0).astype(float)
    market = float(period[benchmark])
    rows = []
    for ticker, weight in weights.items():
        own = float(period[ticker])
        known = np.isfinite(own) and np.isfinite(market)
        rows.append(
            {
                "ticker": ticker,
                "weight": float(weight),
                "period_return": own if np.isfinite(own) else None,
                "ahead": float(weight) * (own - market) if known else None,
            }
        )
    rows.sort(key=lambda row: (row["ahead"] is None, -(row["ahead"] or 0.0)))
    total = float((weights * period[weights.index]).sum(skipna=False))
    return {
        "portfolio_return": total if np.isfinite(total) else None,
        "benchmark_return": market if np.isfinite(market) else None,
        "holdings": rows,
    }


def get_attribution_summary(
    weights: pd.Series,
    prices: pd.DataFrame,
    benchmark_ticker: str = "SPY",
) -> Dict:
    """
    How far each holding put the portfolio ahead of the benchmark, plus factor
    attribution, tracking error, information ratio, and hit ratio.

    Parameters
    ----------
    weights : Series
        Ticker -> portfolio weight.
    prices : DataFrame
        DatetimeIndex x tickers closing prices, on the days every holding and the
        benchmark have one. Without the benchmark there is no comparison.
    benchmark_ticker : str
        Column name for the benchmark in `prices`.

    Returns
    -------
    dict
        portfolio_return : float over the whole period, or None
        benchmark_return : float over the whole period, or None
        holdings : list of {ticker, weight, period_return, ahead}, most ahead first
        factor : dict (factor attribution results, or None)
        tracking_error : float
        information_ratio : float
        hit_ratio : float
        active_return_annual : float
    """
    returns = daily_returns(prices).dropna(how="all")
    logger.info(
        "attribution.summary.start",
        n_tickers=len(weights),
        n_days=len(returns),
        benchmark=benchmark_ticker,
    )

    result: Dict = {}
    portfolio_tickers = [t for t in weights.index if t in returns.columns]

    # ── Portfolio daily returns ────────────────────────────────
    w_aligned = weights[portfolio_tickers]
    port_daily = returns[portfolio_tickers].dot(w_aligned)

    # ── Benchmark daily returns ────────────────────────────────
    has_benchmark = benchmark_ticker in returns.columns
    if has_benchmark:
        bench_daily = returns[benchmark_ticker]
        active_daily = port_daily - bench_daily
        active_daily = active_daily.dropna()
    else:
        logger.warning(
            "attribution.summary.no_benchmark",
            benchmark=benchmark_ticker,
        )
        active_daily = port_daily  # treat as absolute returns

    # ── Tracking error, IR, hit ratio ──────────────────────────
    result["tracking_error"] = _tracking_error(active_daily)
    result["information_ratio"] = _information_ratio(active_daily)
    result["hit_ratio"] = _hit_ratio(active_daily)
    result["active_return_annual"] = float(np.mean(active_daily) * TRADING_DAYS)

    result.update(_against_benchmark(w_aligned, prices, benchmark_ticker))

    # ── Factor attribution ─────────────────────────────────────
    factor_result = None
    # Use benchmark and common factor ETFs available in the returns DataFrame
    factor_candidates = ["SPY", "QQQ", "GLD", "TLT", "IWM", "VTV"]
    available_factors = [f for f in factor_candidates if f in returns.columns]

    if len(available_factors) > 0:
        try:
            factor_ret_df = returns[available_factors].copy()
            factor_result = factor_attribution(
                returns=port_daily,
                factor_returns=factor_ret_df,
                factor_names=available_factors,
            )
        except Exception as e:
            logger.error("attribution.summary.factor_failed", error=str(e))
            factor_result = None

    result["factor"] = factor_result

    logger.info(
        "attribution.summary.complete",
        tracking_error=round(result["tracking_error"], 6),
        information_ratio=round(result["information_ratio"], 4),
        hit_ratio=round(result["hit_ratio"], 4),
        active_return_annual=round(result["active_return_annual"], 6),
        n_holdings=len(result["holdings"]),
        has_factor=factor_result is not None,
    )

    return result
