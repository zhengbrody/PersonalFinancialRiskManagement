"""Where watched limits live (migration 0024), seen from two sides.

``LimitStore`` is the owner's: their own JWT, so row security decides what they
see and change. ``MonitorDatabase`` is the job's: no user's token and not the
service key, but a token for the ``risk_monitor`` role, which can read no table
and run three functions. Nothing here logs an amount, a ticker or an id.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

from ..core.config import get_settings
from . import risk_alert_states
from .risk_monitor import METHOD_VERSION, DueLimit, NewCheck, PreviousCheck

MONITOR_ROLE = "risk_monitor"
_TOKEN_LIFE = timedelta(minutes=10)
_NOTICE_KEY = "risk_limit:"
HISTORY = 20


def not_provisioned(exc: Exception) -> bool:
    """Migration 0024 has not been applied (PostgreSQL and PostgREST codes)."""
    return str(getattr(exc, "code", "")) in {"42P01", "42883", "PGRST202", "PGRST205"}


def _client(access_token: str):
    from libs.auth.client import get_supabase

    return get_supabase(access_token=access_token)


# ── the owner's side ───────────────────────────────────────────────


class LimitChanged(Exception):
    """The limit is no longer the version the caller was looking at."""


class LimitStore:
    def __init__(self, access_token: str, user_id: str, portfolio_id: str):
        self._token, self._user, self._portfolio = access_token, user_id, portfolio_id
        self._db = _client(access_token)

    def account_version(self) -> Optional[str]:
        """``None`` when the caller has no such portfolio."""
        rows = (
            self._db.table("portfolios")
            .select("comparison_revision")
            .eq("id", self._portfolio)
            .eq("user_id", self._user)
            .execute()
            .data
        )
        return str(rows[0]["comparison_revision"]) if rows else None

    def limit(self) -> Optional[dict[str, Any]]:
        rows = self._mine(self._db.table("risk_limits").select("*")).execute().data
        return dict(rows[0]) if rows else None

    def save(self, version: int, rule: dict[str, Any]) -> None:
        """Create the limit (``version`` 0) or change exactly that version.

        Asking again for what is already stored succeeds: the first answer may
        have been lost on its way."""
        try:
            if version == 0:
                row = {"portfolio_id": self._portfolio, **rule}
                stored = self._db.table("risk_limits").insert(row).execute().data
            else:
                amounts = {k: rule[k] for k in ("shock_pct", "max_loss_usd")}
                stored = (
                    self._mine(self._db.table("risk_limits").update(amounts))
                    .eq("version", version)
                    .execute()
                    .data
                )
        except Exception as exc:
            if str(getattr(exc, "code", "")) != "23505":  # one already exists
                raise
            stored = None
        if not stored and not self._already(rule):
            raise LimitChanged

    def _already(self, rule: dict[str, Any]) -> bool:
        row = self.limit()
        return row is not None and all(
            Decimal(str(row[k])) == Decimal(str(rule[k])) for k in ("shock_pct", "max_loss_usd")
        )

    def set_status(self, status: str) -> bool:
        """``False`` when there is no limit."""
        query = self._db.table("risk_limits").update({"status": status})
        return bool(self._mine(query).execute().data)

    def delete(self) -> None:
        """Ends the consent. The database removes its checks and read marks."""
        self._mine(self._db.table("risk_limits").delete()).execute()

    def checks(self, limit_id: str, *, notices: bool = False) -> list[dict[str, Any]]:
        query = self._db.table("risk_limit_checks").select("*").eq("limit_id", limit_id)
        if notices:
            query = query.eq("is_notice", True)
        return query.order("number", desc=True).limit(HISTORY).execute().data or []

    def notice_exists(self, limit_id: str, check_id: str) -> bool:
        query = self._db.table("risk_limit_checks").select("id").eq("limit_id", limit_id)
        return bool(query.eq("id", check_id).eq("is_notice", True).execute().data)

    def read_notices(self) -> set[str]:
        states = risk_alert_states.list_states(self._token, self._user, self._portfolio)
        return {
            s["alert_key"].removeprefix(_NOTICE_KEY)
            for s in states
            if s["alert_key"].startswith(_NOTICE_KEY) and s["state"] != "new"
        }

    def mark_read(self, check_id: str) -> None:
        risk_alert_states.upsert_state(
            self._token,
            self._user,
            {
                "portfolio_id": self._portfolio,
                "alert_key": _NOTICE_KEY + check_id,
                "state": "seen",
            },
        )

    def heartbeat(self) -> Optional[dict[str, Any]]:
        rows = self._db.table("risk_monitor_heartbeat").select("session,reported_at").execute().data
        return dict(rows[0]) if rows else None

    def _mine(self, query):
        return query.eq("portfolio_id", self._portfolio).eq("user_id", self._user)


# ── the job's side ─────────────────────────────────────────────────


class NotConfigured(RuntimeError):
    """Without the signing secret there is no identity to act under."""


def monitor_token(now: datetime) -> str:
    """A short-lived token for the job's role.

    No subject and no audience: it is nobody's account, and this API accepts
    neither, so it is useless anywhere but at the database."""
    import jwt

    secret = get_settings().supabase_jwt_secret
    if not secret:
        raise NotConfigured("SUPABASE_JWT_SECRET is not set")
    claims = {"role": MONITOR_ROLE, "iat": now, "exp": now + _TOKEN_LIFE}
    return jwt.encode(claims, secret, algorithm="HS256")


class MonitorDatabase:
    """One pass's connection. The token outlives a pass, never the next one."""

    def __init__(self) -> None:
        self._db = _client(monitor_token(datetime.now(timezone.utc)))
        self._started_at: Optional[str] = None

    def claim(self, session: date, batch: int) -> list[DueLimit]:
        rows = self._call(
            "risk_monitor_claim",
            p_session=session.isoformat(),
            p_method=METHOD_VERSION,
            p_started_at=self._started_at,
            p_batch=batch,
        )
        if rows and self._started_at is None:
            self._started_at = rows[0]["started_at"]
        return [_due(row) for row in rows or []]

    def publish(self, due: DueLimit, check: NewCheck) -> str:
        return self._call(
            "risk_monitor_publish",
            p_limit_id=due.limit_id,
            p_rule_version=due.rule_version,
            p_account_version=due.account_version,
            p_previous_number=due.last_check.number if due.last_check else 0,
            p_session=check.session.isoformat(),
            p_method=METHOD_VERSION,
            p_state=check.state,
            p_loss_usd=None if check.loss is None else str(check.loss),
            p_reason=check.reason,
            p_blocked_by=list(check.blocked_by),
            p_change=check.change,
            p_is_notice=check.is_notice,
        )

    def report(self, session: date) -> None:
        self._call("risk_monitor_report", p_session=session.isoformat())

    def _call(self, function: str, **params: Any) -> Any:
        return self._db.rpc(function, params).execute().data


def _due(row: dict[str, Any]) -> DueLimit:
    return DueLimit(
        limit_id=row["limit_id"],
        rule_version=row["rule_version"],
        account_version=row["account_version"],
        shock_pct=Decimal(str(row["shock_pct"])),
        max_loss_usd=Decimal(str(row["max_loss_usd"])),
        holdings=row["holdings"],
        last_check=PreviousCheck.read(row["last_check"]),
        last_known=PreviousCheck.read(row["last_known"]),
        was_over=row["was_over"],
    )
