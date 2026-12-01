"""Classifier checks for the HealthCore RFP samples."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from data.pipelines.rfp_intake.classifier import classify_markdown

FORMAL = """
REQUEST FOR PROPOSAL (RFP)
On-Site Occupational Health & Corporate Wellness Program
Issuing Organization: Meridian Manufacturing, Inc.
Proposal Due Date: August 23, 2026
Meridian Manufacturing operates an 800-employee manufacturing facility in Austin, Texas.
We are seeking a healthcare partner to provide on-site occupational health services and a corporate wellness program.
Contract term: 12 months, with option to renew
Vendor must be able to execute a Business Associate Agreement (BAA) in compliance with HIPAA.
Proposals due August 23, 2026
Contact
Rebecca Ortiz
VP of Human Resources, Meridian Manufacturing
"""

INFORMAL = """
Thames Valley University — United Kingdom
Subject: Partnership enquiry — student health referral network
I'm writing on behalf of Thames Valley University's student services office.
We're looking to set up a referral partnership so our students (around 3,000 on the main campus) can access specialist care.
Could someone put together a proposal for us?
We'll obviously need this to be fully compliant with UK GDPR.
Best,
Dr. Helen Whitmore
Head of Student Services, Thames Valley University
"""

INVALID = """
Subject: Modernize your EHR with MedFlow
Our unified EHR platform could replace your legacy systems.
HealthCore operates across multiple clinics in the US and UK — that's exactly the kind of multi-region setup MedFlow was built for.
Would you be open to a quick call to discuss?
Chris Lindqvist
Sales, MedFlow Health Systems
"""


def test_formal_rfp_is_accepted() -> None:
    result = classify_markdown(FORMAL)
    assert result["is_rfp"] is True
    assert result["formal"] is True


def test_informal_rfp_is_accepted() -> None:
    result = classify_markdown(INFORMAL)
    assert result["is_rfp"] is True
    assert result["formal"] is False


def test_vendor_pitch_is_rejected() -> None:
    result = classify_markdown(INVALID)
    assert result["is_rfp"] is False
    assert "not a client request" in str(result["reason"])
