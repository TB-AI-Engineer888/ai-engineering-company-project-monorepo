#!/usr/bin/env python3
"""Intake, draft, and approve one sample RFP without clicking the UI."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_approval.simulate import simulate


def main() -> None:
    result = simulate()
    print(result["intake_status"])
    print(result["draft_status"])
    print(result["client_name"], result["currency"])
    for department_id, state in result["states"].items():
        print(department_id, state.get("status"), "approved" if state.get("approved") else "open")
    print(result["document"] or "No final document.")


if __name__ == "__main__":
    main()
