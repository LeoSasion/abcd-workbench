"""Run the multi-day operating flow in a blank sibling fixture, never on a configured server."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    if (os.environ.get("ABCD_ISOLATED_REGRESSION_ROOT") != str(ROOT)
            or ROOT.parent.name != "tmp" or not re.fullmatch(r"reg-[a-z0-9_]{8}", ROOT.name)):
        raise SystemExit("Use the disposable isolated regression copy")
    from benchmark_large_data import temporary_benchmark_project, temporary_dashboard_server
    import dashboard_server

    dist = ROOT / "frontend/dist"
    if not (dist / "index.html").is_file() or dist.resolve() != dist:
        raise SystemExit("Build the isolated frontend first")
    env = os.environ.copy()
    bundled = Path(sys.executable).parents[1] / "node/node_modules/playwright"
    if bundled.is_dir():
        env.setdefault("PLAYWRIGHT_PACKAGE", str(bundled))
    today = datetime.now(timezone(timedelta(hours=8))).date()
    # Only the review's business calendar moves. Token expiry, request keys and
    # audit times use the unmodified clock, including across process restarts.
    cases = [[(i, 7-i, "") for i in (0,1,3,7)]]
    cases.extend([(i, 2, "transfer"), (i, 0, "return")] for i in (0,7))
    cases.extend([(i, 0, scenario)] for scenario in
                 ("first", "partial", "shops", "complete", "closed", "trade", "identity", "finance") for i in (0,7))
    for steps in cases:
        with (temporary_benchmark_project("daily-browser-") as project,
              patch.object(dashboard_server, "DASHBOARD_DIR", dist),
              temporary_dashboard_server(project, project / "financial_reports.sqlite") as url):
            for index, lag, scenario in steps:
                day = today - timedelta(days=lag)
                with (patch("apparel_metrics._shanghai_today", return_value=day),
                      patch("apparel_followup._shanghai_today", return_value=day)):
                    step = subprocess.run(
                        ["node", "scripts/lib/daily_workflow_checks.mjs", str(index), str(day), scenario],
                        env={**env, "UI_AUDIT_URL": url}, cwd=ROOT, timeout=160,
                        stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    )
                    print(step.stdout.decode("utf-8", "replace"), flush=True)
                    step.check_returncode()


if __name__ == "__main__":
    main()
