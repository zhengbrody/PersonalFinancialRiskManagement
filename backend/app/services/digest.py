"""Weekly risk digest — the retention loop's engine.

Every number in the email is a stored deterministic figure (the user's own
portfolio_snapshots rows) plus the cached market-regime one-liner. NO price
refetch, NO recompute, NO LLM — a user's digest costs one DB read and one
Resend call. Everything fail-softs: missing API key → run reports "skipped";
missing 0007 tables → "not_ready"; a single bad user never sinks the batch.

Recipient rule (anti-spam by construction): only users with ≥1 snapshot —
i.e. people who actually scored a portfolio — and without an opt-out row,
and not already sent within the dedupe window.
"""

from __future__ import annotations

import hashlib
import hmac
import html as _html
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import requests

from libs.mindmarket_core.score_version import LEGACY_SCORE_VERSION, is_comparable

from ..core.config import get_settings
from . import metrics as _metrics

_log = logging.getLogger(__name__)

_RESEND_URL = "https://api.resend.com/emails"
_HTTP_TIMEOUT = 15.0
_SEND_GAP_SECONDS = 0.6  # Resend free tier ≈ 2 req/s — stay well under
_DEDUPE_DAYS = 6  # one digest per user per week, cron drift tolerant
_MAX_PER_RUN = 200  # beta-scale cap; log if hit
_STALE_DAYS = 8  # snapshot older than this → "come back" variant

# ── data access (service role — the cron has no user JWT) ────────────


def _admin():
    from libs.auth.admin_client import get_supabase_admin

    return get_supabase_admin()


def _table_missing(exc: Exception) -> bool:
    msg = str(exc).lower()
    return "does not exist" in msg or "42p01" in msg or "pgrst205" in msg


def list_recipients() -> list[dict[str, Any]]:
    """EXPLICIT OPT-INS only: users with a digest_prefs row where
    enabled=true, joined to their profile email. Consent semantics (Privacy
    Policy): no row = NOT subscribed — new users never receive the digest
    unless they turn it on in Settings. Raises only when the 0007 tables are
    absent (caller reports not_ready)."""
    admin = _admin()
    optin: set[str] = set()
    rows = admin.table("digest_prefs").select("user_id,enabled").execute().data or []
    for r in rows:
        if r.get("enabled") is True:
            optin.add(str(r.get("user_id")))
    if not optin:
        return []
    profiles = admin.table("profiles").select("user_id,email").order("user_id").execute().data or []
    out = []
    for p in profiles:
        uid, email = str(p.get("user_id") or ""), str(p.get("email") or "")
        if uid and "@" in email and uid in optin:
            out.append({"user_id": uid, "email": email})
    return out


def recently_sent(user_id: str) -> bool:
    since = (datetime.now(timezone.utc) - timedelta(days=_DEDUPE_DAYS)).isoformat()
    rows = (
        _admin()
        .table("digest_sends")
        .select("id")
        .eq("user_id", user_id)
        .gte("sent_at", since)
        .limit(1)
        .execute()
        .data
        or []
    )
    return bool(rows)


def mark_sent(user_id: str) -> None:
    try:
        _admin().table("digest_sends").insert({"user_id": user_id}).execute()
    except Exception:  # noqa: BLE001 - a failed audit row must not resend-loop the batch
        _log.warning("digest.mark_sent_failed", exc_info=True)


def active_portfolio_id(user_id: str) -> Optional[str]:
    """Resolve the recipient's active portfolio in one service-role read.

    The digest cron has no user JWT, so it cannot reuse the RLS-scoped web
    resolver.  Fetching the recipient's rows in one statement and applying the
    product's default-first / newest-fallback rule locally gives the batch a
    stable portfolio id without ever considering another user's row.  Missing
    portfolios and repository failures both fail soft to ``None``.
    """
    try:
        rows = (
            _admin()
            .table("portfolios")
            .select("id,is_default,created_at")
            .eq("user_id", user_id)
            .execute()
            .data
            or []
        )
    except Exception as exc:  # noqa: BLE001 - one recipient must not sink the batch
        _log.warning("digest.active_portfolio_failed reason=%s", type(exc).__name__)
        return None
    candidates = [row for row in rows if row.get("id")]
    if not candidates:
        return None
    candidates.sort(
        key=lambda row: (bool(row.get("is_default")), str(row.get("created_at") or "")),
        reverse=True,
    )
    return str(candidates[0]["id"])


def latest_snapshots(
    user_id: str, portfolio_id: Optional[str], limit: int = 2
) -> list[dict[str, Any]]:
    """Latest snapshots for exactly one resolved portfolio.

    The admin client bypasses RLS, therefore both predicates are mandatory.
    A missing active id must never fall back to user-wide history: that could
    compare two different books and manufacture a weekly score delta.
    """
    if not portfolio_id:
        return []
    rows = (
        _admin()
        .table("portfolio_snapshots")
        .select("portfolio_id,created_at,net_equity,risk_metrics,data_quality,score_version")
        .eq("user_id", user_id)
        .eq("portfolio_id", portfolio_id)
        .order("created_at", desc=True)
        .limit(limit)
        .execute()
        .data
        or []
    )
    return rows


# ── unsubscribe token (works without login, from the email link) ─────


def _unsub_secret() -> Optional[bytes]:
    # Reuse the server-only JWT secret — already required in prod, never
    # shipped to a client. Scoped by a static prefix so a digest token can
    # never be confused with anything else. FAIL CLOSED on a blank secret:
    # signing with a public constant would make tokens forgeable.
    secret = get_settings().supabase_jwt_secret
    if not secret:
        return None
    return f"digest-unsub:{secret}".encode()


def unsubscribe_token(user_id: str) -> str:
    key = _unsub_secret()
    if key is None:
        raise RuntimeError("SUPABASE_JWT_SECRET is required to sign digest links")
    sig = hmac.new(key, user_id.encode(), hashlib.sha256).hexdigest()[:32]
    return f"{user_id}.{sig}"


def verify_unsubscribe_token(token: str) -> Optional[str]:
    """Returns the user_id when the signature checks out, else None. Never
    raises — malformed/non-ASCII input from the public endpoint is a normal
    condition, not a 500."""
    key = _unsub_secret()
    if key is None:
        return None
    try:
        user_id, sig = token.rsplit(".", 1)
        expect = hmac.new(key, user_id.encode(), hashlib.sha256).hexdigest()[:32]
        ok_sig = hmac.compare_digest(sig.encode("utf-8", "surrogatepass"), expect.encode())
    except Exception:  # noqa: BLE001 - fail closed, quietly
        return None
    return user_id if ok_sig else None


def set_optout(user_id: str, *, enabled: bool) -> None:
    _admin().table("digest_prefs").upsert(
        {
            "user_id": user_id,
            "enabled": enabled,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
    ).execute()


# ── rendering (inline-styled HTML — email clients ignore <style>) ─────

_INK = "#0B0E11"
_TEAL = "#39A3B5"
_SLATE = "#5C6B7A"
_PAPER = "#F8FAFC"


def _fmt_pct(v: Any, digits: int = 1) -> str:
    try:
        return f"{float(v) * 100:.{digits}f}%"
    except (TypeError, ValueError):
        return "—"


def _fmt_usd(v: Any) -> str:
    try:
        return f"${float(v):,.0f}"
    except (TypeError, ValueError):
        return "—"


def _delta_chip(delta: Optional[float], *, suffix: str = "") -> str:
    if delta is None:
        return ""
    color = "#1B9E77" if delta >= 0 else "#C0392B"
    sign = "+" if delta >= 0 else ""
    return (
        f'<span style="color:{color};font-size:13px;font-weight:600;">'
        f"{sign}{delta:.0f}{suffix}</span>"
    )


def _stat_cell(label: str, value: str, extra: str = "") -> str:
    return (
        '<td style="padding:10px 14px;border:1px solid #E3E8EE;border-radius:8px;">'
        f'<div style="font-size:11px;letter-spacing:.08em;text-transform:uppercase;color:{_SLATE};">'
        f"{_html.escape(label)}</div>"
        f'<div style="font-family:ui-monospace,Menlo,monospace;font-size:20px;font-weight:600;color:{_INK};">'
        f"{value} {extra}</div></td>"
    )


def build_digest(
    email: str,
    user_id: str,
    snaps: list[dict[str, Any]],
    regime_line: str,
) -> Optional[dict[str, str]]:
    """→ {subject, html} or None to skip (never scored). Deterministic only."""
    if not snaps:
        return None
    latest = snaps[0]
    prev = snaps[1] if len(snaps) > 1 else None
    rm = latest.get("risk_metrics") or {}
    prev_rm = (prev or {}).get("risk_metrics") or {}

    score = rm.get("overall_score")
    prev_score = prev_rm.get("overall_score")
    # Only express a delta when BOTH score methodology and risk-profile target
    # are comparable. Risk Match is preference-relative, so equal score versions
    # alone are insufficient: a changed/missing preference starts a new baseline.
    latest_version = latest.get("score_version")
    prev_version = (prev or {}).get("score_version")
    methodology_changed = prev is not None and not is_comparable(
        prev_version, latest_version, earlier_quality=prev.get("data_quality")
    )

    def _risk_preference(metrics: dict[str, Any]) -> Optional[int]:
        try:
            value = int(metrics.get("risk_preference"))
        except (TypeError, ValueError):
            return None
        return value if 1 <= value <= 5 else None

    latest_preference = _risk_preference(rm)
    previous_preference = _risk_preference(prev_rm)
    preference_changed = prev is not None and (
        latest_preference is None
        or previous_preference is None
        or latest_preference != previous_preference
    )
    comparison_blocked = methodology_changed or preference_changed
    score_delta = (
        float(score) - float(prev_score)
        if score is not None and prev_score is not None and not comparison_blocked
        else None
    )
    vol = rm.get("annual_volatility")
    net = latest.get("net_equity") if latest.get("net_equity") is not None else rm.get("net_equity")
    conc = rm.get("concentration") or {}
    top_tk = conc.get("top_holding_ticker")
    top_w = conc.get("top_holding_weight")

    as_of = str(latest.get("created_at") or "")[:10]
    stale = False
    try:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(
            str(latest.get("created_at")).replace("Z", "+00:00")
        )
        stale = age > timedelta(days=_STALE_DAYS)
    except (TypeError, ValueError):
        pass

    s = get_settings()
    site = s.digest_site_url.rstrip("/")
    unsub = f"{site}/api/v1/digest/unsubscribe?token={unsubscribe_token(user_id)}"

    score_txt = f"{float(score):.0f}" if score is not None else "—"
    subject = (
        f"Your portfolio this week: Health Score {score_txt}"
        + (
            f"({'+' if score_delta >= 0 else ''}{score_delta:.0f})"
            if score_delta is not None
            else ""
        )
        if not stale
        else "Your risk snapshot is out of date — refresh your score in a minute"
    )

    stale_note = (
        f'<p style="margin:14px 0;padding:10px 14px;background:#FFF6E5;border:1px solid #F0D9A8;'
        f'border-radius:8px;color:#7A5B12;font-size:14px;">Your last score was on {_html.escape(as_of)}'
        " — these numbers may be out of date. Refresh your Health Score once and next week's digest"
        " will track your latest holdings.</p>"
        if stale
        else ""
    )

    conc_line = (
        f'<p style="margin:6px 0;color:{_SLATE};font-size:14px;">Largest single holding '
        f"<strong>{_html.escape(str(top_tk))}</strong> accounts for {_fmt_pct(top_w)}.</p>"
        if top_tk and top_w is not None
        else ""
    )

    # A pre-versioning ("legacy") prior snapshot has UNKNOWN provenance — don't
    # claim the calculation changed (it may not have). Only a genuine
    # version-to-version change says "we updated how it's calculated".
    if methodology_changed:
        prev_is_unknown = not prev_version or prev_version == LEGACY_SCORE_VERSION
        note_text = (
            "Your earlier score predates our methodology versioning, so this week&#39;s score "
            "can&#39;t be directly compared to it yet."
            if prev_is_unknown
            else "We updated how the Health Score is calculated, so this week&#39;s score "
            "isn&#39;t directly comparable to your last one."
        )
        comparison_note = (
            '<p style="margin:14px 0;padding:10px 14px;background:#FFF6E5;border:1px solid #F0D9A8;'
            f'border-radius:8px;color:#7A5B12;font-size:14px;">{note_text} '
            "This score starts a new comparison baseline.</p>"
        )
    elif preference_changed:
        if latest_preference is not None and previous_preference is not None:
            note_text = (
                "Your risk profile changed since the earlier score, so the two scores "
                "aren&#39;t directly comparable."
            )
        else:
            note_text = (
                "One of these saved scores doesn&#39;t record the risk profile used for its "
                "target, so the two scores aren&#39;t directly comparable."
            )
        comparison_note = (
            '<p style="margin:14px 0;padding:10px 14px;background:#FFF6E5;border:1px solid #F0D9A8;'
            f'border-radius:8px;color:#7A5B12;font-size:14px;">{note_text} '
            "This score starts a new comparison baseline.</p>"
        )
    else:
        comparison_note = ""

    html_body = f"""
<div style="max-width:560px;margin:0 auto;padding:28px 20px;background:{_PAPER};
     font-family:-apple-system,'Helvetica Neue',Arial,sans-serif;color:{_INK};">
  <div style="font-size:13px;font-weight:700;letter-spacing:.12em;text-transform:uppercase;color:{_TEAL};">
    MindMarket · Weekly risk digest</div>
  <h1 style="margin:10px 0 2px;font-size:22px;">Your portfolio, this week at a glance</h1>
  <p style="margin:0 0 16px;color:{_SLATE};font-size:13px;">As of your latest score on {_html.escape(as_of)} · every figure is deterministically computed, no AI-generated numbers</p>
  {stale_note}
  {comparison_note}
  <table role="presentation" cellspacing="6" cellpadding="0" style="border-collapse:separate;width:100%;">
    <tr>
      {_stat_cell("Health Score", score_txt, _delta_chip(score_delta))}
      {_stat_cell("Annualized vol", _fmt_pct(vol))}
      {_stat_cell("Net equity", _fmt_usd(net))}
    </tr>
  </table>
  {conc_line}
  <p style="margin:14px 0;padding:10px 14px;background:#EDF5F7;border:1px solid #CBE3E9;border-radius:8px;
     color:{_INK};font-size:14px;">{_html.escape(regime_line)}</p>
  <table role="presentation" cellspacing="0" cellpadding="0" style="margin:18px 0;">
    <tr>
      <td style="border-radius:8px;background:{_INK};">
        <a href="{site}/analyze?view=drivers" style="display:inline-block;padding:11px 18px;color:#fff;
           text-decoration:none;font-size:14px;font-weight:600;">Open Risk Desk →</a></td>
      <td style="width:10px;"></td>
      <td style="border-radius:8px;border:1px solid #C9D2DB;">
        <a href="{site}/analyze?view=overview" style="display:inline-block;padding:11px 18px;color:{_INK};
           text-decoration:none;font-size:14px;">Update score</a></td>
    </tr>
  </table>
  <p style="margin:22px 0 0;border-top:1px solid #E3E8EE;padding-top:12px;color:{_SLATE};font-size:11px;">
    Educational analysis, not investment advice. The numbers come from your own most recent saved score snapshot.<br>
    Methodology {_html.escape(str(latest_version or "—"))} · <a href="{site}/methodology/health-score" style="color:{_SLATE};">how the score is calculated</a><br>
    Don't want these? <a href="{unsub}" style="color:{_SLATE};">Unsubscribe in one click</a>
  </p>
</div>"""
    return {"subject": subject, "html": html_body, "email": email, "unsub_url": unsub}


# ── delivery ──────────────────────────────────────────────────────────


def send_email(to: str, subject: str, html_body: str, *, unsub_url: str = "") -> bool:
    s = get_settings()
    payload: dict[str, Any] = {
        "from": s.digest_from,
        "to": [to],
        "subject": subject,
        "html": html_body,
    }
    if unsub_url:
        # RFC 8058 one-click: providers POST to this URL; Gmail/Yahoo bulk
        # rules expect the pair. Our POST /digest/unsubscribe handles it.
        payload["headers"] = {
            "List-Unsubscribe": f"<{unsub_url}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        }
    try:
        resp = requests.post(
            _RESEND_URL,
            headers={"Authorization": f"Bearer {s.resend_api_key}"},
            json=payload,
            timeout=_HTTP_TIMEOUT,
        )
        ok = resp.status_code in (200, 201)
        _metrics.record_provider("resend", "ok" if ok else "error")
        if not ok:
            _log.warning("digest.send_failed status=%s", resp.status_code)
        return ok
    except Exception:  # noqa: BLE001 - one bad send must not sink the batch
        _metrics.record_provider("resend", "error")
        _log.warning("digest.send_exception", exc_info=True)
        return False


_run_lock = threading.Lock()


def preflight() -> Optional[dict[str, Any]]:
    """Cheap synchronous checks the /run endpoint reports BEFORE spawning the
    batch thread. Returns a terminal summary, or None when a run may start."""
    s = get_settings()
    if not s.resend_api_key:
        return {"status": "skipped", "reason": "no_api_key"}
    if not s.supabase_jwt_secret:
        return {"status": "skipped", "reason": "no_jwt_secret"}
    try:
        _admin().table("digest_prefs").select("user_id").limit(1).execute()
    except Exception as exc:  # noqa: BLE001
        if _table_missing(exc):
            return {"status": "not_ready", "reason": "apply migration 0007_weekly_digest.sql"}
        return {"status": "error", "reason": "prefs_probe_failed"}
    if _run_lock.locked():
        return {"status": "busy", "reason": "a digest run is already in progress"}
    return None


def run_and_log(**kwargs) -> None:
    """Thread target for the /run endpoint: the batch outlives the HTTP
    request (Cloudflare proxies time out ~100s; a full batch can be longer)."""
    summary = run_weekly(**kwargs)
    _log.info("digest.run %s", summary)


def run_weekly(*, force: bool = False, limit: int = _MAX_PER_RUN) -> dict[str, Any]:
    """One batch run. Returns counts only — never emails/PII in the summary."""
    pre = preflight()
    if pre is not None and pre.get("status") != "busy":
        return pre
    if not _run_lock.acquire(blocking=False):
        return {"status": "busy", "reason": "a digest run is already in progress"}
    try:
        return _run_weekly_locked(force=force, limit=limit)
    finally:
        _run_lock.release()


def _run_weekly_locked(*, force: bool, limit: int) -> dict[str, Any]:
    try:
        recipients = list_recipients()
    except Exception as exc:  # noqa: BLE001
        if _table_missing(exc):
            return {"status": "not_ready", "reason": "apply migration 0007_weekly_digest.sql"}
        _log.warning("digest.recipients_failed", exc_info=True)
        return {"status": "error", "reason": "recipients_query_failed"}

    regime_line = _regime_line()
    sent = skipped_no_snapshot = skipped_recent = failed = 0
    for r in recipients[:limit]:
        uid = r["user_id"]
        try:
            if not force and recently_sent(uid):
                skipped_recent += 1
                continue
            portfolio_id = active_portfolio_id(uid)
            snaps = latest_snapshots(uid, portfolio_id)
            digest = build_digest(r["email"], uid, snaps, regime_line)
            if digest is None:
                skipped_no_snapshot += 1
                continue
            if send_email(
                digest["email"],
                digest["subject"],
                digest["html"],
                unsub_url=digest.get("unsub_url", ""),
            ):
                mark_sent(uid)
                sent += 1
            else:
                failed += 1
            time.sleep(_SEND_GAP_SECONDS)
        except Exception:  # noqa: BLE001 - continue the batch
            failed += 1
            _log.warning("digest.user_failed", exc_info=True)

    if len(recipients) > limit:
        _log.warning("digest.capped run_limit=%s recipients=%s", limit, len(recipients))
    return {
        "status": "ok",
        "recipients": len(recipients),
        "sent": sent,
        "skipped_no_snapshot": skipped_no_snapshot,
        "skipped_recent": skipped_recent,
        "failed": failed,
    }


def _regime_line() -> str:
    try:
        from .regime_summary import get_regime_summary

        s = get_regime_summary() or {}
        headline = str(s.get("headline") or "")
        if not headline:
            return "Market-conditions data is temporarily unavailable."
        # The headline now leads with a bare figure (e.g. "Elevated-risk
        # probability: 34%"); make the email line self-contained.
        band = s.get("probability_band")
        line = f"Market read — {headline}"
        if band and not s.get("degraded"):
            line += f" ({band})"
        return line + "."
    except Exception:  # noqa: BLE001 - context only
        return "Market-conditions data is temporarily unavailable."
