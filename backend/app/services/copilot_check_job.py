"""The risk check as a background job: the report the page already uses, run on
the account as it was when the user asked."""

from dataclasses import asdict

from ..core.responses import APIError
from ..schemas.risk import ReportFromActiveRequest
from ..schemas.risk_check import RiskCheck
from . import copilot_scope, risk_profile


def frozen_context(snapshot):
    from libs.auth.active_portfolio import ActivePortfolioContext

    return ActivePortfolioContext(
        portfolio_id=str(snapshot.portfolio_id),
        holdings=snapshot.model_dump()["holdings"],
        cash_balance=snapshot.cash_balance,
        margin_loan=snapshot.margin_loan,
        contributed_capital=snapshot.contributed_capital,
    )


def report(snapshot, user, progress=None):
    """The full risk report for a stored copy of the account, not the live one."""
    from ..api.v1 import risk

    return risk.compute_active_report(
        ReportFromActiveRequest(
            expected_portfolio_id=str(snapshot.portfolio_id),
            include_copilot_check=True,
            history_days=snapshot.history_days,
            risk_free_rate=snapshot.risk_free_rate,
            market_shock=snapshot.market_shock,
        ),
        user,
        active_context=frozen_context(snapshot),
        resolved_profile=risk_profile.ResolvedRiskPreference(
            snapshot.risk_preference,
            snapshot.preference_source,
            snapshot.preference_confirmed_at,
        ),
        progress=progress,
    )


def compute(record, user, progress=None):
    _require_unchanged(record, user)
    check = report(record.snapshot, user, progress).copilot_check
    _require_unchanged(record, user)
    if check is None:
        raise APIError(500, "analysis_failed", "The risk check produced no result.")
    return RiskCheck.model_validate(check.model_dump())


def _require_unchanged(record, user):
    """The check describes what the user holds, so an edit made meanwhile ends
    it. Compared by content and by id: choosing another portfolio is no edit."""
    from libs.auth import portfolios
    from libs.auth.active_portfolio import portfolio_context

    try:
        row = portfolios.get_portfolio(str(record.portfolio_id), access_token=user.access_token)
    except Exception:
        raise APIError(503, "run_storage_unavailable", "The portfolio could not be read.") from None
    asked = copilot_scope.context_digest(asdict(frozen_context(record.snapshot)))
    if row is None or copilot_scope.context_digest(asdict(portfolio_context(row))) != asked:
        raise APIError(409, "portfolio_changed", "Your holdings changed while the check ran.")
