"""Signed evidence for an account comparison: receipt, save, read, review.

A result leaves the server with a receipt: the captured inputs and the figures,
signed. Saving checks the signature, recalculates from the captured inputs and
stores the bytes through the same database function as the other comparisons.
The title and dates the user chose are inside the signed record; the matching
``risk_plans`` columns are a copy for lists and are never read as evidence.
"""

import logging
import math
from dataclasses import asdict
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any, Literal
from uuid import UUID
from zoneinfo import ZoneInfo

import pandas as pd
from pydantic import AwareDatetime, BaseModel, ConfigDict, FiniteFloat, model_validator

from libs.auth.active_portfolio import ActivePortfolioContext

from ..core.config import get_settings
from ..core.responses import APIError
from ..schemas.account_compare import (
    AccountComparison,
    AccountPlanReview,
    CompareSide,
    CompareSnapshot,
    PlanResult,
    ReviewChange,
    SaveAccountPlan,
    SavedAccountPlan,
)
from ..schemas.copilot_compare import ComparisonReceipt
from . import account_compare, comparison_replay, comparison_save, risk_plans
from . import signed_plan_records as signing
from .account_math import usd

_log = logging.getLogger(__name__)

DOMAIN = "account-compare"
# Written to ``risk_plans.proposed_changes`` so a list can tell which page opens
# the plan. A hint only: the signature decides what the record is.
PLAN_KIND = "account_compare"
MAX_AGE_SECONDS = 900
# The database function titles every plan it stores this way.
_DATABASE_TITLE = "Test reducing "
# How far the watched figure must move, relative to the saved one, to be called out.
MATERIAL_MOVE = 0.05
# Past this, an old close reread today was rescaled by a split, not by dividends
# or a provider's rounding.
SPLIT_MOVE = Decimal("0.15")


class SignedResult(BaseModel):
    """``assumptions``, ``baseline``, ``candidate`` and ``limitations`` are the
    names the database function copies into the draft plan."""

    model_config = ConfigDict(extra="forbid")
    result_id: UUID
    portfolio_id: UUID
    methodology_version: str
    assumptions: dict[str, Any]
    baseline: CompareSide
    candidate: CompareSide
    limitations: list[str]
    snapshot: CompareSnapshot
    shock_pct: FiniteFloat
    loss_limit_usd: FiniteFloat | None
    plan: PlanResult


class SignedComparison(BaseModel):
    model_config = ConfigDict(extra="forbid")
    version: Literal[1] = 1
    user_id: UUID
    captured_at: AwareDatetime
    account: comparison_replay.AccountInputs
    portfolio_revision: UUID
    prices: comparison_replay.PriceMatrix
    sources: dict[str, str]
    basis: dict[str, str]
    result: SignedResult

    @model_validator(mode="after")
    def consistent(self) -> "SignedComparison":
        if (
            self.result.portfolio_id != self.account.portfolio_id
            or self.result.snapshot.captured_at != self.captured_at
            or self.result.plan.result_id != self.result.result_id
            or self.result.candidate != self.result.plan.side
        ):
            raise ValueError("Snapshot mismatch")
        return self

    def capture(self) -> account_compare.Capture:
        return account_compare.Capture(
            context=self.account.context(),
            prices=self.prices.frame(),
            sources=self.sources,
            basis=self.basis,
            captured_at=self.captured_at,
            risk_preference=self.result.snapshot.risk_preference,
        )


class AccountConfirmation(comparison_save.Confirmation):
    """The user's own words and dates, signed with the figures they saw."""

    title: str
    watch_metric: str
    review_at: AwareDatetime | None = None


# ── receipts ───────────────────────────────────────────────────────


def saving_enabled() -> bool:
    settings = get_settings()
    return bool(
        settings.copilot_comparison_save_enabled
        and settings.copilot_comparison_replay_enabled
        and len(settings.risk_run_signing_secret.encode()) >= 32
    )


def require_enabled() -> None:
    if not saving_enabled():
        raise APIError(503, "account_save_unavailable", "Saving is not available right now.")


def _untrusted() -> APIError:
    return APIError(
        409, "untrusted_account_plan", "This result could not be verified. Run a new comparison."
    )


def _assumptions(result: AccountComparison, plan: PlanResult) -> dict[str, Any]:
    changes = plan.plan.changes
    sold = [c.ticker for c in changes if c.amount_usd < 0]
    return {
        "kind": PLAN_KIND,
        "ticker": (sold or [c.ticker for c in changes] or ["nothing"])[0],
        **plan.plan.model_dump(mode="json"),
        "shock_pct": result.shock_pct,
        "loss_limit_usd": result.loss_limit_usd,
    }


def with_receipts(
    user_id: str,
    capture: account_compare.Capture,
    revision: UUID,
    result: AccountComparison,
) -> AccountComparison:
    """One receipt per comparable plan, so each can be saved once on its own.

    A result too large to sign is still a valid comparison; it just can't be
    saved."""
    plans: list[PlanResult] = []
    for plan in result.plans:
        if plan.comparable:
            try:
                record, signature = signing.sign(
                    SignedComparison(
                        user_id=user_id,
                        captured_at=capture.captured_at,
                        account=comparison_replay.AccountInputs(**asdict(capture.context)),
                        portfolio_revision=revision,
                        prices=comparison_replay.PriceMatrix.capture(capture.prices),
                        sources=capture.sources,
                        basis=capture.basis,
                        result=SignedResult(
                            result_id=plan.result_id,
                            portfolio_id=result.portfolio_id,
                            methodology_version=result.snapshot.methodology_version,
                            assumptions=_assumptions(result, plan),
                            baseline=result.baseline,
                            candidate=plan.side,
                            limitations=result.limitations,
                            snapshot=result.snapshot,
                            shock_pct=result.shock_pct,
                            loss_limit_usd=result.loss_limit_usd,
                            plan=plan,
                        ),
                    ),
                    DOMAIN,
                    "receipt",
                )
            except (APIError, ValueError) as exc:
                _log.warning("account_compare.receipt_failed err=%s", type(exc).__name__)
            else:
                receipt = ComparisonReceipt(record=record, signature=signature, save_available=True)
                plan = plan.model_copy(update={"receipt": receipt})
        plans.append(plan)
    return result.model_copy(
        update={"plans": plans, "save_available": any(p.receipt is not None for p in plans)}
    )


def read_receipt(
    receipt: ComparisonReceipt, user_id: str, portfolio_id: str, result_id: str
) -> SignedComparison:
    """Authenticate the bytes BEFORE parsing them, then every scope in them."""
    try:
        signing.verify(
            receipt.record,
            receipt.signature,
            DOMAIN,
            "receipt",
            limit=comparison_replay.MAX_BYTES,
        )
        signed = SignedComparison.model_validate_json(receipt.record)
        if (
            str(signed.user_id) != user_id
            or str(signed.account.portfolio_id) != portfolio_id
            or str(signed.result.result_id) != result_id
        ):
            raise ValueError("Invalid scope")
    except ValueError:
        raise _untrusted() from None
    return signed


# ── recalculating ──────────────────────────────────────────────────


def _same(a: Any, b: Any, *, estimate: bool = False) -> bool:
    """Equal, allowing the last bit of the historical estimates to differ: those
    come from floating-point sums that are not bit-stable. Money is exact."""
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(
            _same(a[k], b[k], estimate=estimate or k == "historical") for k in a
        )
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y, estimate=estimate) for x, y in zip(a, b))
    if estimate and isinstance(a, float) and isinstance(b, float):
        return math.isclose(a, b, rel_tol=1e-9, abs_tol=1e-12)
    return a == b


def reproduces(signed: SignedComparison) -> bool:
    """Do today's rules give the saved figures from the saved inputs?"""
    result = signed.result
    if result.methodology_version != account_compare.METHODOLOGY_VERSION:
        return False
    try:
        again = account_compare.compare(
            signed.capture(),
            [result.plan.plan],
            shock_pct=result.shock_pct,
            loss_limit_usd=result.loss_limit_usd,
            plan_risk_preference=result.snapshot.plan_risk_preference,
            result_ids=[result.result_id],
        )
    except APIError:
        return False
    return all(
        _same(now.model_dump(mode="json"), then.model_dump(mode="json"))
        for now, then in (
            (again.baseline, result.baseline),
            (again.plans[0], result.plan),
            (again.snapshot, result.snapshot),
        )
    )


# ── saving and reading ─────────────────────────────────────────────


def default_title(result: PlanResult) -> str:
    if result.kind == "preference_only":
        return "Same holdings, another risk preference"
    if not result.plan.changes:
        return "Keep the account as it is"
    parts = [
        f"{'Sell' if c.amount_usd < 0 else 'Buy'} {account_compare.dollars(abs(c.amount_usd))} of {c.ticker}"
        for c in result.plan.changes
    ]
    title = "What if: " + ", ".join(parts)
    return title if len(title) <= 120 else title[:117] + "..."


def verified_row(
    row: dict, user_id: str, portfolio_id: str
) -> tuple[SavedAccountPlan, SignedComparison, ComparisonReceipt]:
    """Authenticate a stored record and all its bindings. Never recalculates, so
    an old plan stays readable after the calculation changes."""
    try:
        record, plan_id = row["record"], row["plan_id"]
        signing.verify(
            record,
            row["signature"],
            DOMAIN,
            "confirmation",
            limit=comparison_save.MAX_CONFIRMATION_BYTES,
        )
        proof = AccountConfirmation.model_validate_json(record)
        if (
            str(proof.user_id) != user_id
            or row["user_id"] != user_id
            or str(proof.portfolio_id) != row["portfolio_id"]
            or str(proof.plan_id) != plan_id
        ):
            raise ValueError("Invalid scope")
        signed = read_receipt(proof.receipt, user_id, row["portfolio_id"], plan_id)
        age = (proof.confirmed_at - signed.captured_at).total_seconds()
        if not 0 <= age <= MAX_AGE_SECONDS:
            raise ValueError("Invalid confirmation time")
    except (ValueError, KeyError, TypeError, AttributeError):
        raise _untrusted() from None
    if row["portfolio_id"] != portfolio_id:
        raise APIError(
            409, "portfolio_changed", "This plan belongs to another portfolio. Switch to it first."
        )
    result = signed.result
    saved = SavedAccountPlan(
        plan_id=proof.plan_id,
        portfolio_id=proof.portfolio_id,
        title=proof.title,
        confirmed_at=proof.confirmed_at,
        review_at=proof.review_at,
        watch_metric=proof.watch_metric,
        snapshot=result.snapshot,
        shock_pct=result.shock_pct,
        loss_limit_usd=result.loss_limit_usd,
        baseline=result.baseline,
        plan=result.plan,
    )
    return saved, signed, proof.receipt


def load(
    access_token: str, user_id: str, portfolio_id: str, plan_id: str
) -> tuple[SavedAccountPlan, SignedComparison]:
    signing.key(DOMAIN, "confirmation")  # 503 when no key is configured
    row = comparison_save._existing(access_token, user_id, plan_id)
    if row is None:
        raise APIError(404, "account_plan_missing", "No saved plan was found.")
    saved, signed, _ = verified_row(row, user_id, portfolio_id)
    _copy_to_list(access_token, user_id, saved)
    return saved, signed


def save(
    access_token: str, user_id: str, result_id: str, body: SaveAccountPlan
) -> SavedAccountPlan:
    require_enabled()
    portfolio_id = str(body.expected_portfolio_id)
    signed = read_receipt(body.receipt, user_id, portfolio_id, result_id)
    prior = comparison_save._existing(access_token, user_id, result_id)
    if prior is not None:
        # The first answer may have been lost. Return what is stored, whatever
        # happened to the account or the clock since.
        return _stored(access_token, user_id, portfolio_id, prior, body.receipt)
    now = comparison_replay.utcnow()
    if not 0 <= (now - signed.captured_at).total_seconds() <= MAX_AGE_SECONDS:
        raise APIError(
            409, "comparison_expired", "These prices are too old to save. Run the comparison again."
        )
    if body.review_at is not None and body.review_at <= now:
        raise APIError(422, "invalid_review_date", "Choose a review date in the future.")
    if not reproduces(signed):
        raise APIError(
            409, "comparison_version_changed", "The calculation changed. Run the comparison again."
        )
    title = (body.title or "").strip() or default_title(signed.result.plan)
    record, signature = _confirm(user_id, portfolio_id, result_id, body, title, now)
    row = comparison_save.store(access_token, record, signature)
    return _stored(access_token, user_id, portfolio_id, row, body.receipt)


def _confirm(
    user_id: str,
    portfolio_id: str,
    result_id: str,
    body: SaveAccountPlan,
    title: str,
    now: datetime,
) -> tuple[str, str]:
    return signing.sign(
        AccountConfirmation(
            user_id=user_id,
            portfolio_id=portfolio_id,
            plan_id=result_id,
            confirmed_at=now,
            receipt=body.receipt.model_copy(update={"save_available": False}),
            title=title,
            watch_metric=body.watch_metric,
            review_at=body.review_at,
        ),
        DOMAIN,
        "confirmation",
        limit=comparison_save.MAX_CONFIRMATION_BYTES,
    )


def _stored(
    access_token: str, user_id: str, portfolio_id: str, row: dict, receipt: ComparisonReceipt
) -> SavedAccountPlan:
    saved, _, stored = verified_row(row, user_id, portfolio_id)
    if stored.record != receipt.record:
        raise APIError(
            409, "comparison_conflict", "This result was already saved with different figures."
        )
    _copy_to_list(access_token, user_id, saved)
    return saved


def _copy_to_list(access_token: str, user_id: str, saved: SavedAccountPlan) -> None:
    """Copy the title and date to the plan list. The plan is already saved, so a
    failure here is logged and tried again whenever the plan is opened."""
    plan_id = str(saved.plan_id)
    try:
        row = risk_plans.get_plan(access_token, user_id, plan_id)
        # Only replace the database's own title, never one the user edited.
        if row and str(row.get("title", "")).startswith(_DATABASE_TITLE):
            fields: dict[str, Any] = {"title": saved.title}
            if saved.review_at is not None:
                fields["review_at"] = saved.review_at.isoformat()
            risk_plans.update_plan(access_token, user_id, plan_id, fields)
    except Exception as exc:  # noqa: BLE001
        _log.warning("account_compare.list_copy_failed err=%s", type(exc).__name__)


# ── review ─────────────────────────────────────────────────────────


def history_days(signed: SignedComparison, now: datetime) -> int:
    """Enough history to reread the saved day's prices today."""
    return max(365, (now - signed.captured_at).days + 15)


def review_symbols(signed: SignedComparison, context: ActivePortfolioContext) -> list[str]:
    planned = (c.ticker for c in signed.result.plan.plan.changes)
    return sorted({*signed.account.holdings, *planned, *account_compare.stock_tickers(context)})


def _closes_on(prices: pd.DataFrame, day: str) -> dict[str, Decimal]:
    row = prices.loc[prices.index.strftime("%Y-%m-%d") == day].iloc[0]
    return {t: Decimal(str(float(v))) for t, v in row.items() if pd.notna(v)}


def _watched(saved: SavedAccountPlan, side: CompareSide) -> float | None:
    if saved.watch_metric == "scenario_loss":
        return max(0.0, -side.scenario_pnl_usd)
    if saved.watch_metric == "largest_position":
        return side.largest_position_weight
    if saved.watch_metric == "leverage":
        return side.leverage
    return side.historical.annual_volatility if side.historical else None


def _watched_text(metric: str, value: float) -> str:
    if metric == "scenario_loss":
        return account_compare.dollars(value)
    return f"{value:.2f}x" if metric == "leverage" else f"{value:.1%}"


_WATCH_LABEL = {
    "scenario_loss": "The loss in your scenario",
    "largest_position": "Your largest holding's share",
    "leverage": "Your leverage",
    "volatility": "The yearly swing estimate",
}


def _material(saved: SavedAccountPlan, now: CompareSide) -> tuple[bool | None, str | None]:
    """Did the figure the user chose to watch move by 5% or more, or cross
    their own limit, between the saved account and today's?"""
    then_value, now_value = _watched(saved, saved.baseline), _watched(saved, now)
    if then_value is None or now_value is None:
        return None, "The figure you chose to watch can't be calculated on both dates."
    then_room, now_room = saved.baseline.limit_remaining_usd, now.limit_remaining_usd
    crossed = (
        saved.watch_metric == "scenario_loss"
        and then_room is not None
        and now_room is not None
        and (then_room < 0) != (now_room < 0)
    )
    moved = abs(now_value - then_value) >= MATERIAL_MOVE * abs(then_value) and (
        now_value != then_value
    )
    label = _WATCH_LABEL[saved.watch_metric]
    then_text = _watched_text(saved.watch_metric, then_value)
    now_text = _watched_text(saved.watch_metric, now_value)
    text = (
        f"{label} is still {now_text}."
        if then_text == now_text
        else f"{label} was {then_text} and is now {now_text}."
    )
    return crossed or moved, text


def _split_ratio(prices: pd.DataFrame, ticker: str, day: str, saved_close: Decimal) -> Decimal:
    """Saved close over the same day's close as quoted today: 2 after a 2-for-1."""
    series = prices[ticker].dropna() if ticker in prices else pd.Series(dtype=float)
    same_day = [v for stamp, v in series.items() if stamp.date().isoformat() == day]
    if not same_day:
        return Decimal(1)
    ratio = saved_close / Decimal(str(float(same_day[0])))
    return ratio if abs(ratio - 1) > SPLIT_MOVE else Decimal(1)


def _change(
    signed: SignedComparison,
    now_side: CompareSide,
    context: ActivePortfolioContext,
    then_closes: dict[str, Decimal],
    closes: dict[str, Decimal],
    ratios: dict[str, Decimal],
) -> ReviewChange:
    """Today's net equity minus the saved one, in dollars that add up.

    price: the saved shares at today's price; holdings: different shares, at
    today's price; cash and loan: recorded changes, including sale proceeds and
    deposits, which can't be told apart here; unexplained: the rest, normally
    nothing or a cent of rounding."""
    saved, held = signed.account, signed.account.holdings
    total = Decimal(str(now_side.net_equity)) - Decimal(str(signed.result.baseline.net_equity))
    cash = usd(
        (Decimal(str(context.cash_balance)) - Decimal(str(context.margin_loan)))
        - (Decimal(str(saved.cash_balance)) - Decimal(str(saved.margin_loan)))
    )
    price = holdings = None
    if all(t in closes for t in held):
        # Otherwise a holding since sold has no price today, and how much of
        # the change was price can't be known.
        price_sum = holdings_sum = Decimal(0)
        for ticker in {*held, *context.holdings}:
            then = Decimal(str(held[ticker]["shares"])) if ticker in held else Decimal(0)
            now = context.holdings.get(ticker, {}).get("shares", 0)
            if ticker in held:
                price_sum += then * (ratios[ticker] * closes[ticker] - then_closes[ticker])
                then *= ratios[ticker]
            holdings_sum += (Decimal(str(now)) - then) * closes[ticker]
        price, holdings = usd(price_sum), usd(holdings_sum)
    known = sum((Decimal(str(v)) for v in (price, holdings, cash) if v is not None), Decimal(0))
    return ReviewChange(
        price_effect_usd=price,
        holdings_effect_usd=holdings,
        cash_and_loan_effect_usd=cash,
        unexplained_usd=usd(total - known),
    )


def _stale(
    saved: SavedAccountPlan,
    signed: SignedComparison,
    context: ActivePortfolioContext,
    then_closes: dict[str, Decimal],
    closes: dict[str, Decimal],
    ratios: dict[str, Decimal],
    preference: int,
) -> list[str]:
    """What the plan took for granted that is no longer so, in plain words."""
    notes: list[str] = []
    changed = {c.ticker: c.amount_usd for c in saved.plan.plan.changes}
    for ticker, holding in sorted(signed.account.holdings.items()):
        current = context.holdings.get(ticker)
        shares_then = float(holding["shares"])
        shares_now = float(current["shares"]) if current else 0.0
        if ratios[ticker] != 1:
            notes.append(
                f"{ticker} looks like it had a share split since then. Check that your share "
                "count is up to date."
            )
        if current is None:
            notes.append(f"{ticker} is no longer in your holdings.")
        elif shares_now != shares_then:
            notes.append(
                f"You held {shares_then:g} shares of {ticker} and now hold {shares_now:g}."
            )
        amount = changed.get(ticker, 0)
        if amount < 0 and current is not None and ticker in closes:
            worth = usd(Decimal(str(shares_now)) * closes[ticker])
            if worth < -amount:
                notes.append(
                    f"Your {ticker} is worth {account_compare.dollars(worth)}, less than the "
                    f"{account_compare.dollars(-amount)} in the plan."
                )
    for ticker in sorted(set(context.holdings) - set(signed.account.holdings)):
        notes.append(f"{ticker} is new in your holdings.")
    for ticker in changed:
        if ticker in closes:
            move = float(ratios[ticker] * closes[ticker] / then_closes[ticker] - 1)
            if abs(move) >= MATERIAL_MOVE:
                notes.append(
                    f"{ticker} is {'up' if move > 0 else 'down'} {abs(move):.1%} since the plan."
                )
    for label, then, current_value in (
        ("cash", signed.account.cash_balance, context.cash_balance),
        ("loan", signed.account.margin_loan, context.margin_loan),
    ):
        if then != current_value:
            notes.append(
                f"Your recorded {label} was {account_compare.dollars(then)} and is now "
                f"{account_compare.dollars(current_value)}."
            )
    if preference != saved.snapshot.risk_preference:
        notes.append("You changed your risk preference. This review still uses the old one.")
    return notes


def ledger_matches(saved: SavedAccountPlan, events: list[dict[str, Any]]) -> bool:
    """Every ticker in the plan has an imported trade the same way on a LATER
    day. The ledger has no time of day, so a trade on the day itself could have
    come first. This is a match in direction, not proof the plan was followed."""
    wanted = {(c.ticker, "sell" if c.amount_usd < 0 else "buy") for c in saved.plan.plan.changes}
    day = saved.confirmed_at.astimezone(ZoneInfo("America/New_York")).date().isoformat()
    traded = {
        (e.get("ticker"), e.get("kind"))
        for e in events
        if not e.get("option_type") and str(e.get("occurred_on") or "") > day
    }
    return bool(wanted) and wanted <= traded


def review(
    saved: SavedAccountPlan,
    signed: SignedComparison,
    context: ActivePortfolioContext,
    raw_prices: pd.DataFrame,
    provenance: dict[str, dict[str, str]],
    *,
    risk_preference: int,
    events: list[dict[str, Any]],
    now: datetime,
) -> AccountPlanReview:
    """The saved account next to today's, with the saved scenario and limit."""
    if not reproduces(signed):
        return AccountPlanReview(
            saved=saved,
            reviewed_at=now,
            status="version_changed",
            status_detail=(
                "The way these figures are calculated has changed since you saved this, so the "
                "two dates can't be compared. Run a new comparison."
            ),
        )
    evidence = "ledger_matches_direction" if ledger_matches(saved, events) else "none"
    prices = account_compare.clean_prices(raw_prices, review_symbols(signed, context))
    cutoff = pd.Timestamp(now.date() - timedelta(days=365), tz=prices.index.tz)
    held = account_compare.stock_tickers(context)
    try:
        today = account_compare.compare(
            account_compare.Capture(
                context=context,
                prices=prices.loc[prices.index >= cutoff, held],
                sources=provenance["by_ticker"],
                basis=provenance["basis"],
                captured_at=now,
                risk_preference=saved.snapshot.risk_preference,
            ),
            [],
            shock_pct=saved.shock_pct,
            loss_limit_usd=saved.loss_limit_usd,
        )
    except APIError as exc:
        if exc.code not in {"account_incomplete", "unsupported_leverage", "invalid_account"}:
            raise
        return AccountPlanReview(
            saved=saved,
            reviewed_at=now,
            status="account_incomplete",
            status_detail=exc.message,
            execution_evidence=evidence,
        )
    day = today.snapshot.price_as_of
    closes = _closes_on(prices, day)
    then_day = signed.result.snapshot.price_as_of
    then_closes = _closes_on(signed.prices.frame(), then_day)
    ratios = {t: _split_ratio(prices, t, then_day, v) for t, v in then_closes.items()}
    material, detail = _material(saved, today.baseline)
    return AccountPlanReview(
        saved=saved,
        reviewed_at=now,
        status="comparable",
        status_detail=detail,
        now=today.baseline,
        now_price_as_of=day,
        net_equity_change=_change(signed, today.baseline, context, then_closes, closes, ratios),
        execution_evidence=evidence,
        stale_assumptions=_stale(
            saved, signed, context, then_closes, closes, ratios, risk_preference
        ),
        material_change=material,
    )
