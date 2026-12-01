# Milestone — Agentic RFP Workflow: Approval & Completion (Part 3 of 3)

Company: HealthCore. Each department owner approves that department’s section. The final proposal is stored only after revenue, clinical, and compliance have all approved.

| What | Where |
| --- | --- |
| Approval graph | `data/pipelines/rfp_approval/` |
| Checkpoint | `data/checkpoints/rfp_approval.sqlite` (`rfp-{ticket_id}:{department}`) |
| Open approval | `POST /api/rfp/tickets/{ticket_id}/approval` |
| Record one decision | `POST /api/rfp/tickets/{ticket_id}/approval/{department_id}` |
| Final document | `rfp_final_documents` |
| Page | `uis/backoffice` route `/rfp` |
| Simulated run | `scripts/simulate_rfp_approval.py` |
| One stored ticket | `scripts/run_rfp_approval.py` |

A ticket must already be `under_evaluation` or `needs_human_review`. Opening approval sets `waiting_for_approval`. Approving one department does not resume the others. When all three are approved and no patient identifier remains, the ticket is `done` and the proposal text is on the ticket.

---

# Milestone — Agentic RFP Workflow: Response Generation (Part 2 of 3)

Company: HealthCore. This part drafts a department section from the Part 1 handoff and evaluates it. It does not read the PDF again.

| What | Where |
| --- | --- |
| Draft and evaluation loop | `data/pipelines/rfp_response/` |
| Start a draft | `POST /api/rfp/tickets/{ticket_id}/response` |
| Stored on the same ticket | `department_sections.draft_content` and `evaluation_results` |
| Page | `uis/backoffice` route `/rfp` |
| Run one ticket | `scripts/run_rfp_response.py` |

A ticket must already be `intake_complete`. The page sets `drafting`, then `under_evaluation`. Each section keeps a readability, relevance, and compliance result. A section that still fails after three iterations stays on the ticket as `needs_human_review` and is included in the Part 3 handoff. When every section passes, the ticket stays `under_evaluation` and the handoff sets `ready_for_part_3`.

---

# Milestone — Agentic RFP Workflow: Intake & Routing (Part 1 of 3)

Company: HealthCore. This part classifies a client PDF, stores the ticket, and hands the department notes to Revenue Cycle.

| What | Where |
| --- | --- |
| Intake graph | `data/pipelines/rfp_intake/` |
| Ticket routes | `POST /api/rfp/tickets`, `GET /api/rfp/tickets`, `GET /api/rfp/tickets/{ticket_id}` |
| Tables | `rfp_tickets`, `rfp_metadata`, `department_sections` in `services/models.py` |
| Upload page | `uis/backoffice` route `/rfp` |
| Reprocess one ticket | `scripts/reprocess_rfp_intake.py` |
| Print a handoff without the API | `scripts/smoke_rfp_intake.py` |

Upload a PDF in the backoffice. The response is the ticket id while status is `analyzing`. The page polls until the status is `intake_complete` or `discarded`. A completed ticket lists Tom Callahan, Dr. Marcus Reid, and Claire Whitfield with the aspects taken from the PDF. A document that is not a client RFP is `discarded` and does not stop other tickets.

---

# Milestone — Designing a Business Performance Data Pipeline (Part 1 of 3)

Company: HealthCore. This part is the design only.

| What | Where |
| --- | --- |
| Design document | [data/pipelines/PIPELINE_DESIGN.md](./data/pipelines/PIPELINE_DESIGN.md) |
| Pipeline entry | `data/pipelines/pipeline.py` |
| Reporting routes | `services/reporting/router.py` |
| KPI tests | `tests/pipelines/test_pipeline.py` |
| Leadership report | `uis/backoffice` page `/reporting` |

The pipeline reads `telemetry_events` and writes `reporting.monthly_clinic_supply_performance`. It does not change `services/telemetry/analysis.py` or `GET /telemetry/report`.

---

# Frontend Performance Audit

Search for **Frontend Performance Audit**. The deliverables are on `main`:

| What | Where |
| --- | --- |
| Initial scores and root causes | [AUDIT.md](./AUDIT.md) |
| Corrections and before/after scores | [REPORT.md](./REPORT.md) |
| Lighthouse screenshots | [audit/before](./audit/before) and [audit/after](./audit/after) |

The public site is `uis/healthcore-website`. The backoffice is `uis/backoffice`. The shared field added for this audit is `uis/backoffice/src/components/form-field.tsx`.

---

# Milestone — Backend: Inventory Management with ORM & Dual Database

https://github.com/TB-AI-Engineer888/ai-engineering-company-project-monorepo

Company: HealthCore. This is the project.

| What | Where |
| --- | --- |
| Briefing | `05-backend-inventory-orm/healthcore-BRIEFING.md` |
| Routes, all under `/inventory` | `services/routers/inventory.py` |
| Tables: MedicalSupply, SupplyDelivery, SupplyConsumption | `services/models.py` |
| Request and response schemas | `services/schemas.py` |
| TinyDB for login, Supabase for inventory | `services/database.py` |
| Stock math | `services/inventory_stock.py` |
| Seed data | `services/seed_inventory.py` |
| App entry | `services/api/main.py` |
| Medical supplies page | `uis/backoffice` route `/backoffice/inventory/products` |
| Delivery form | `/backoffice/inventory/orders/inbound` |
| Consumption form | `/backoffice/inventory/orders/outbound` |
| Order history | `/backoffice/inventory/orders` |

Routes: `GET /inventory/products`, `POST /inventory/products`, `GET /inventory/products/{id}`, `POST /inventory/orders/inbound`, `POST /inventory/orders/outbound`, `GET /inventory/orders`.

Stock is deliveries minus consumptions. It is not stored. Login stays in TinyDB. Inventory stays in Supabase.

The backoffice captures telemetry through `uis/backoffice/src/services/telemetry.ts`. The only call site is `track(eventType, properties)`. The browser reads `NEXT_PUBLIC_TELEMETRY_ENDPOINT` (see `uis/backoffice/.env.example`) and posts batches to `POST /telemetry/events`. The API reads `TELEMETRY_ENDPOINT` (see `services/api/.env.example`) and, in this phase, validates the batch and returns `{ "received": N }`. `inventory_cache_summarised` is a server counter with no backoffice moment, so it is not captured here.

---

# AI Engineering Company Project — Student Template

[![4Geeks Academy](https://img.shields.io/badge/4Geeks-Academy-blue)](https://4geeksacademy.com)
[![AI Engineering](https://img.shields.io/badge/track-AI%20Engineering-green)](https://4geeksacademy.com/es/programas-de-carrera/ingenieria-ia)

_Base template for transversal projects in the AI Engineering Career Program — 4Geeks Academy._

> _Instrucciones disponibles en español en [README.es.md](./README.es.md)._

---

## Purpose

This repository is the **starter template** for transversal projects. You will work on real company scenarios (Brasaland, TrackFlow, Nexova), building deliverables that map to course milestones (Web, Programming, Backend, Telemetry, RAG, Agents, Workflows, Real-time).

- Create a template from this repository.
- Replace the placeholder `CONTEXT.md` with your assigned company context.
- Use `skills/` and the directory-level `README.md` files as working guidance.

---

## Current status of the template

The repository currently provides a **base folder structure and documentation skeleton**. It does not include runnable apps or global scripts yet.

- `CONTEXT.md` is a placeholder and must be replaced with your assigned company context.
- There is no root `AGENTS.md` yet.
- Shared package metadata exists in `packages/shared/package.json` (`@repo/shared-types`), but no workspace runner is configured at root.

---

## Repository structure

```text
ai-engineering-company-project-monorepo/
├── README.md
├── README.es.md
├── CONTEXT.md                # Placeholder to be replaced with assigned context
├── agents/                   # Agent patterns/templates and tools docs
├── data/                     # raw, process, pipelines, eval
├── docs/                     # Project and architecture documentation
├── infra/                    # Docker, Terraform, deployment configs
├── internal/                 # CLIs, packaged migration scripts, internal utilities
├── mcps/                     # Model Context Protocol (MCP) Servers
├── packages/
│   └── shared/               # Shared package (@repo/shared-types)
├── scripts/                  # Script conventions/documentation
├── services/                 # APIs and background workers
├── shared/                   # Shared assets/conventions at repo level
├── skills/                   # Reusable agent skills
├── uis/                      # User interfaces (React, Next.js, Streamlit, HTML)
└── workflows/                # Automation/orchestration documentation
```

---

## How to start

1. **Use this repository as a template** and create your own project repo.
2. **Clone** your repository (or open it in Codespaces).
3. **Replace** `CONTEXT.md` with the full context for your assigned company.
4. **Review** each top-level folder `README.md` to understand intended responsibilities (`uis/`, `services/`, `data/`, `skills/`, etc.).
5. **Start implementing** milestone deliverables in `uis/` and `services/`, reusing `packages/shared/` and `data/` as needed.

---

## Milestones (reference)

| Milestone | Focus        | Typical deliverables                        |
| --------- | ------------ | ------------------------------------------- |
| 0         | Prework      | Environment setup, first prompts            |
| 1         | Web          | Corporate website, forms, SEO               |
| 2         | Programming  | Business logic, scoring, calculations       |
| 3         | AI-driven UI | AI-generated interfaces                     |
| 4         | Next.js      | Portals, loyalty app, operations UI         |
| 5         | Backend      | Central API (locations, menus, sales, etc.) |
| 6         | Telemetry    | Data pipeline, dashboards                   |
| 7         | RAG & Memory | Semantic knowledge base, search             |
| 8         | Agents       | Support, onboarding, training agents        |
| 9         | Workflows    | n8n automations                             |
| 10        | Real-time    | Live dashboards, alerts, streaming          |

---

## Links

- [4Geeks Academy — AI Engineering](https://4geeksacademy.com/es/programas-de-carrera/ingenieria-ia)
- [How to start a coding project](https://4geeks.com/lesson/how-to-start-a-project)

---

## Contributors

This template was built as part of the 4Geeks Academy AI Engineering Career Program by [@marcogonzalo](https://www.linkedin.com/in/marcogonzalo) and [@alezanchezr](https://x.com/alesanchezr) and many other contributors. Find out more about our [AI Engineering Course](https://4geeksacademy.com/en/career-programs/ai-engineering), and [other courses](https://4geeksacademy.com/en/program-comparison).

You can find other templates and resources like this at the [4Geeks Academy GitHub page](https://github.com/4geeksacademy).

_This template is maintained by 4Geeks Academy for the AI Engineering track. For exclusive use in the programme._
