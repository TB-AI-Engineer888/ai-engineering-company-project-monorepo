# OWASP Top 10 audit (2021)

HealthCore fork. Categories use the 2021 numbers because the briefing's A01, A02, and A05 are Broken Access Control, Cryptographic Failures, and Security Misconfiguration.

Each category is judged separately for the backend, the staff frontend (`uis/backoffice`), and the agent (`services/support_agent`). A component the briefing names but this branch does not contain is marked "does not apply."

In this tree: clinical RAG (`data/pipelines/rag.py`), compliance agent, staff frontend, telemetry report, inventory API, and incident API. Not in this tree: a clinical documentation assistant, an automated referral sender, and the RFP SSE branch (`feature/sse-notifications` was never merged). No patient identifiers are included in this report or in the tests.

## Critical findings

| Finding | Lane | Fix | Proof |
| --- | --- | --- | --- |
| Agent HTTP routes accepted a caller with no JWT | Agent and backend | `Depends(get_current_user)` on `POST /agent/query`, `GET /agent/traces/{run_id}`, `GET /agent/guardrails/summary` | `tests/security/test_owasp_access.py` |
| `POST /knowledge/query` accepted a caller with no JWT | Backend | Same dependency at `services/routers/knowledge.py` line 29 | same test |
| `GET /telemetry/report` accepted a caller with no JWT, and the page did not send a token | Backend and frontend | Dependency at `services/routers/telemetry.py` line 60. The page sends `Authorization` | same test, `uis/backoffice/src/components/telemetry-report.tsx` |
| Qdrant was published on every interface | Backend | `docker-compose.yml` binds `127.0.0.1:6333:6333` | same test |

## Hardening

| Control | Where |
| --- | --- |
| Non-root operator `healthcore-ops` | `infra/security/sshd-healthcore.conf`, `infra/security/permissions.sh` |
| `PermitRootLogin no` | `infra/security/sshd-healthcore.conf` |
| Code mode 750, logs mode 750, secrets mode 700 | `infra/security/permissions.sh` |
| Firewall default deny. Open only 22, 43123, and 43180 | `infra/security/firewall.rules` |

These files are the host policy. They were not applied to this workspace, because this machine is not the clinic server.

## Category matrix

### A01 Broken Access Control — applies

- Backend. Critical. The routes in the table above had no staff check. Inventory (`services/routers/inventory.py`), incident analysis (`services/api/main.py`), and reporting already required `get_current_user`. Fixed.
- Frontend. Critical for the telemetry report, which called `/telemetry/report` with no token. Other staff calls go through `apiRequest` with the session token. Fixed.
- Agent. Critical, and audited separately from the backend. Invoking the agent is `POST /agent/query` and the WebSocket. The WebSocket already closed with 1008 when the token was missing (`services/support_agent/chat.py`). The HTTP routes did not. There is no tool that reads a clinic record or sends a referral. Ticket and inventory reads stay behind the same staff check. Fixed.

### A02 Cryptographic Failures — applies

- Backend. Not critical. `signing_secret()` in `services/api/settings.py` refuses to start without `SECRET_KEY`. Passwords are stored with bcrypt (`services/api/security.py`). The model key is `LLM_API_KEY` in the environment, not in source.
- Frontend. Does not apply to model keys. The browser stores only the staff session token.
- Agent. Not critical. A failed agent call returns the fixed sentence "The support agent could not complete this question." The handler does not attach the traceback (`services/support_agent/router.py` lines 35-38). The log line records `staff_id` only (line 32).

### A03 Injection — applies

- Backend. Not critical. Inventory and reporting queries use SQLModel `select()`, not SQL built from the request.
- Frontend. Does not apply. The staff UI does not insert HTML from the server into the page.
- Agent. Not critical. The harness refuses instruction-override questions and blocks patient markers in model output. Covered by `tests/pipelines/test_agent_guardrails.py`.

### A04 Insecure Design — does not apply as a critical gap

- Backend. Login, registration, and the staff session already exist. No new trust boundary was missing outside A01.
- Frontend. Staff pages sit behind the existing auth guard.
- Agent. A memory fact is stored only after an explicit approval (`services/support_agent/memory.py`). There is no route that signs a clinical note or notifies a patient. Those products are not in this branch.

### A05 Security Misconfiguration — applies

- Backend. Critical for Qdrant. `docker-compose.yml` published port 6333 on every interface. It now binds `127.0.0.1` only. CORS listed port 3000, which is not the staff app. `services/api/main.py` lines 123-126 now allow only port 43123. `GET /health` stays public and returns `status` and `service` only.
- Frontend. Does not apply beyond the report call fixed under A01.
- Agent. Applies. The agent is the API process. The host policy runs that process as `healthcore-ops`, not root, and the firewall does not open the model or database ports. No debug flag is set on the agent route.

### A06 Vulnerable and Outdated Components — applies, not critical

- Backend, frontend, and agent. Dependencies are declared in `services/api/pyproject.toml` and `uis/backoffice/package.json`. This audit did not confirm a vulnerable version, so nothing was marked critical and no dependency was bumped on a guess.

### A07 Identification and Authentication Failures — applies, not critical

- Backend. Login checks bcrypt, returns one generic error, and does not echo the submitted email. JWT expiry is enforced in `decode_access_token`.
- Frontend. The login page is the staff entry. The telemetry report now sends the same token.
- Agent. The WebSocket rejects a missing or invalid token before any chat event (`tests/test_chat_ws.py`). The HTTP routes now use that same JWT.

### A08 Software and Data Integrity Failures — does not apply

- Backend. No route accepts a pickled object or an unsigned update.
- Frontend. The app does not load code from a request parameter.
- Agent. Approved memory is a local JSON file written by the process. It is not a remote package.

### A09 Security Logging and Monitoring Failures — applies, not critical

- Backend. The timing log records method, path, and status (`services/api/main.py`). It does not record the request body.
- Frontend. Does not apply. The browser is not the audit log.
- Agent. After the fix, an accepted query logs `staff_id` and does not log the question text (`services/support_agent/router.py` line 32). Login failures do not log the email.

### A10 Server-Side Request Forgery — does not apply

- Backend. No route fetches a URL supplied by the caller. `LLM_API_URL` is operator configuration.
- Frontend. Does not apply.
- Agent. Retrieval uses the configured Qdrant client, not a caller-supplied address.

## Before and after

Unauthenticated `POST /agent/query` now returns 401. The same call with a staff token and an empty question returns 400, which is the existing validation and not an authorization failure.

Unauthenticated `GET /telemetry/report` and `POST /knowledge/query` return 401. A staff token receives the report.

`docker-compose.yml` contains `127.0.0.1:6333:6333`. The firewall file does not allow 6333.
