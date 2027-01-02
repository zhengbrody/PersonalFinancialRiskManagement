"""Watched limits end to end on this Mac, in a throwaway local Supabase project.

    /opt/anaconda3/bin/python scripts/run_risk_limits_acceptance.py

Needs Docker Desktop, the Supabase CLI and the backend's test dependencies.
Real sign-in, gateway, row security and role switch; the API and the job run as
separate processes without internet access and with made-up prices. The project
has its own name, ports and directory and is removed afterwards with its data.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from scripts import run_local_demo as demo  # noqa: E402

PROJECT = "mindmarket-risk-limits"
API_PORT = 8345


def use_own_project() -> None:
    """Point the demo's helpers away from the demo's own database."""
    demo.PROJECT, demo.STATE = PROJECT, Path("/tmp") / PROJECT
    demo.PORTS = {"54321": "8341", "54322": "8342", "54320": "8343", "54329": "8344"}


def main() -> int:
    use_own_project()
    try:
        demo.start_database()
        demo.migrate()
        return subprocess.run(
            [sys.executable, "-m", "pytest", "backend/tests/test_risk_limits_supabase.py"]
            + ["-q", "--no-cov", "--tb=short", "-p", "no:cacheprovider", *sys.argv[1:]],
            cwd=ROOT,
            env={**os.environ, "MINDMARKET_TEST_RISK_LIMITS_STACK": "1"},
        ).returncode
    finally:
        demo.local.command(["supabase", "stop", "--no-backup", "--workdir", str(demo.STATE)])


if __name__ == "__main__":
    sys.exit(main())
