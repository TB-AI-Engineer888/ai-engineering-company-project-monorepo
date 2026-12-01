# Testing

FastAPI project root: `services/api`. Frontend project root: `uis/backoffice`.

## Run

```bash
cd services/api
uv run pytest
uv run pytest --cov
```

```bash
cd uis/backoffice
npx jest --coverage
```

## Register — `POST /users`

`tests/test_register.py`

- Happy path: a new email and password create an active account and a profile. The password hash is not returned.
- Edge case: the stored role is `user`.
- Failure: a duplicate email is rejected. An empty password is rejected.

Included because a duplicate account and an empty password are the registration failures covered here.

## Login — `POST /auth/login`

`tests/test_login.py`

- Happy path: the correct email and password produce a token whose subject is that user id.
- Edge case: an inactive account is rejected.
- Failure: a wrong password, an unknown email, and an empty password are rejected.

Included because login must accept only an active account with the stored password.

## Token — `GET /auth/me`

`tests/test_token.py`

- Happy path: a valid token resolves to that user and includes the profile.
- Edge case: a signed token with no subject is rejected. A user with no profile returns `profile: null`.
- Failure: an expired token, a malformed token, a missing token, and a token for an inactive or deleted user are rejected.

Included because the reported outage was token expiration, and a signed token can still be unusable.

## Coverage

`uv run pytest --cov` from `services/api` (statement coverage):

| Module | Coverage |
| --- | --- |
| `security.py` | 100% |
| `users.py` | 100% |
| `deps.py` | 100% |
| `profiles.py` | 100% |

Authentication module (`security.py`, `users.py`, `deps.py`): 100%.

## RFP intake

`tests/test_rfp_intake.py`, `tests/pipelines/test_rfp_classifier.py`, `tests/pipelines/test_rfp_worker.py`, `tests/pipelines/test_rfp_persistence.py`

- A PDF upload returns 202 with status `analyzing`. The finished ticket is `intake_complete` and names the three department owners.
- A vendor pitch is `discarded` and leaves an accepted ticket unchanged.
- A patient name, diagnosis, and record number in the PDF are absent from the ticket JSON. The ticket is flagged for Compliance.
- A crash leaves the ticket on `analyzing` with a fixed message and `handoff_ready` false.
- A file that is not a PDF is rejected.

Pipeline tests also run from the repository root paths above. From `services/api`:

```bash
uv run pytest tests/test_rfp_intake.py ../../tests/pipelines/test_rfp_classifier.py ../../tests/pipelines/test_rfp_worker.py ../../tests/pipelines/test_rfp_persistence.py
```

## RFP response

`tests/pipelines/test_rfp_generator.py`, `tests/pipelines/test_rfp_evaluator.py`, `tests/test_rfp_intake.py`

- A revenue draft quotes USD and does not invent a price when the request has no budget. A clinical draft keeps the stated population.
- A generated compliance section can pass readability, relevance, and the briefing checks.
- A US draft with no Business Associate Agreement fails rule `baa-us`.
- A section that stays too short hits the iteration limit, keeps the last draft, and the ticket handoff is still ready for Part 3. The feedback names the 100-word readability threshold.
- One failing department does not drop the other two.
- After a valid PDF is deleted, `POST /api/rfp/tickets/{id}/response` still returns drafts and a passing evaluation. A discarded ticket is rejected with 409.

From `services/api`:

```bash
uv run pytest tests/test_rfp_intake.py ../../tests/pipelines/test_rfp_generator.py ../../tests/pipelines/test_rfp_evaluator.py
```

## RFP approval

`tests/pipelines/test_rfp_approval.py`

- A department pauses at `interrupt`, then `resume` continues that branch.
- `request_changes` stops at the iteration limit.
- A section with a diagnosis is redacted and sent back by Claire Whitfield (`phi-detected`). The stored draft and the trace do not keep the diagnosis. A later approval of the redacted text can finish.
- A US section that uses the UK agreement is corrected and sent back by Claire Whitfield (`baa-dpa-mismatch`), including Compliance.
- Clinic capacity below the covered population waits until Compliance has approved, then Tom Callahan (`capacity-vs-population`) reduces the covered population and sends Revenue and Clinical back.
- Approving clinical leaves revenue interrupted.
- The final document is absent until every department is approved.
- `scripts/simulate_rfp_approval.py` runs one sample from intake through the stored proposal text.

From `services/api`:

```bash
uv run pytest ../../tests/pipelines/test_rfp_approval.py
```

## RFP notifications

`tests/test_rfp_sse.py`, `uis/backoffice/tests/rfp-sse.test.ts`

- A missing JWT is rejected and the body is not an event stream.
- A classified RFP is one SSE frame: `text/event-stream`, `event: rfp_ticket_created`, and JSON `data` with `ticket_id`, `rfp_id`, `client_name`, `client_country`, `program_type`, `status` `analyzing`, and `created_at`. A vendor pitch emits nothing.
- A ticket registered while the stream is down is replayed from `Last-Event-ID`. The earlier ticket is not sent again.
- Two open streams each receive the same ticket.
- The browser client uses `fetch`, waits 1s, 2s, then 4s after failed reads, and sends `Last-Event-ID` on the next connection. The same `ticket_id` is not inserted twice.

From `services/api`:

```bash
uv run pytest ../../tests/test_rfp_sse.py
```

From `uis/backoffice`:

```bash
npx jest tests/rfp-sse.test.ts
```

## Extra — users and profiles

`tests/test_users.py` and `tests/test_profiles.py`

- Users: list and read hide the password hash. Editing another user is forbidden. An admin can change role and password. A member cannot change role. A duplicate email on update is rejected. Update or delete of a missing user fails. Deleting a user removes the profile.
- Profiles: read and update keep fields that were not sent. An empty name can be saved. A missing profile is rejected.

`users.py` and `profiles.py` statement coverage: 100%.

## Extra — frontend session helpers

`uis/backoffice/tests/session.test.ts`

- `getToken`: returns the stored token; returns null when none is stored.
- `setToken`: writes the token; throws when no browser storage exists.
- `clearToken`: removes the token; stays empty when nothing was stored.

`npx jest --coverage` from `uis/backoffice`: `session.ts` 100% lines, 88.88% statements.
