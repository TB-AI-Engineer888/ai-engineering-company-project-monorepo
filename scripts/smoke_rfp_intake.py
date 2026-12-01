#!/usr/bin/env python3
"""Run the intake graph on one PDF and print the handoff. No HTTP server."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_intake.convert import pdf_to_markdown
from data.pipelines.rfp_intake.graph import run_intake
from data.pipelines.rfp_intake.phi import redact_phi
from data.pipelines.rfp_intake.readability_metrics import readability_metrics


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/smoke_rfp_intake.py <file.pdf>")
    markdown = pdf_to_markdown(Path(sys.argv[1]))
    redacted, contains_phi = redact_phi(markdown)
    state = run_intake(redacted, contains_phi)
    payload = {
        "status": state["status"],
        "classification": state["classification"],
        "metadata": state["metadata"],
        "metrics": readability_metrics(redacted),
        "contains_phi": contains_phi,
        "summary": state["summary"],
        "handoff": state["handoff"],
    }
    print(json.dumps(payload, indent=2, ensure_ascii=True))


if __name__ == "__main__":
    main()
