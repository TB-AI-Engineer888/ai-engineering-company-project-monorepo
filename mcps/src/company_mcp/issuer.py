"""Local OIDC issuer for the company-tools MCP server.

MCP Auth checks this metadata for the authorization-code grant and S256 PKCE.
Playground signs in through /authorize. Tests mint a token through the
client-credentials grant. Tokens are RS256 JWTs whose key is published at /jwks.
"""

from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
import time
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse, Response

SCOPES = ("incidents:read", "incidents:write", "inventory:read")
_CODE_TTL_SECONDS = 300
_TOKEN_TTL_SECONDS = 3600


def _s256(verifier: str) -> str:
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


class Issuer:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")
        self.resource = f"{self.base_url}/mcp"
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.kid = "company-tools"
        jwk = json.loads(RSAAlgorithm.to_jwk(self.private_key.public_key()))
        jwk.update({"kid": self.kid, "use": "sig", "alg": "RS256"})
        self.jwks_document = {"keys": [jwk]}
        self.clients: dict[str, dict] = {}
        self.codes: dict[str, dict] = {}

    def metadata(self) -> dict:
        return {
            "issuer": self.base_url,
            "authorization_endpoint": f"{self.base_url}/authorize",
            "token_endpoint": f"{self.base_url}/token",
            "jwks_uri": f"{self.base_url}/jwks",
            "registration_endpoint": f"{self.base_url}/register",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "client_credentials"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none"],
            "scopes_supported": list(SCOPES),
            "scope_supported": list(SCOPES),
            "subject_types_supported": ["public"],
            "id_token_signing_alg_values_supported": ["RS256"],
        }

    def protected_resource(self) -> dict:
        return {
            "resource": self.resource,
            "authorization_servers": [self.base_url],
            "scopes_supported": list(SCOPES),
            "bearer_methods_supported": ["header"],
            "resource_name": "HealthCore company tools",
        }

    def _token(self, subject: str, scopes: list[str]) -> str:
        now = int(time.time())
        payload = {
            "iss": self.base_url,
            "aud": self.resource,
            "sub": subject,
            "scope": " ".join(scopes),
            "iat": now,
            "exp": now + _TOKEN_TTL_SECONDS,
        }
        encoded = jwt.encode(payload, self.private_key, algorithm="RS256", headers={"kid": self.kid})
        if isinstance(encoded, bytes):
            return encoded.decode("ascii")
        return encoded

    async def openid_configuration(self, _request: Request) -> JSONResponse:
        return JSONResponse(self.metadata())

    async def jwks(self, _request: Request) -> JSONResponse:
        return JSONResponse(self.jwks_document)

    async def protected_resource_metadata(self, _request: Request) -> JSONResponse:
        return JSONResponse(self.protected_resource())

    async def register(self, request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}
        client_id = str(body.get("client_id") or secrets.token_urlsafe(12))
        redirect_uris = body.get("redirect_uris") if isinstance(body.get("redirect_uris"), list) else []
        redirect_uris = [str(item) for item in redirect_uris]
        self.clients[client_id] = {"redirect_uris": redirect_uris}
        return JSONResponse(
            {
                "client_id": client_id,
                "client_id_issued_at": int(time.time()),
                "client_secret_expires_at": 0,
                "redirect_uris": redirect_uris,
                "grant_types": ["authorization_code"],
                "response_types": ["code"],
                "token_endpoint_auth_method": "none",
            }
        )

    def _requested_scopes(self, raw: str) -> list[str]:
        requested = [item for item in raw.split() if item]
        if not requested:
            return list(SCOPES)
        allowed = [item for item in requested if item in SCOPES]
        return allowed or list(SCOPES)

    async def authorize(self, request: Request) -> Response:
        if request.method == "GET":
            params = request.query_params
            return HTMLResponse(_authorize_page(params))
        form = await request.form()
        redirect_uri = str(form.get("redirect_uri") or "")
        parsed = urlparse(redirect_uri)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "redirect_uri must be an absolute http(s) URL."},
                status_code=400,
            )
        client_id = str(form.get("client_id") or "")
        registered = self.clients.get(client_id)
        if registered and registered["redirect_uris"] and redirect_uri not in registered["redirect_uris"]:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "redirect_uri is not registered for this client."},
                status_code=400,
            )
        challenge = str(form.get("code_challenge") or "")
        method = str(form.get("code_challenge_method") or "")
        if method != "S256" or not challenge:
            return JSONResponse(
                {"error": "invalid_request", "error_description": "PKCE S256 code_challenge is required."},
                status_code=400,
            )
        subject = str(form.get("sub") or "").strip() or "playground-user"
        selected = [str(item) for item in form.getlist("scope")]
        scopes = [item for item in selected if item in SCOPES]
        code = secrets.token_urlsafe(24)
        self.codes[code] = {
            "challenge": challenge,
            "redirect_uri": redirect_uri,
            "client_id": client_id,
            "subject": subject,
            "scopes": scopes,
            "expires": time.time() + _CODE_TTL_SECONDS,
        }
        parts = list(urlparse(redirect_uri))
        query = dict(parse_qsl(parts[4], keep_blank_values=True))
        query["code"] = code
        state = str(form.get("state") or "")
        if state:
            query["state"] = state
        parts[4] = urlencode(query)
        return RedirectResponse(urlunparse(parts), status_code=302)

    async def token(self, request: Request) -> JSONResponse:
        form = await request.form()
        grant = str(form.get("grant_type") or "")
        if grant == "authorization_code":
            return self._authorization_code(form)
        if grant == "client_credentials":
            return self._client_credentials(form)
        return JSONResponse(
            {"error": "unsupported_grant_type", "error_description": "Use authorization_code or client_credentials."},
            status_code=400,
        )

    def _authorization_code(self, form) -> JSONResponse:
        code = str(form.get("code") or "")
        record = self.codes.pop(code, None)
        if record is None or record["expires"] < time.time():
            return JSONResponse(
                {"error": "invalid_grant", "error_description": "The authorization code is invalid or expired."},
                status_code=400,
            )
        verifier = str(form.get("code_verifier") or "")
        if not verifier or _s256(verifier) != record["challenge"]:
            return JSONResponse(
                {"error": "invalid_grant", "error_description": "PKCE verification failed."},
                status_code=400,
            )
        if str(form.get("redirect_uri") or "") != record["redirect_uri"]:
            return JSONResponse(
                {"error": "invalid_grant", "error_description": "redirect_uri does not match the authorization request."},
                status_code=400,
            )
        return self._issued(record["subject"], record["scopes"])

    def _client_credentials(self, form) -> JSONResponse:
        subject = str(form.get("sub") or "").strip() or "support-agent"
        scopes = self._requested_scopes(str(form.get("scope") or ""))
        return self._issued(subject, scopes)

    def _issued(self, subject: str, scopes: list[str]) -> JSONResponse:
        scope = " ".join(scopes)
        return JSONResponse(
            {
                "access_token": self._token(subject, scopes),
                "token_type": "Bearer",
                "expires_in": _TOKEN_TTL_SECONDS,
                "scope": scope,
            }
        )


def _authorize_page(params) -> str:
    def hidden(name: str) -> str:
        value = html.escape(str(params.get(name, "")), quote=True)
        return f'<input type="hidden" name="{name}" value="{value}">'

    requested = str(params.get("scope", "")).split()
    boxes: list[str] = []
    for scope in SCOPES:
        checked = "checked" if not requested or scope in requested else ""
        label = html.escape(scope)
        boxes.append(
            f'<label><input type="checkbox" name="scope" value="{label}" {checked}> {label}</label>'
        )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>Sign in to HealthCore company tools</title>
  <style>
    body {{ font-family: sans-serif; margin: 2rem auto; max-width: 32rem; }}
    label {{ display: block; margin: 0.4rem 0; }}
    button {{ margin-top: 1rem; }}
  </style>
</head>
<body>
  <h1>Sign in to HealthCore company tools</h1>
  <p>Choose the scopes this client may use. Inventory writes stay rejected by the server.</p>
  <form method="post" action="/authorize">
    {hidden("response_type")}
    {hidden("client_id")}
    {hidden("redirect_uri")}
    {hidden("state")}
    {hidden("code_challenge")}
    {hidden("code_challenge_method")}
    <label>Your name <input name="sub" value="playground-user" required></label>
    {''.join(boxes)}
    <button type="submit">Allow</button>
  </form>
</body>
</html>
"""
