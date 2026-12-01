#!/usr/bin/env python3
"""Open approval, or resume one department, for a ticket Part 2 already drafted."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "services" / "api"))

from dotenv import load_dotenv

load_dotenv(ROOT / "services" / "api" / ".env")

from data.pipelines.rfp_approval.runner import start_approval, submit_decision


def main() -> None:
    if len(sys.argv) == 2:
        start_approval(sys.argv[1])
        return
    if len(sys.argv) >= 4:
        note = sys.argv[4] if len(sys.argv) > 4 else ""
        submit_decision(sys.argv[1], sys.argv[2], sys.argv[3], note)
        return
    raise SystemExit(
        "Usage: python scripts/run_rfp_approval.py <ticket_id> "
        "[department_id approve|reject|request_changes [note]]"
    )


if __name__ == "__main__":
    main()
