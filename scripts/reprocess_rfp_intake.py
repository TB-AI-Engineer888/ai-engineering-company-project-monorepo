#!/usr/bin/env python3
"""Re-run intake for one ticket. This is not an HTTP service."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "services" / "api"))

from dotenv import load_dotenv

load_dotenv(ROOT / "services" / "api" / ".env")

from data.pipelines.rfp_intake.runner import process_ticket


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/reprocess_rfp_intake.py <ticket_id>")
    process_ticket(sys.argv[1])


if __name__ == "__main__":
    main()
