"""The daily limit check with the demo's made-up prices:

    python -m scripts.local_demo.watch --every 60

Needs the environment ``scripts/run_local_demo.py`` gives its API, plus
MINDMARKET_RISK_MONITOR_ENABLED=true. The job itself is the real one.
"""

import sys

from scripts.local_demo import server  # noqa: F401 - made-up prices, no internet

from backend.app.services.risk_monitor_job import main  # isort: skip

if __name__ == "__main__":
    sys.exit(main())
