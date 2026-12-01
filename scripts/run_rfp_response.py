#!/usr/bin/env python3
"""Draft proposal sections for one ticket that Part 1 already finished."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "services"))
sys.path.insert(0, str(ROOT / "services" / "api"))

from dotenv import load_dotenv

load_dotenv(ROOT / "services" / "api" / ".env")

from data.pipelines.rfp_response.runner import draft_ticket


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/run_rfp_response.py <ticket_id>")
    draft_ticket(sys.argv[1])


if __name__ == "__main__":
    main()
