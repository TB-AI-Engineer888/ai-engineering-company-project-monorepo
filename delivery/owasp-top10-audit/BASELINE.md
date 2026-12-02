# Baseline before remediation

Recorded on `feature/websocket-chat` before the fixes in this branch. This workspace is not the clinic server, so SSH on this machine was not changed. The baseline is the configuration the application host was using.

## Access

- Application processes had no dedicated user. Nothing in the repo named a non-root operator.
- No SSH policy was stored in the repo, so a host installed from the defaults would still allow direct root login.
- Code, logs, and secret files had no separate permission rules.

## Ports

- Staff frontend: `43123`
- API: `43180`
- Qdrant was published as `6333:6333`, which listens on every interface.
- No firewall rule file denied the other ports.

## Application defaults

- `POST /agent/query`, `GET /agent/traces/{run_id}`, and `GET /agent/guardrails/summary` did not require the backoffice JWT.
- `POST /knowledge/query` did not require the JWT.
- `GET /telemetry/report` did not require the JWT. The staff page called it without an `Authorization` header.
- CORS allowed `http://localhost:3000` and `http://127.0.0.1:3000` in addition to the staff app on port `43123`.
- The compliance-agent WebSocket already rejected a missing token.
- Inventory, incident analysis, and reporting already required the JWT.
- `SECRET_KEY` is read from the environment. It is not stored in source.
- The agent log path did not record a staff id, and error responses from the agent do not include a traceback.
