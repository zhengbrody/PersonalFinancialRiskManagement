"""
performance_attribution.py
Performance Attribution Module v1.0
──────────────────────────────────────────────────────────
Brinson-Hood-Beebower sector attribution · Multi-factor regression
attribution · Tracking error · Information ratio · Hit ratio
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

# Canonical sector map lives in portfolio_config.py; re-exported here as
# DEFAULT_SECTOR_MAP for the public sector-attribution functions below
# (and for pages/9_Quant_Lab.py which imports the name directly).
from portfolio_config import SECTOR_MAP as DEFAULT_SECTOR_MAP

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
#  1. Brinson-Hood-Beebower Attribution
# ══════════════════════════════════════════════════════════════


def brinson_attribution(
    portfolio_weights: Dict[str, float],
    benchmark_weights: Dict[str, float],
    portfolio_returns: Dict[str, float],
    benchmark_returns: Dict[str, float],
    sector_map: Optional[Dict[str, str]] = None,
) -> Dict:
    """
    Brinson-Hood-Beebower (BHB) performance attribution.

    Decomposes active return into allocation, selection, and interaction
    effects at the sector level.

    Parameters
    ----------
    portfolio_weights : dict
        Ticker -> portfolio weight (should sum to ~1).
    benchmark_weights : dict
        Ticker -> benchmark weight (should sum to ~1).
    portfolio_returns : dict
        Ticker -> return over the period for portfolio holdings.
    benchmark_returns : dict
        Ticker -> return over the period for benchmark holdings.
    sector_map : dict, optional
        Ticker -> sector name. Defaults to DEFAULT_SECTOR_MAP.

    Returns
    -------
    dict
        total_active_return : float
        allocation_effect : float
        selection_effect : float
        interaction_effect : float
        sector_detail : DataFrame with per-sector breakdown
    """
    logger.info(
        "attribution.brinson.start",
        n_portfolio=len(portfolio_weights),
        n_benchmark=len(benchmark_weights),
    )

    if sector_map is None:
        sector_map = DEFAULT_SECTOR_MAP

    # Collect all tickers
    all_tickers = set(portfolio_weights.keys()) | set(benchmark_weights.keys())

    # Assign sectors — tickers without a mapping go to "Other"
    ticker_sectors = {t: sector_map.get(t, "Other") for t in all_tickers}
    sectors = sorted(set(ticker_sectors.values()))

    # Aggregate weights and returns by sector
    # Portfolio: sector weight = sum of ticker weights in that sector
    #            sector return = weighted-average return within sector
    # Benchmark: analogous

    # Total benchmark return (computed once, used in allocation effect for all sectors)
    total_bm_return = sum(
        benchmark_weights.get(t, 0.0) * benchmark_returns.get(t, 0.0) for t in all_tickers
    )

    sector_rows = []

    for sector in sectors:
        # Tickers in this sector
        tickers_in_sector = [t for t in all_tickers if ticker_sectors[t] == sector]

        # Portfolio aggregation
        pw_sector = sum(portfolio_weights.get(t, 0.0) for t in tickers_in_sector)
        pw_return_num = sum(
            portfolio_weights.get(t, 0.0) * portfolio_returns.get(t, 0.0) for t in tickers_in_sector
        )
        # Guard against division by near-zero sector weight to avoid inf/NaN;
        # sectors with negligible total weight get a zero return attribution.
        pr_sector = pw_return_num / pw_sector if abs(pw_sector) > 1e-12 else 0.0

        # Benchmark aggregation
        bw_sector = sum(benchmark_weights.get(t, 0.0) for t in tickers_in_sector)
        bw_return_num = sum(
            benchmark_weights.get(t, 0.0) * benchmark_returns.get(t, 0.0) for t in tickers_in_sector
        )
        # Guard against division by near-zero sector weight to avoid inf/NaN;
        # sectors with negligible total weight get a zero return attribution.
        br_sector = bw_return_num / bw_sector if abs(bw_sector) > 1e-12 else 0.0

        # BHB decomposition per sector
        allocation = (pw_sector - bw_sector) * (br_sector - total_bm_return)
        selection = bw_sector * (pr_sector - br_sector)
        interaction = (pw_sector - bw_sector) * (pr_sector - br_sector)

        sector_rows.append(
            {
                "sector": sector,
                "portfolio_weight": pw_sector,
                "benchmark_weight": bw_sector,
                "weight_diff": pw_sector - bw_sector,
                "portfolio_return": pr_sector,
                "benchmark_return": br_sector,
                "allocation_effect": allocation,
                "selection_effect": selection,
                "interaction_effect": interaction,
                "total_effect": allocation + selection + interaction,
            }
        )

    sector_df = pd.DataFrame(sector_rows).set_index("sector")

    # A sector with an unknown return makes the total unknown, not smaller
    allocation_total = float(sector_df["allocation_effect"].sum(skipna=False))
    selection_total = float(sector_df["selection_effect"].sum(skipna=False))
    interaction_total = float(sector_df["interaction_effect"].sum(skipna=False))
    total_active = allocation_total + selection_total + interaction_total

    logger.info(
        "attribution.brinson.complete",
        total_active_return=round(total_active, 6),
        allocation=round(allocation_total, 6),
        selection=round(selection_total, 6),
        interaction=round(interaction_total, 6),
        n_sectors=len(sectors),
    )

    return {
        "total_active_return": total_active,
        "allocation_effect": allocation_total,
        "selection_effect": selection_total,
        "interaction_effect": interaction_total,
        "sector_detail": sector_df,
    }


# ══════════════════════════════════════════════════════════════
#  2. Factor-Based Attribution (Multi-Factor Regression)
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
#  3. High-Level Attribution Summary
# ══════════════════════════════════════════════════════════════


def get_attribution_summary(
    weights: pd.Series,
    prices: pd.DataFrame,
    benchmark_ticker: str = "SPY",
    sector_map: Optional[Dict[str, str]] = None,
) -> Dict:
    """
    High-level convenience function that runs Brinson and factor attribution,
    computes tracking error, information ratio, and hit ratio.

    Parameters
    ----------
    weights : Series
        Ticker -> portfolio weight.
    prices : DataFrame
        DatetimeIndex x tickers closing prices, on the days every holding and the
        benchmark have one. The benchmark must be a column (or Brinson is skipped).
    benchmark_ticker : str
        Column name for the benchmark in `prices`.
    sector_map : dict, optional
        Ticker -> sector. Defaults to DEFAULT_SECTOR_MAP.

    Returns
    -------
    dict
        brinson : dict (Brinson attribution results, or None)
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

    if sector_map is None:
        sector_map = DEFAULT_SECTOR_MAP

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

    # ── Brinson attribution (period-level) ─────────────────────
    brinson_result = None
    if has_benchmark:
        try:
            # First price to last: a skipped day still counts in the period
            period = (prices.iloc[-1] / prices.iloc[0] - 1.0).astype(float)
            # A single ETF is the whole benchmark
            bm_weights = {benchmark_ticker: 1.0}

            # Build portfolio weights dict
            pw_dict = {t: float(w_aligned[t]) for t in portfolio_tickers}

            brinson_result = brinson_attribution(
                portfolio_weights=pw_dict,
                benchmark_weights=bm_weights,
                portfolio_returns=period[portfolio_tickers].to_dict(),
                benchmark_returns={benchmark_ticker: period[benchmark_ticker]},
                sector_map=sector_map,
            )
        except Exception as e:
            logger.error("attribution.summary.brinson_failed", error=str(e))
            brinson_result = None

    result["brinson"] = brinson_result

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
        has_brinson=brinson_result is not None,
        has_factor=factor_result is not None,
    )

    return result
