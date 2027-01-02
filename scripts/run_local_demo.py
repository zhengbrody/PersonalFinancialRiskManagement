"""Run the whole product on this Mac with made-up accounts and prices.

    /opt/anaconda3/bin/python scripts/run_local_demo.py          # build and start
    /opt/anaconda3/bin/python scripts/run_local_demo.py --stop   # stop its database

Needs Docker Desktop, the Supabase CLI and `npm ci` in frontend/. It starts its
own local Supabase project (real sign-in and row security), the real API without
internet access, the real daily check of watched limits (every minute here), and
the real frontend. It never contacts a hosted project.

Useful variables:
    MM_DEMO_WEB_PORT / MM_DEMO_API_PORT   default 3210 / 8210
    MM_DEMO_MOVE="AAA=-0.05"              one more trading day, to try a review
    MM_DEMO_BEHIND="BBB=2"                no close for a ticker's last days
    MM_DEMO_SKIP_BUILD=1                  reuse the last frontend build
"""

from __future__ import annotations

import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from libs.mindmarket_core.score_version import SCORE_VERSION  # noqa: E402
from scripts import run_comparison_supabase_acceptance as local  # noqa: E402
from scripts.local_demo import market  # noqa: E402

PROJECT = "mindmarket-local-demo"
STATE = Path("/tmp") / PROJECT
WEB_PORT = int(os.environ.get("MM_DEMO_WEB_PORT", "3210"))
API_PORT = int(os.environ.get("MM_DEMO_API_PORT", "8210"))
# Away from the CLI defaults, so another local project can keep running.
PORTS = {"54321": "55421", "54322": "55422", "54320": "55420", "54329": "55429"}
PASSWORD = "Local-demo-only-1"  # a local throwaway account, useless anywhere else
ACCOUNTS = {"trader": "trader@mindmarket.test", "new": "new@mindmarket.test"}


def stock(shares: float, cost: float) -> dict:
    return {"shares": shares, "avg_cost": cost, "asset_type": "public_security"}


THREE = {"AAA": stock(100, 82), "BBB": stock(100, 55), "CCC": stock(100, 41)}
# Coins are held under their dollar pair, in fractions; one has no cost on file.
COINS = {
    "BTC-USD": {"shares": 0.12345678, "avg_cost": 52000, "asset_type": "crypto"},
    "ETH-USD": {"shares": 1.5, "asset_type": "crypto"},
    "SOL-USD": {"shares": 20, "avg_cost": 95, "asset_type": "crypto"},
}
PROTECTIVE_PUT = {
    "shares": 1,
    "avg_cost": 3.2,
    "asset_type": "option",
    "option_type": "put",
    "option_side": "long",
    "underlying": "BBB",
    "strike": 55,
    "contract_multiplier": 100,
}


def books() -> list[dict]:
    expiry = market.last_session() + market.pd.Timedelta(days=60)
    put = {**PROTECTIVE_PUT, "expiry": expiry.date().isoformat()}
    key = f"BBB{expiry:%y%m%d}P00055000"
    return [
        {"name": "Everyday account", "holdings": THREE, "cash": 5000, "loan": 0, "in": 20000},
        {"name": "Margin account", "holdings": THREE, "cash": 5000, "loan": 3000, "in": 18000},
        {
            "name": "Account with gaps",
            "holdings": {**THREE, "DDD": stock(50, 20), key: put},
            "cash": 5000,
            "loan": 0,
            "in": 21000,
        },
        {
            "name": "Stocks and coins",
            "holdings": {**THREE, **COINS},
            "cash": 2000,
            "loan": 0,
            "in": 32000,
        },
    ]


def sql(statement: str) -> str:
    done = subprocess.run(
        ["docker", "exec", "-i", f"supabase_db_{PROJECT}", "psql", "-XqAt", "-U", "postgres"]
        + ["-v", "ON_ERROR_STOP=1", "-d", "postgres"],
        input=statement,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode:
        raise RuntimeError(f"Local database: {done.stderr.strip()[:400]}")
    return done.stdout.strip()


def start_database() -> dict:
    local.PROJECT, local.WORKDIR = PROJECT, STATE
    STATE.mkdir(mode=0o700, exist_ok=True)
    if STATE.is_symlink() or (STATE / "supabase/.temp/project-ref").exists():
        raise RuntimeError("Refusing a linked Supabase project")
    config = STATE / "supabase/config.toml"
    if not config.exists():
        local.command(["supabase", "init", "--workdir", str(STATE), "--yes"])
        text = config.read_text()
        for old, new in PORTS.items():
            text = text.replace(f"= {old}", f"= {new}")
        config.write_text(text)
    if f'project_id = "{PROJECT}"' not in config.read_text():
        raise RuntimeError("Local project identity mismatch")
    skip = "studio,storage-api,imgproxy,realtime,edge-runtime,logflare,vector,"
    skip += "postgres-meta,mailpit,supavisor"
    local.command(["supabase", "start", "--workdir", str(STATE), "-x", skip], timeout=900)
    local.bind_loopback()
    for _ in range(60):
        try:
            status = local.command(
                ["supabase", "status", "--workdir", str(STATE), "--output", "json"], timeout=15
            )
            return json.loads(status[status.index("{") :])
        except (RuntimeError, ValueError):
            time.sleep(1)
    raise RuntimeError("The local database did not become ready")


def migrate() -> None:
    sql("create table if not exists public.demo_migrations(name text primary key);")
    done = set(sql("select name from public.demo_migrations;").split())
    for path in sorted((ROOT / "supabase/migrations").glob("0*.sql")):
        if path.name not in done:
            sql(path.read_text())
            sql(f"insert into public.demo_migrations values ('{path.name}');")
    sql("revoke all on public.demo_migrations from anon, authenticated;")
    sql("notify pgrst, 'reload schema';")


def call(url: str, key: str, body: dict) -> dict:
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={
            "apikey": key,
            "Authorization": f"Bearer {key}",
            "Content-Type": "application/json",
        },
    )
    with urllib.request.urlopen(request, timeout=20) as answer:
        return json.load(answer)


def quote(value) -> str:
    return "'" + json.dumps(value).replace("'", "''") + "'::jsonb"


def seed(keys: dict) -> None:
    """Recreate the demo accounts, so every run starts from the same state."""
    users = {}
    for role, email in ACCOUNTS.items():
        sql(f"delete from auth.users where email = '{email}';")
        users[role] = call(
            f"{keys['API_URL']}/auth/v1/admin/users",
            keys["SERVICE_ROLE_KEY"],
            {"email": email, "password": PASSWORD, "email_confirm": True},
        )["id"]
        assert re.fullmatch(r"[0-9a-f-]{36}", users[role])
    owner = users["trader"]
    ids = []
    for index, book in enumerate(books()):
        ids.append(
            sql(
                "insert into public.portfolios(user_id,name,holdings,margin_loan,cash_balance,"
                "contributed_capital,is_default) values "
                f"('{owner}','{book['name']}',{quote(book['holdings'])},{book['loan']},"
                f"{book['cash']},{book['in']},{str(index == 0).lower()}) returning id;"
            )
        )
    paths = {t: market.closes(t) for t in THREE}
    days = paths["AAA"].index[-70:-1]
    rows = []
    for n, day in enumerate(days):
        if 20 <= n < 32:
            continue  # nobody visited for two weeks: the chart must show the gap
        deposited = n >= 45  # a $1,500 deposit
        cash, paid_in = (5000, 20000) if deposited else (3500, 18500)
        value = round(sum(100 * float(paths[t].loc[day]) for t in THREE) + cash, 2)
        # Close to what these holdings score, so the history has no false jump.
        wave = n % 7
        metrics = {
            "overall_score": 748 + 2 * wave,
            "base_overall": 748 + 2 * wave,
            "annual_volatility": 0.106 - 0.0005 * wave,
            "sharpe_ratio": 0.8,
            "max_drawdown": 0.07,
            "risk_preference": 3,
            "dimensions": {
                "risk_match": 7.0 + 0.05 * wave,
                "risk_adjusted_return": 7.2,
                "downside_protection": 9.1,
            },
            "net_equity": value,
        }
        metrics.update(contributed_capital=paid_in, cash_balance=cash, total_value=value)
        rows.append(
            f"('{owner}','{ids[0]}','score','{SCORE_VERSION}',{value},{value},{cash},0,{paid_in},1,"
            f"{quote(metrics)},{quote({'confidence': 'high', 'data_coverage': 1.0})},"
            f"'{day.date()}T21:00:00Z')"
        )
    sql(
        "insert into public.portfolio_snapshots(user_id,portfolio_id,source,score_version,net_equity,total_long,"
        "cash_balance,margin_loan,contributed_capital,leverage,risk_metrics,data_quality,created_at)"
        f" values {','.join(rows)};"
    )


def wait_for(url: str, process: subprocess.Popen, seconds: int) -> None:
    for _ in range(seconds * 2):
        if process.poll() is not None:
            raise RuntimeError(f"{url} stopped early; see the logs in {STATE}")
        try:
            urllib.request.urlopen(url, timeout=2)
            return
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    raise RuntimeError(f"{url} did not start; see the logs in {STATE}")


def api_env(keys: dict) -> dict:
    secret = STATE / "signing-secret"
    if not secret.exists():
        secret.write_text(os.urandom(32).hex())
        secret.chmod(0o600)
    keep = ("PATH", "HOME", "TMPDIR", "LANG", "MM_DEMO_MOVE", "MM_DEMO_BEHIND")
    return {
        **{k: v for k, v in os.environ.items() if k in keep},  # no real keys get through
        "PYTHONPATH": str(ROOT),
        "MM_LOCAL_DEMO": "1",
        "MM_DEMO_STATE": str(STATE),
        "SUPABASE_URL": keys["API_URL"],
        "SUPABASE_ANON_KEY": keys["ANON_KEY"],
        "SUPABASE_SERVICE_KEY": keys["SERVICE_ROLE_KEY"],
        "SUPABASE_JWT_SECRET": keys["JWT_SECRET"],
        "MINDMARKET_ENV": "staging",
        "MINDMARKET_ALLOWED_ORIGINS": f"http://127.0.0.1:{WEB_PORT},http://localhost:{WEB_PORT}",
        "MINDMARKET_ASYNC_ANALYSIS_ENABLED": "true",
        "MINDMARKET_COMPARISON_REPLAY_ENABLED": "true",
        "MINDMARKET_COMPARISON_SAVE_ENABLED": "true",
        "MINDMARKET_COPILOT_RUNS_ENABLED": "true",
        "MINDMARKET_PLAN_HISTORY_ENABLED": "true",
        "MINDMARKET_RISK_MONITOR_ENABLED": "true",
        "MINDMARKET_RISK_RUN_SIGNING_SECRET": secret.read_text(),
    }


def web_env(keys: dict) -> dict:
    return {
        **os.environ,
        "E2E_BUILD": "1",
        "NEXT_TELEMETRY_DISABLED": "1",
        "NEXT_PUBLIC_API_BASE_URL": f"http://127.0.0.1:{API_PORT}",
        "NEXT_PUBLIC_SUPABASE_URL": keys["API_URL"],
        "NEXT_PUBLIC_SUPABASE_ANON_KEY": keys["ANON_KEY"],
        "NEXT_PUBLIC_SITE_URL": f"http://127.0.0.1:{WEB_PORT}",
        "NEXT_PUBLIC_BILLING_ENABLED": "false",
        "NEXT_PUBLIC_BACKGROUND_CHECKS_ENABLED": "true",
        "NEXT_PUBLIC_COPILOT_RUNS_ENABLED": "true",
        "NEXT_PUBLIC_PLAN_HISTORY_ENABLED": "true",
        "NEXT_PUBLIC_RISK_MONITOR_ENABLED": "true",
        "NEXT_PUBLIC_TRANSACTION_HISTORY_ENABLED": "true",
        "NEXT_PUBLIC_DEMO_NOTICE": "Local demo. Companies, prices and headlines are made up.",
        # Nothing the demo does is reported anywhere: both point at a closed local port.
        "NEXT_PUBLIC_POSTHOG_KEY": "local-demo",
        "NEXT_PUBLIC_POSTHOG_HOST": "http://127.0.0.1:9",
        "NEXT_PUBLIC_SENTRY_DSN": "http://local@127.0.0.1:9/1",
        "INTERNAL_API_BASE_URL": f"http://127.0.0.1:{API_PORT}",
    }


def main() -> int:
    if "--stop" in sys.argv:
        local.command(["supabase", "stop", "--workdir", str(STATE)])
        return 0
    print("Starting the local database (the first run downloads images)...", flush=True)
    keys = start_database()
    migrate()
    if "--keep-data" not in sys.argv:
        seed(keys)
    running: list[subprocess.Popen] = []
    frontend = ROOT / "frontend"
    prices = "".join(os.environ.get(k, "") for k in ("MM_DEMO_MOVE", "MM_DEMO_BEHIND")) or "base"
    cache = STATE / f"cache-{prices}".replace("=", "_")
    shutil.rmtree(cache, ignore_errors=True)  # an older run may have cached other figures
    cache.mkdir()
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    try:
        with (STATE / "api.log").open("w") as log:
            running.append(
                subprocess.Popen(
                    [sys.executable, "-m", "uvicorn", "scripts.local_demo.server:app"]
                    + ["--host", "127.0.0.1", "--port", str(API_PORT)],
                    cwd=cache,
                    env=api_env(keys),
                    stdout=log,
                    stderr=log,
                )
            )
        wait_for(f"http://127.0.0.1:{API_PORT}/api/v1/health", running[0], 60)
        with (STATE / "watch.log").open("w") as log:
            running.append(
                subprocess.Popen(
                    [sys.executable, "-m", "scripts.local_demo.watch", "--every", "60"],
                    cwd=cache,
                    env=api_env(keys),
                    stdout=log,
                    stderr=log,
                )
            )
        if os.environ.get("MM_DEMO_SKIP_BUILD") != "1":
            print("Building the frontend (about a minute)...", flush=True)
            subprocess.run(
                ["npm", "run", "build"],
                cwd=frontend,
                env=web_env(keys),
                stdout=subprocess.DEVNULL,
                check=True,
            )
        with (STATE / "web.log").open("w") as log:
            running.append(
                subprocess.Popen(
                    ["npx", "next", "start", "-H", "127.0.0.1", "-p", str(WEB_PORT)],
                    cwd=frontend,
                    env=web_env(keys),
                    stdout=log,
                    stderr=log,
                )
            )
        wait_for(f"http://127.0.0.1:{WEB_PORT}/login", running[-1], 60)
        print(
            f"\nReady: http://127.0.0.1:{WEB_PORT}/login\n"
            f"  Three sample accounts:  {ACCOUNTS['trader']}\n"
            f"  Empty account:          {ACCOUNTS['new']}\n"
            f"  Password for both:      {PASSWORD}\n"
            "Prices and companies are made up. Press Ctrl+C to stop.",
            flush=True,
        )
        while all(process.poll() is None for process in running):
            time.sleep(1)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        for process in running:
            process.terminate()


if __name__ == "__main__":
    sys.exit(main())
