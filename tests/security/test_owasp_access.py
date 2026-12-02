"""Before/after proof for the OWASP critical fixes.

From services/api:

    uv run pytest ../../tests/security/test_owasp_access.py
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "services" / "api"
for _path in (str(ROOT), str(ROOT / "services"), str(API), str(ROOT / "shared")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

os.environ.setdefault("SECRET_KEY", "owasp-access-test")
os.environ.setdefault("ACCESS_TOKEN_EXPIRE_MINUTES", "30")
os.environ["TINYDB_PATH"] = str(Path(tempfile.gettempdir()) / "healthcore-owasp-access.json")

import database
from fastapi.testclient import TestClient

database._tinydb = None
Path(os.environ["TINYDB_PATH"]).unlink(missing_ok=True)

from main import app  # noqa: E402
from security import create_access_token  # noqa: E402
from users import create_user  # noqa: E402

client = TestClient(app)
_STAFF = create_user("owasp.staff@healthcore.test", "correct-horse")
_AUTH = {"Authorization": f"Bearer {create_access_token(_STAFF['id'])}"}


def test_agent_query_rejects_a_missing_token_and_accepts_staff() -> None:
    missing = client.post("/agent/query", json={"question": ""})
    assert missing.status_code == 401
    accepted = client.post("/agent/query", json={"question": ""}, headers=_AUTH)
    assert accepted.status_code == 400
    body = accepted.json()
    assert body.get("detail") or body.get("error")


def test_agent_trace_and_summary_require_staff() -> None:
    assert client.get("/agent/traces/missing").status_code == 401
    assert client.get("/agent/guardrails/summary").status_code == 401
    summary = client.get("/agent/guardrails/summary", headers=_AUTH)
    assert summary.status_code == 200


def test_knowledge_and_telemetry_report_require_staff() -> None:
    assert client.post("/knowledge/query", json={"question": "Which regime applies?"}).status_code == 401
    assert client.get("/telemetry/report").status_code == 401


def test_qdrant_is_bound_to_loopback() -> None:
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert "127.0.0.1:6333:6333" in text


def test_hardening_blocks_root_login_and_limits_ports() -> None:
    sshd = (ROOT / "infra" / "security" / "sshd-healthcore.conf").read_text(encoding="utf-8")
    assert "PermitRootLogin no" in sshd
    assert "healthcore-ops" in sshd
    firewall = (ROOT / "infra" / "security" / "firewall.rules").read_text(encoding="utf-8")
    assert "default deny incoming" in firewall
    assert "22/tcp" in firewall
    assert "43123/tcp" in firewall
    assert "43180/tcp" in firewall
    assert "6333" not in firewall
    permissions = (ROOT / "infra" / "security" / "permissions.sh").read_text(encoding="utf-8")
    assert "healthcore-ops" in permissions
    assert "$ROOT/code" in permissions
    assert "$ROOT/logs" in permissions
    assert "$ROOT/secrets" in permissions
    assert "700" in permissions
