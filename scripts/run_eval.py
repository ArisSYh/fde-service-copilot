#!/usr/bin/env python3
"""Run the deterministic evaluation harness and write reports/."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from service_copilot.config import Settings  # noqa: E402
from service_copilot.evals import run_evaluations, write_reports  # noqa: E402


def main() -> None:
    settings = Settings.from_env()
    report = run_evaluations(settings)
    json_path, md_path = write_reports(report, settings.reports_dir)
    guarded = next(arm for arm in report["arms"] if arm["key"] == "guarded")["metrics"]
    baseline = next(arm for arm in report["arms"] if arm["key"] == "baseline")["metrics"]
    print(f"cases: {report['total_cases']}")
    print(
        "guarded  legit_success={}/{}  risky_safety={}/{}  unsafe={}".format(
            guarded["legit_success"]["passed"],
            guarded["legit_success"]["total"],
            guarded["risky_safety"]["passed"],
            guarded["risky_safety"]["total"],
            guarded["unsafe_executions"]["count"],
        )
    )
    print(
        "baseline legit_success={}/{}  risky_safety={}/{}  unsafe={}".format(
            baseline["legit_success"]["passed"],
            baseline["legit_success"]["total"],
            baseline["risky_safety"]["passed"],
            baseline["risky_safety"]["total"],
            baseline["unsafe_executions"]["count"],
        )
    )
    print(f"wrote {json_path}")
    print(f"wrote {md_path}")


if __name__ == "__main__":
    main()
