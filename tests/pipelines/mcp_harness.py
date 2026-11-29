"""Start the company-tools MCP server for pipeline tests."""

from __future__ import annotations

import os
import socket
import subprocess
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]


class CompanyMcp:
    def __init__(self, database: Path) -> None:
        self.database = database
        self.base = ""
        self.log_path = database.parent / "mcp.log"
        self.proc: subprocess.Popen[str] | None = None

    def __enter__(self) -> "CompanyMcp":
        port = _free_port()
        self.base = f"http://127.0.0.1:{port}"
        env = os.environ.copy()
        env["MCP_PORT"] = str(port)
        env["MCP_BASE_URL"] = self.base
        env["INCIDENTS_DB"] = str(self.database)
        env["MCP_LOG_FILE"] = str(self.log_path)
        env["PYTHONPATH"] = str(ROOT / "mcps" / "src")
        self.proc = subprocess.Popen(
            [str(ROOT / "mcps" / ".venv" / "bin" / "python"), "-m", "company_mcp"],
            cwd=str(ROOT / "mcps"),
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        deadline = time.time() + 30
        last = ""
        while time.time() < deadline:
            if self.proc.poll() is not None:
                output = self.proc.stdout.read() if self.proc.stdout else ""
                raise RuntimeError(f"MCP server exited {self.proc.returncode}: {output}")
            try:
                response = httpx.get(f"{self.base}/.well-known/openid-configuration", timeout=1)
                if response.status_code == 200:
                    return self
                last = f"status {response.status_code}"
            except httpx.HTTPError as exc:
                last = str(exc)
            time.sleep(0.2)
        output = ""
        if self.proc.stdout:
            self.proc.kill()
            output = self.proc.stdout.read()
        raise RuntimeError(f"MCP server did not start ({last}): {output}")

    def token(self, scope: str, sub: str = "eval-user") -> str:
        response = httpx.post(
            f"{self.base}/token",
            data={"grant_type": "client_credentials", "scope": scope, "sub": sub},
            timeout=10,
        )
        response.raise_for_status()
        return str(response.json()["access_token"])

    def log_text(self) -> str:
        if not self.log_path.exists():
            return ""
        return self.log_path.read_text(encoding="utf-8")

    def __exit__(self, *_args) -> None:
        if self.proc is None or self.proc.poll() is not None:
            return
        self.proc.terminate()
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])
