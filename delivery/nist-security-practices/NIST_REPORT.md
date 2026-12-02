# NIST security practices — HealthCore

This report covers the AI systems on `feature/nist-security-practices`. That branch is the OWASP line, which already contains the compliance agent. It is not a new repository.

Regulation is taken from the HealthCore briefing and kept as two regimes.

- United States: HIPAA. A breach that exposes protected health information must be notified within 60 days. A Business Associate Agreement is required with the language-model provider.
- United Kingdom: UK GDPR. The Information Commissioner's Office must be notified within 72 hours of detecting a breach. A Data Processing Agreement is required with any external processor.

No patient identifier appears in this report or in the tests.

## Where a model receives external input

- A staff question on `POST /agent/query`, on `POST /knowledge/query`, and on the compliance WebSocket.
- Policy text retrieved from the knowledge base before the answer is generated.
- Ticket and inventory rows returned by the MCP tools.

User text, retrieved text, and tool rows are data. The system prompt is a separate message. Retrieved sentences that try to change the instructions are dropped before the model sees them.

## Inventory

| Component | In this branch | Owner of the control | Third party |
| --- | --- | --- | --- |
| Policy RAG pipeline | Yes. `data/pipelines/rag.py` | Claire Whitfield, Compliance | Model provider. The key is `LLM_API_KEY` in the environment. The US control is the Business Associate Agreement. The UK control is the Data Processing Agreement. |
| Compliance agent | Yes. `services/support_agent` | Claire Whitfield, Compliance | Same model provider. |
| Agent memory | Yes. A fact is stored only after an explicit approval. | Claire Whitfield, Compliance | None. The store is a local file. |
| MCP ticket and inventory tools | Yes. Read-only, and each row is checked before use. | Clinic operations | None. The tools read HealthCore records. |
| Compliance WebSocket | Yes. Staff JWT required. The same rate limit applies before the model runs. | Claire Whitfield, Compliance | None. |
| Access audit log | Not built as a record of who opened which clinical record. The agent decision log and the memory audit are the logs that exist, and both keep clinical content out. | Claire Whitfield, Compliance | None. |
| Clinical documentation assistant | Not built. | A physician would have to confirm a note before it is signed or sent. | Not connected. |
| Automated referral or patient notification | Not built. | A staff member would have to confirm before a patient is contacted or a history is shared. | Not connected. |
| RFP notification stream | Not in this branch. It is an unmerged line. | Not assigned here. | Not in this tree. |

## NIST functions

### Govern

Action: Compliance owns the agent and the policy corpus. HIPAA and UK GDPR are recorded above as separate duties, including the two notification deadlines and the two vendor agreements.

### Identify

Action: The inventory table lists every AI component on this branch, names the owner, and says when a third party is involved.

### Protect

Action: `POST /agent/query`, `POST /knowledge/query`, and the compliance WebSocket refuse calls past the staff member's rate limit. The default is 30 calls in 60 seconds, from `AGENT_QUERY_RATE_LIMIT`. An instruction override is refused before the model runs. Instruction lines inside a retrieved document are removed. Ticket and inventory rows that fail the shape check are not used. Secrets are read from the environment. `services/api/.env.example` leaves `LLM_API_KEY` empty.

Protected health information: no log, event, or model output stores patient identifiers or clinical content. The decision log records the action, the reason, and the run id. The trace stores `[redacted]` in place of the question. The memory audit stores `[redacted]` when a field names a patient or a clinical detail. The tests for this report do not contain a patient name or an identifier.

### Detect

Action: Each agent turn writes `agent action`, `reason`, and `run_id`. The question text is not in that line. The node trace stores `[redacted]` in place of the question.

### Respond

Action: A breach that exposes protected health information uses the briefing deadlines, kept as two regimes. HIPAA notification in the United States is within 60 days. UK GDPR notification to the Information Commissioner's Office is within 72 hours of detection. A refused agent turn is the immediate control for an instruction override. The reason is `instruction_change` or `output_validation`. That refusal is not the breach notice.

### Recover

Action: A rate-limited caller waits and retries. No patient message is sent, and no clinical note is signed, because those products are not in this branch. Service for staff policy questions continues on the next allowed call.

## Gaps left open

| Gap | Risk | Mitigation proposed |
| --- | --- | --- |
| The rate limit lives in one API process. | A second process would not share the counter, so a caller could exceed the limit by spreading calls. | Move the counter to a shared store before more than one API process is run. |
| Clinical notes and patient notification are not built. | There is no code yet that could sign a note or contact a patient. | Do not add those actions until a staff confirmation step exists. |
| The RFP notification stream is on another unmerged branch. | It was not part of this review. | Audit it when that branch is merged. |

## Irreversible actions

The briefing treats these as irreversible: signing or sending a clinical note, notifying a patient, sharing a history across clinics, and changing a referral or appointment status. None of those actions exist in this branch. The one write the agent can propose is a memory fact, and that write waits for an explicit approval.
