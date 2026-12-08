# AI Trust Platform — Technical Reference

**Version:** 1.2  
**Branch:** main  
**Audience:** Engineers, auditors, and integration consumers

---

## Table of Contents

1. [System Architecture](#1-system-architecture)
2. [Functional Modules](#2-functional-modules)
3. [Data Model](#3-data-model)
4. [Business Workflows](#4-business-workflows)
5. [Roles and Permissions](#5-roles-and-permissions)
6. [Integrations](#6-integrations)
7. [Deployment](#7-deployment)
8. [Security](#8-security)
9. [EU AI Act Compliance](#9-eu-ai-act-compliance)
10. [Known Limitations](#10-known-limitations)
11. [Glossary](#11-glossary)

---

## 1. System Architecture

### 1.1 Component map

```
┌─────────────────────────────────────────────────────────────────────────────┐
│  Browser                                                                    │
│  Luigi Shell (MFE orchestrator, nginx, port 8080)                          │
└───────────────┬─────────────────────────────────────────────────────────────┘
                │ oauth2-proxy  ←→  Keycloak (auth, port 8180)
                ▼
┌──────────────────────────────────────────────────────────────────────────┐
│  Reverse Proxy / Shell (nginx, port 8080)                                │
│  Routes /registry/, /compliance/, /overview/, /users/, /audit/,          │
│  /admin/, /monitoring/, /alerts/, /dta/, /ai-test-bed/ → MFE bundles    │
│  Routes /api/registry/, /api/compliance/, … → backend FastAPI services   │
└──────────────────────────────────────────────────────────────────────────┘
         │
         ├─── ai-system-registry (FastAPI, port 8001)
         ├─── compliance (FastAPI, port 8007)
         ├─── overview (FastAPI, port 8004)
         ├─── audit (FastAPI, port 8009)
         ├─── users (FastAPI, port 8008)
         ├─── admin (FastAPI, port 8010)
         ├─── monitoring (FastAPI, port 8003) [MVP-off]
         ├─── alerts (FastAPI, port 8005) [MVP-off]
         ├─── decision-trace-analyzer (FastAPI, port 8006) [MVP-off]
         ├─── document-indexing (FastAPI, port 8011)
         ├─── embedding-service (FastAPI, port 8012)
         ├─── cognee-eval (FastAPI, port 8014)
         └─── ai-test-bed (FastAPI, port 8013) [MVP-off]
                     │
         ┌───────────┴────────────────────────────────┐
         ▼                                             ▼
   PostgreSQL 16 (pgvector)                   ClickHouse 24.5
   - ai_trust DB (all services)               - otel DB
   - openfga DB (OpenFGA)                     - audit_events table
                                              - alert_events table
                                              - gen_ai_spans table [MVP-off]
         │
         ▼
   MinIO (object storage)
   - evidence-files bucket
   - indexing-docs bucket
   - branding-assets bucket
```

### 1.2 Background workers

| Worker | Function |
|---|---|
| `audit-flush-worker` | Polls Postgres every 5 s, batch-inserts `AuditEvent` rows into ClickHouse, deletes from Postgres |
| `document-indexing-worker` | Claims `document_versions` rows with status `pending`, parses with Docling, embeds via embedding-service, writes chunks to `document_chunks` |
| `policy-checker-worker` | Evaluates alert rules every 60 s (configurable via `ALERT_POLL_INTERVAL`) against Postgres + ClickHouse, creates/auto-resolves events [MVP-off] |
| `clickhouse-consumer` | Consumes OTLP spans from RabbitMQ, inserts into `otel.gen_ai_spans` [MVP-off] |

### 1.3 Infrastructure components

| Component | Technology | Purpose |
|---|---|---|
| PostgreSQL 16 (pgvector) | StatefulSet | Primary relational store for all services |
| ClickHouse 24.5 | StatefulSet | Append-only audit + telemetry store |
| MinIO | StatefulSet | Object storage (evidence files, documents, branding assets) |
| Keycloak 25 | Deployment | Authentication — session management, OIDC tokens |
| OpenFGA v1.18 | Deployment | Authorization — RBAC enforcement |
| oauth2-proxy v7.6 | Deployment | OIDC proxy — authenticates browser sessions |
| cognee-eval | Deployment/StatefulSet | Graph-based grounded Q&A over EU AI Act text |

### 1.4 Key data flows

**Registration → Classification**
```
Browser POST /api/registry/v1/intake
  → classifier.py (pure Python, < 10 ms)
  → ai_systems row (Postgres)
  → AuditEvent (Postgres buffer → ClickHouse)
```

**Assessment → Compliance score**
```
POST /api/compliance/v1/assessments
  → generate obligations (obligation_templates)
  → generate requirements (requirement_templates)
  → evidence uploaded + approved
  → cascade: requirement fulfilled → obligation fulfilled → score recalculated
  → ai_systems.compliance updated
```

**Audit flush**
```
audit-flush-worker polls Postgres AuditEvent table (5 s interval)
  → batch INSERT into ClickHouse otel.audit_events
  → DELETE from Postgres
```

---

## 2. Functional Modules

### 2.1 AI System Registry (`ai-system-registry/`)

**Purpose:** Central catalogue of all AI systems. Owns registration, classification, and the AI-assisted registration workflow.

**Key functions:**
- Register new AI systems (manual form or AI-assisted conversational flow)
- Deterministic EU AI Act tier classification (`classifier.py`)
- Reclassify when system fields change (`POST /reclassify`)
- Track contributors, planned rollout dates, deployment countries
- Provide per-user feeds for the landing page (open tasks, owned systems)
- Run LLM pipelines for assessment prefill (questionnaire → classification → prefill orchestration)
- Manage Model Cards (`MDL-` prefix) — structured model documentation (base model, license, metrics, sources, datasets) linked N:M to AI systems

**Main API endpoints:**

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/intake` | Register a new AI system |
| `GET` | `/v1/systems` | List systems (paginated) |
| `GET` | `/v1/systems/{id}` | System detail |
| `PUT` | `/v1/systems/{id}` | Update system fields |
| `POST` | `/v1/systems/{id}/reclassify` | Re-run classifier |
| `POST` | `/v1/systems/{id}/questionnaire-llm-run` | Trigger LLM questionnaire pipeline |
| `POST` | `/v1/systems/{id}/assessment/open` | Open/prefill an assessment cycle |
| `POST` | `/v1/systems/{id}/assessment/finalize` | Finalize (all questions confirmed) |
| `POST` | `/v1/systems/{id}/assessment/submit` | Submit assessment to CO |
| `POST` | `/v1/systems/{id}/assessment/issue` | CO issues the assessment (from under_review) |
| `POST` | `/v1/systems/{id}/assessment/reject` | CO rejects the assessment |
| `POST` | `/v1/systems/{id}/assessment/start-new` | Start a new assessment cycle (supersedes current) |
| `GET` | `/v1/me/systems` | Systems owned by the calling user |
| `GET` | `/v1/me/open-tasks` | Open questionnaire tasks for the calling user |
| `POST` | `/v1/classify/evaluate` | Side-effect-free classification (AI test bed) |

### 2.2 Compliance Module (`compliance/`)

**Purpose:** Governance chain — assessments, obligations, requirements, and evidence.

**Key functions:**
- Create and manage assessments per AI system and framework
- Auto-generate obligations and requirements from templates keyed by tier + org_role
- Upload, version, and approve evidence files stored in MinIO
- Cascade evidence approvals through requirements → obligations → assessment score
- Support the full CO review workflow (approve, reject evidence)

**Main API endpoints:**

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/assessments` | Create assessment (auto-generates obligations + requirements) |
| `POST` | `/v1/assessments/{id}/advance-from-classification` | Move assessment out of questionnaire_pending to draft |
| `POST` | `/v1/assessments/{id}/submit` | Submit for CO review |
| `POST` | `/v1/assessments/{id}/approve` | CO approves evidence or compliance items within an assessment (distinct from risk classification issuance — see §4.2) |
| `POST` | `/v1/assessments/{id}/reopen` | Reopen an approved assessment |
| `POST` | `/v1/assessments/{id}/abort` | Abort an assessment |
| `POST` | `/v1/assessments/{id}/historicize` | Mark assessment as inactive (archived) |
| `GET` | `/v1/obligations` | List obligations |
| `GET` | `/v1/requirements` | List requirements |
| `POST` | `/v1/evidence` | Upload evidence (multipart, links to requirements) |
| `POST` | `/v1/evidence/{id}/approve` | Approve evidence (triggers cascade) |
| `POST` | `/v1/evidence/{id}/reject` | Reject evidence (triggers cascade) |
| `GET` | `/v1/evidence/{id}/versions` | List version history of an evidence file |
| `GET` | `/v1/evidence/{id}/download-url` | Presigned MinIO download URL |

### 2.3 Overview / Landing Zone (`overview/`)

**Purpose:** Compliance posture dashboard and per-user landing page.

| Hash route | Page | Description |
|---|---|---|
| `#/overview` | Landing Zone | Owner view (open tasks, owned systems, assessment stages) or CO view (recent systems, review queue) |
| `#/tasks` | Task View | Questionnaire tasks assigned to the calling user |
| `#/dashboard` | Compliance Overview | Org-wide KPI tiles, tier distribution, obligation status donut, compliance trend, evidence gap |

### 2.4 Audit Trail (`audit/`)

**Purpose:** Immutable, queryable record of all significant platform actions.

**Instrumented actions:** `system.registered`, `system.imported`, `system.deleted`, `system.reclassified`, `assessment.created`, `assessment.submitted`, `assessment.approved`, `assessment.aborted`, `assessment.aborted_under_review`, `assessment.historicized`, `assessment.deleted`, `evidence.uploaded`, `evidence.approved`, `evidence.rejected`, `evidence.deleted`.

> **Note:** `assessment.returned` (CO returns to owner) is logged at application level only (`logger.info`) — it does not produce an `AuditEvent` row and is not queryable via the audit trail.

**Data flow:** `log_audit_event()` → `AuditEvent` row committed atomically with the business action → `audit-flush-worker` batch-inserts into ClickHouse every 5 s → ClickHouse two-tier storage (hot: local disk < 7 days; cold: MinIO, auto-moved; never deleted).

| Method | Path | Description |
|---|---|---|
| `GET` | `/v1/events` | Paginated event list with filters |
| `GET` | `/v1/events/{id}` | Event detail including `changes` dict |
| `GET` | `/v1/systems` | List AI systems that have audit events |
| `GET` | `/v1/stats` | KPI counts with trend vs. previous window |

### 2.5 Users (`users/`)

**Purpose:** User management and role assignment backed by Keycloak + OpenFGA.

**Key functions:**
- List and search users
- Assign/revoke roles (enforces single-role-per-user invariant)
- Expose per-user permissions for frontend gating
- Support custom role creation (stored in Postgres, permission tuples in OpenFGA)

### 2.6 Platform Administration (`admin/`)

**Purpose:** Administrative configuration accessible only to `platform_administrator`.

**Screens / functions:**
- SMTP configuration and test-email sending
- General platform settings (platform name, support email)
- Branding (logos, colours, org name) with draft/publish workflow
- Bring-your-own-LLM provider configuration (OpenAI-compatible endpoint, test, activate)

### 2.7 Document Indexing (`document-indexing/`)

**Purpose:** Chunked document indexing and hybrid retrieval for assessment prefill and the AI test bed.

**How it works:**
1. Document uploaded → stored in MinIO → `document_versions` row created with status `pending`
2. `document-indexing-worker` claims pending rows, parses with Docling, embeds via embedding-service (`intfloat/multilingual-e5-small`, 384-dim), writes `document_chunks` with `embedding vector(384)`, sets status `indexed`
3. Retrieval: hybrid dense (pgvector cosine) + FTS (`websearch_to_tsquery`) fused with Reciprocal Rank Fusion (RRF)

### 2.8 Compliance Advisor (`ai-system-registry/backend/app/advisor/`)

**Purpose:** A grounded EU AI Act chatbot embedded in the single-page assessment. Answers compliance questions with every answer grounded in cited sources.

**How it works:** A PydanticAI `Agent` runs one stateless chat turn per request. The frontend holds and resends the conversation transcript. Each turn calls two grounding tools:

| Tool | Backend called | What it retrieves |
|---|---|---|
| `search_system_documents` | `document-indexing /v1/retrieve` | Hybrid RAG over the system's uploaded documents |
| `search_eu_ai_act` | `cognee-eval /v1/evaluate` | Grounded Q&A over the EU AI Act graph |

Both tools are best-effort: if unavailable they return an "unavailable" string to the agent rather than causing a 5xx error.

**Source grounding (server-enforced):** Citations are checked against what the tools actually returned. Ungrounded citations are dropped before the response reaches the client.

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/systems/{id}/advisor/ask` | One stateless chat turn; returns `{answer, sources[]}` |

**Guardrails:** `UsageLimits` (request cap, token budget, tool-call cap) + an outer async timeout. A tripped limit returns HTTP 502. An upstream LLM rate-limit returns HTTP 429.

### 2.9 cognee-eval (`cognee-eval/`)

**Purpose:** Graph-based grounded Q&A over the EU AI Act full text, used as a retrieval backend for the Compliance Advisor.

**How it works:**
1. The EU AI Act PDF is ingested into a **Kuzu graph database** (`POST /v1/ingest`) — entities and relationships extracted, vectors stored in LanceDB (768-dim Snowflake model).
2. At query time (`POST /v1/evaluate`), the graph is traversed + retrieved to answer EU AI Act questions with cited passages.
3. In production the graph is **frozen** (a pre-built image snapshot hydrated by an init container at startup). `COGNEE_READONLY=true` disables ingest and feedback routes.

**Deployment modes:**

| Mode | Kubernetes workload | Use case |
|---|---|---|
| Frozen-graph (production) | `Deployment` + init container | Pre-built EU AI Act graph, read-only |
| StatefulSet (ingest) | `StatefulSet` + PVC | Full ingest + feedback loop for graph updates |

cognee-eval is **enabled by default** (`cogneeEval.enabled: true` in `values.yaml`).

### 2.10 AI Test Bed (`ai-test-bed/`) [MVP-off]

**Purpose:** EU AI Act classification test harness. Tests the full RAG-augmented classification pipeline against known expected tiers.

**How it works:**
1. YAML fixture files define test scenarios (system metadata + uploaded documents + expected tier).
2. The orchestrator calls `document-indexing /v1/retrieve` for RAG context, then calls `ai-system-registry /v1/classify/evaluate` (side-effect-free).
3. Results are compared against expected tiers and stored in `test_bed_runs`.

**Seeded test scenarios:**

| ID | Name | Expected tier |
|---|---|---|
| `SYS-TBHIRING` | Hiring screener | `high` |
| `SYS-TBCHATBOT` | Internal chatbot | `transparency` |
| `SYS-TBCREDIT` | Credit scoring | `high` |

The ai-test-bed MFE is currently disabled (`enabled: false` in `values.yaml`). The document-indexing backend it depends on remains enabled.

### 2.11 Monitoring and Alerts (`monitoring/`, `alerts/`) [MVP-off]

Both modules are disabled in the current deployment. The infrastructure is fully implemented and can be enabled without code changes.

- **Monitoring:** Live GenAI signals (latency, tokens, model usage) from ClickHouse + registry analytics from Postgres.
- **Alerts:** Rule-based alerting with a `policy-checker-worker` that evaluates seeded rules (e.g. `prohibited_exists`, `high_risk_on_market_low_compliance`, `model_diverged`) and creates/auto-resolves events in ClickHouse.

---

## 3. Data Model

### 3.1 Key entities

```
ai_systems (SYS-XXXXXXXX)
├── id, name, version, intended_purpose
├── tier: prohibited | gpai-systemic | gpai-standard | high |
│         transparency | minimal_no | pending
├── org_role: pending | provider | deployer | both | importer | distributor |
│             authorised_representative
├── lifecycle: development | testing | prod_ready | market | service | updated | decommissioned
├── workflow_status: draft | business_pending | technical_pending |
│                    pending_review | info_requested | approved | rejected |
│                    returned
├── compliance (float 0–100, auto-recalculated)
├── business_owners (array of usernames)
├── is_gpai, training_compute_flops (GPAI classification inputs)
├── is_chatbot, generates_synthetic_content (transparency-tier inputs)
├── co_issued_transparency (Art. 50 flag for high-risk systems)
├── 8 × Art. 5 prohibited-practice flags
├── 9 × Annex III high-risk area flags
├── planned_rollout_date, deployment_country, git_repo_url
└── contributors (JSONB list of usernames)

assessments (ASS-XXXXXXXX)
├── id, ai_system_id, framework_id
├── status: questionnaire_pending | draft | submitted | pending_review |
│           under_review | returned | approved | inactive
├── tier (snapshot at approval)
├── llm_status: pending | null | failed
├── is_chatbot, generates_synthetic_content (snapshotted at issue)
└── co_issued_transparency (snapshotted)

obligations (OBL-)
├── ai_system_id, assessment_id
├── cluster_id (e.g. P-RM, D-LIM), title, org_role
└── status: applicable | in_progress | fulfilled | not_applicable

requirements (REQ-)
├── obligation_id (FK)
├── requirement_ref (e.g. P-RM-01)
└── status: open | in_progress | fulfilled | not_applicable

evidence (EVD-)
├── requirement_ids (M2M via evidence_requirements)
├── status: awaiting_review | approved | rejected | expired
├── minio_key, filename, evidence_type, validity_until
└── version_label (versioned via evidence_versions)

document_versions (DOCV-)
├── document_id (DOC-), ai_system_id
├── minio_key, status: pending | processing | indexed | failed
├── stage: parsing | embedding | storing | null
├── chunk_count, is_current
└── document_chunks (CHNK-) → embedding vector(384), content_tsv

audit_events (ClickHouse)
├── id, action (resource.verb), actor (username)
├── resource_type, resource_id, ai_system_id
├── changes (JSON diff)
└── created_at

question_states (QST-)
├── assessment_id, system_id, question_key
├── confirmed_at, confirmed_by
├── answer_source: ai_prefilled | manual
├── confidence: high | medium | low
└── assignee_username (per-question delegation)
```

### 3.2 Entity relations (simplified)

```
ai_systems ──< assessments ──< obligations ──< requirements
                                               >──< evidence (via evidence_requirements)
ai_systems ──< documents ──< document_versions ──< document_chunks
ai_systems ──< question_states (per assessment cycle)
```

### 3.3 Compliance score cascade

```
Evidence approved
  → requirement.status = fulfilled
  → (all requirements of obligation fulfilled)
    → obligation.status = fulfilled
  → assessment.score = fulfilled_obligations / non_not_applicable_obligations × 100
    (denominator excludes obligations with status = not_applicable)
  → ai_systems.compliance = avg(assessment.score) across all approved assessments with a non-null score
```

---

## 4. Business Workflows

### 4.1 AI System Registration

1. **User** (AI Engineer or Business Owner) opens the registration form or AI-assisted chat.
2. **System** collects: name, purpose, lifecycle, planned rollout date, deployment country, Git repository URL.
3. **If AI-assisted:** conversational LLM extracts fields; engineer fills technical flags (Art. 5, Annex III, GPAI, transparency).
4. **Classifier** (`classifier.py`) applies the waterfall deterministically:
   - Art. 5 flags → `prohibited`
   - GPAI + compute ≥ 10²⁵ FLOPs → `gpai-systemic`
   - GPAI + compute < 10²⁵ FLOPs → `gpai-standard`
   - Any Annex III flag → `high`
   - Chatbot or synthetic content → `transparency`
   - None of the above → `minimal_no`
5. **System** is persisted with the tier and an audit event `system.registered` is logged.

### 4.2 Assessment Lifecycle

```
[1] New assessment created (POST /assessments)
      Obligations + requirements generated from templates (tier + org_role)
      Assessment status: draft

[2] Owner opens assessment cycle (POST /assessment/open)
      Assessment status: questionnaire_pending (while LLM prefill runs)
      LLM prefill pipeline runs in background:
        - Questionnaire pipeline answers all questions from indexed documents
        - Classification pipeline derives risk/role labels from answers
        - question_states seeded with AI-prefilled answers + confidence
      Assessment status: draft (once prefill completes or is skipped)

[3] Owner reviews and confirms questions
      Each question: Review AI answer → optionally edit → confirm
      Changed answers require a comment before confirmation
      All owner-confirmed → finalize (POST /finalize)

[4] Owner submits (POST /submit)
      Assessment status: pending_review (locked)
      System workflow_status: pending_review
      AuditEvent: assessment.submitted

[5] Compliance Officer reviews
      Reviews question answers, evidence, and classification
      Decision A — Issue Risk Classification (POST /assessment/issue):
        Assessment status: approved
        tier/org_role/classification snapshotted onto assessment row
        AuditEvent: assessment.approved
        ai_systems.compliance recalculated
      Decision B — Return to owner (POST /assessment/reject):
        Assessment status: returned
        System workflow_status: returned
        Owner must address CO comments and re-submit
      Decision C — Reject evidence (POST /evidence/{id}/reject):
        Evidence status: rejected
        Cascade recalculates scores

[6] Evidence → requirement fulfilment
      Any user with evidence:write (AI Engineer, Business Owner, Compliance Officer)
      uploads evidence files (POST /evidence, links to requirement_ids)
      CO approves evidence (POST /evidence/{id}/approve)
      Cascade: requirement → obligation → assessment score → ai_systems.compliance

[7] Reclassification / archiving
      A new assessment cycle supersedes the previous one
      Previous cycle: status = inactive (kept for audit, excluded from score)
```

### 4.3 Evidence Management

1. CO or AI Engineer uploads a file (PDF, DOCX, etc.) and links it to one or more requirements.
2. Evidence is stored in MinIO bucket `evidence-files`.
3. CO approves the evidence.
4. The compliance cascade recalculates requirement/obligation/assessment scores automatically.
5. Evidence can be versioned: a new version replaces the current file; previous versions are retained in `evidence_versions` for the audit trail.
6. Evidence has an optional `validity_until` date; the `policy-checker-worker` alerts when evidence is expiring or expired and auto-marks it as `expired` [MVP-off].

### 4.4 LLM Pipelines

Three pipelines are orchestrated by the registry backend:

| Pipeline | Trigger | Function |
|---|---|---|
| **1 — Questionnaire** | `POST /questionnaire-llm-run` | Answers all questionnaire questions using indexed documents + registration data; stores result in MinIO |
| **2 — Classification** | `POST /classification-llm-run` | Derives per-label EU AI Act risk/role classifications from questionnaire results; stores in MinIO |
| **3 — Prefill orchestration** | `POST /assessment/open` (and `/start-new`, which calls open internally) | Runs pipelines 1 + 2, then seeds `question_states` with AI-prefilled answers, confidence levels, and evidence references |

**Key design constraint:** The LLM never decides the EU AI Act tier during registration — `classifier.py` is a deterministic rule engine that maps input flags to a tier. During assessment prefill (pipeline 3), however, `_on_classification_done` resolves the winning risk label via `hierarchy_solver.solve()` and writes the mapped tier to `ai_systems`; the Compliance Officer then issues the final classification through `POST /assessment/issue`, which stores the CO-selected tier on the assessment snapshot. These are three separate decision paths: (1) flag-based classifier at registration, (2) label-hierarchy resolver after prefill, (3) CO-issued tier at assessment issuance.

See [docs/llm-pipelines.md](llm-pipelines.md) for the full pipeline design and failure policy.

---

## 5. Roles and Permissions

### 5.1 Built-in roles

Roles and their permissions are the single source of truth in `libs/authorization/ai_trust_authorization/constants.py`. The `openfga-provision` Job seeds these tuples into OpenFGA at every deployment.

| Role | Permissions |
|---|---|
| `platform_administrator` | `iam:manage` |
| `ai_engineer` | `systems:read`, `systems:write`, `assessments:read`, `assessments:write`, `evidence:read`, `evidence:write`, `alerts:read`, `alerts:handle`, `monitoring:read`, `audit:read` |
| `ai_compliance_officer` | `systems:read`, `systems:write`, `systems:approve`, `assessments:read`, `assessments:write`, `assessments:approve`, `evidence:read`, `evidence:write`, `evidence:approve`, `alerts:read`, `alerts:handle`, `audit:read` |
| `business_owner` | `systems:read`, `systems:write`, `assessments:read`, `assessments:write`, `evidence:read`, `evidence:write`, `evidence:approve`, `alerts:read`, `audit:read` |
| `auditor` | `systems:read`, `assessments:read`, `evidence:read`, `alerts:read`, `monitoring:read`, `audit:read` |
| `executive` | `systems:read`, `assessments:read`, `alerts:read`, `monitoring:read`, `audit:read` |

> **Note:** `auditor` and `executive` are defined but not assigned to human users in the current deployment. `auditor` is assigned to the `svc-external-api` service principal only.

### 5.2 Key separation-of-duties rules

- `ai_engineer` and `business_owner` have `assessments:write` (submit) but not `assessments:approve`; only `ai_compliance_officer` has `assessments:approve`.
- A business owner can approve their own evidence (`evidence:approve`) but cannot approve assessments.
- `business_owner` does **not** have `systems:approve` — a business owner must not issue/approve their own risk classification (separation of duties, issue #348).
- `platform_administrator` has no access to system or assessment data (`iam:manage` only) — deliberate principle-of-least-privilege.
- Each user holds **exactly one role** (single-role invariant enforced in `assign_role`).

### 5.3 Custom roles

Organisations can create custom roles in the platform UI (Users / IAM). Custom roles are stored in Postgres (`custom_roles`, IDs prefixed `ROLE-`), and their permission tuples are written to OpenFGA. Any combination of the standard permissions can be assigned to a custom role.

### 5.4 Service principals

| Principal | Role | Purpose |
|---|---|---|
| `svc-external-api` | `auditor` | Static-bearer read-only access to `GET /api/registry/v1/external/*` |

---

## 6. Integrations

### 6.1 Thalamus (platform LLM)

- **Type:** OpenAI-compatible HTTP endpoint
- **Configuration:** `THALAMUS_BASE_URL`, `THALAMUS_BEARER_TOKEN`, `THALAMUS_MODEL`, `THALAMUS_VISION_MODEL`
- **Used by:** Assessment prefill pipelines, AI-assisted registration, Compliance Advisor chat
- **Fallback:** If `THALAMUS_BASE_URL` is unset or `"stub"`, an offline deterministic stub answers all LLM calls — used in CI/dev with no real model

### 6.2 Bring-your-own-LLM

- **Type:** Any OpenAI-compatible endpoint (Azure OpenAI, private inference server, etc.)
- **Configuration:** Admin UI → LLM Provider page (endpoint URL + model + API token)
- **Precedence:** Active BYO row overrides Thalamus defaults; deactivating restores the platform default
- **Security:** SSRF guard rejects loopback/private/link-local/metadata IPs; token stored but never returned via API

### 6.3 External read API

- **Type:** Static bearer token (HTTP header `Authorization: Bearer <token>`)
- **Endpoints:** `GET /api/registry/v1/external/*` — read-only access to AI systems
- **Use case:** Third-party integrations that need read access without a Keycloak account
- **Single-tenant only** — returns 401 in multi-tenant mode

### 6.4 SMTP (email notifications)

- **Configuration:** Admin UI → Mail Service (host, port, credentials, TLS)
- **Used by:** AI system registration notifications

### 6.5 Langfuse (optional LLM tracing)

- **Type:** Langfuse SaaS or self-hosted
- **Configuration:** `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` (blank = disabled)
- **Used by:**
  - **Compliance Advisor chat** (`ADVISOR_TRACING=true`): every turn traced end-to-end. Default OFF.
  - **Langfuse Benchmark CI** (`tests/langfuse_benchmark/`): a GitHub Actions workflow runs ground-truth scenarios against the LLM pipelines and reports accuracy metrics to Langfuse.

### 6.6 OpenTelemetry pipeline [MVP-off]

- **Components:** otel-collector, otel-rmq-bridge, RabbitMQ, ClickHouse consumer
- **Purpose:** Collects OTLP traces from AI services, routes through RabbitMQ, stores in ClickHouse for the Decision Trace Analyzer and monitoring dashboards

---

## 7. Deployment

### 7.1 Local development (kind)

```bash
cp .env.example .env   # fill in credentials — defaults work for local dev

make up        # create cluster + bootstrap + build images + helm install
make down      # uninstall + delete cluster

# After a code change (restart Deployments to pick up rebuilt :local images):
make build && make upgrade && make rollout
```

The kind cluster is named `ai-trust`. All services run in the `ai-trust` namespace.

### 7.2 Production (Gardener / Kubernetes)

The platform is packaged as an **OCM component** and deployed via **Flux HelmRelease**. Deployments are namespace-scoped — multiple namespaces can coexist in one cluster.

```bash
# Trigger build + deploy to a cluster from any branch:
gh workflow run build-push-deploy.yml \
  --ref <branch> \
  --field gardener_cluster=ai-trust-test \
  --field namespace=<namespace>

# Check deployment status:
kubectl get pods -n <namespace>
```

See [docs/ci-cd.md](ci-cd.md) for the full deploy flow diagram.

### 7.3 Helm chart

Located at `k8s/helm/ai-trust-platform/`. Key files:

| File | Purpose |
|---|---|
| `values.yaml` | Default values for all environments |
| `values-kind.yaml` | Kind overrides (NodePort, localhost bindings) |
| `values-gardener.yaml` | Gardener overrides (Ingress, TLS, public hostnames) |
| `templates/components.yaml` | Renders the backend+frontend MFE pairs from `values.yaml` `components[]` |
| `templates/jobs.yaml` | One-shot Jobs (db-migrate, openfga-provision, keycloak-provision) |

### 7.4 Database migrations

Migrations are managed with **Alembic** in a single chain at `libs/persistence/ai_trust_persistence/migrations/versions/`. The `db-migrate` Job runs `alembic upgrade head` on every Helm upgrade before any service starts.

```bash
cd libs/persistence
alembic upgrade head                             # apply all pending migrations
alembic revision --autogenerate -m "description" # generate new migration
alembic downgrade -1                             # roll back one step
```

### 7.5 MVP-off services

The following services are implemented but disabled. No code deletion is required to enable them — toggle flags across four files:

| Service | Toggle |
|---|---|
| AI test bed | `components[ai-test-bed].enabled` in `values.yaml` |
| GenAI observability (monitoring, alerts, DTA) | `policyChecker.enabled`, component `enabled` flags |
| OTLP pipeline + RabbitMQ | `otel.enabled`, `rabbitmq.enabled` |

Re-enable checklist: `docker-bake.hcl`, `.ocm/component-constructor.yaml`, `build-and-load-images.sh`, `shell/nginx.conf`, `shell/public/luigi-config.js`, `values.yaml`.

> `cognee-eval` is **enabled by default** (`cogneeEval.enabled: true`). The Compliance Advisor depends on it for EU AI Act Q&A grounding. Document-indexing is also always enabled — the ai-test-bed disables only its own MFE, not the indexing backend it uses.

### 7.6 Environment variables

All credentials are stored in a Kubernetes Secret `ai-trust-env` created by `k8s/scripts/bootstrap.sh` from `.env`.

| Group | Key variables |
|---|---|
| Database | `POSTGRES_*`, `DATABASE_URL` |
| ClickHouse | `CLICKHOUSE_*` |
| MinIO | `MINIO_ROOT_*`, `MINIO_ENDPOINT`, `MINIO_PUBLIC_ENDPOINT` |
| Auth | `KEYCLOAK_*`, `APP_ADMIN_USERNAME`, `APP_ADMIN_PASSWORD`, `OAUTH2_PROXY_COOKIE_SECRET` |
| LLM (Thalamus) | `THALAMUS_BASE_URL`, `THALAMUS_BEARER_TOKEN`, `THALAMUS_MODEL`, `THALAMUS_VISION_MODEL`, `THALAMUS_EMBEDDING_MODEL` |
| Document indexing | `EMBED_MODEL` (default `intfloat/multilingual-e5-small`, 384-dim), `EMBEDDING_DIM` |
| Compliance Advisor | `ADVISOR_TRACING` (`false`), `ADVISOR_TOOL_CALLS_LIMIT` (`10`), `ADVISOR_REQUEST_LIMIT`, `ADVISOR_TOKEN_LIMIT`, `ADVISOR_TIMEOUT_SECONDS`, `COGNEE_BACKEND_URL`, `INDEXING_BACKEND_URL` |
| Langfuse | `LANGFUSE_HOST`, `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY` |
| cognee-eval | `COGNEE_READONLY` (`true`), `COGNEE_GRAPH_TAG` (digest-pinned snapshot ref) |
| Tenancy | `TENANCY_MODE` (`single`, `jwt`, or `header`) |
| External API | `EXTERNAL_API_TOKEN`, `EXTERNAL_API_SERVICE_PRINCIPAL` |
| Batch import | `ENABLE_BATCH_IMPORT` (`false`) — enables the bulk AI system import endpoint (`POST /v1/intake/batch`); off by default |

---

## 8. Security

### 8.1 Authentication

All traffic enters through **oauth2-proxy** on port 8080. No unauthenticated request reaches any backend.

1. Browser sends request to port 8080.
2. oauth2-proxy checks the encrypted session cookie.
3. No valid session → redirect to Keycloak login (port 8180).
4. Keycloak authenticates the user and issues a JWT stored in an encrypted cookie.
5. All subsequent requests include the cookie; oauth2-proxy forwards `X-Forwarded-Preferred-Username` to backends.
6. Backends use the username header to check permissions in OpenFGA. They never decode the JWT directly.

**Keycloak 25** is the sole authentication provider. It does **not** own authorisation decisions.

### 8.2 Authorisation

**OpenFGA** is the sole source of truth for authorisation. Separation is strict:

- **Keycloak** answers: "Is this person who they claim to be?"
- **OpenFGA** answers: "Can this person perform this action?"

Every protected API endpoint calls `require_permission("resource:action")` via a FastAPI `Depends()`. This checks the OpenFGA store for a tuple `(user, can_<action>, platform:global)`. Failure returns HTTP 403 immediately (fail-closed). Backends never use Keycloak realm roles to gate features.

**RBAC model:** flat — users are members of roles, roles grant permissions on a single `platform:global` object.

**Permission naming:** `resource:action` (e.g. `systems:write`, `assessments:approve`). OpenFGA relation = `can_` + verb + `_` + resource (e.g. `systems:write` → `can_write_systems`, `evidence:approve` → `can_approve_evidence`). To add a permission, edit `libs/authorization/constants.py` only — the `openfga-provision` Job regenerates the model at startup.

See [docs/auth-flow.md](auth-flow.md) for the full authentication and authorisation flow diagram.

### 8.3 Audit trail

All significant actions are logged to an immutable ClickHouse table (`otel.audit_events`):

- Logged **atomically** with the business action (same Postgres transaction for the write-ahead buffer)
- **Never deleted** — ClickHouse tiered storage moves old data to MinIO (cold tier) but never purges
- **Immutable** — the audit-flush-worker inserts rows; no service has a DELETE path on ClickHouse audit data
- **Change capture** — `assessment.approved`, `evidence.approved`, `evidence.rejected`, `system.reclassified` include a `changes` dict with before/after values

### 8.4 Data isolation (tenancy)

| Mode | Description |
|---|---|
| `single` (default) | One organisation. All data in the `public` Postgres schema. |
| `jwt` | Multi-tenant. Tenant resolved from OIDC token: `tenant_id` claim, or org parsed from `iss` (`/realms/<org>`) as fallback. Schema-per-tenant Postgres, per-tenant ClickHouse DB, per-tenant MinIO prefix (`t/<tenant>/`). Fail-closed: no valid tenant → 401. |
| `header` | Tenant resolved from an upstream-injected `X-Tenant-Id` header. **Only safe behind a trusted proxy** that sets and strips the header — never expose directly to clients. |

Schema-per-tenant means one tenant's queries cannot inadvertently read another tenant's data. See [docs/tenancy-model.md](tenancy-model.md) for the full model.

### 8.5 Secrets management

- All credentials stored in Kubernetes Secrets (not ConfigMaps).
- SMTP password and LLM API token: stored in DB rows but **never returned** by GET endpoints — only `has_password: bool` / `has_token: bool` exposed.
- LLM provider URLs: validated against an SSRF guard on write — rejects loopback, private, link-local, and cloud metadata IPs.
- Langfuse keys: optional; feature is fully disabled when env vars are blank.

### 8.6 Input validation

- All API inputs validated by Pydantic v2 schemas.
- ClickHouse queries use parameterised queries (`{param:Type}`) — never f-string interpolation.
- SQL queries use SQLAlchemy ORM or parameterised text — never string-interpolated SQL.
- File uploads: MIME-type and size limits enforced server-side.

---

## 9. EU AI Act Compliance

### 9.1 Regulatory scope

The platform implements support for **Regulation (EU) 2024/1689**:

- **Art. 5** — Prohibited practices (8 flags, any true → `prohibited` tier)
- **Annex III** — High-risk AI systems (9 area flags, any true → `high` tier)
- **Art. 50** — Transparency obligations for chatbots and synthetic content generators (`transparency` tier)
- **Art. 51/52** — GPAI model classification (compute threshold 10²⁵ FLOPs)
- **Annex XII** — Technical documentation requirements (addressed via evidence chain)

### 9.2 Risk tier mapping

| EU AI Act concept | Platform tier |
|---|---|
| Prohibited practice (Art. 5) | `prohibited` |
| GPAI with systemic risk (Art. 51) | `gpai-systemic` |
| GPAI without systemic risk | `gpai-standard` |
| High-risk AI system (Annex III) | `high` |
| AI system with transparency obligations (Art. 50) | `transparency` |
| Minimal or no risk | `minimal_no` |
| Classification pending | `pending` |

### 9.3 Deterministic classification

The classifier (`ai-system-registry/backend/app/classifier.py`) is a pure Python function with no I/O and no randomness. Given the same input flags, it always produces the same tier:

- The EU AI Act risk tier is always reproducible from the input fields stored in the database.
- Auditors can verify any classification by inspecting the stored flags and re-running the classifier.
- LLM outputs never influence the tier — they only influence the input flags (questionnaire answers), which the owner reviews and confirms before submission.

### 9.4 Dual risk labelling (high + transparency obligations)

A high-risk AI system that is also a chatbot or generates synthetic content has transparency obligations **in addition to** high-risk obligations (Art. 50 stacking on Annex III):

- The stored `tier` is always `high` (the waterfall returns at the first match).
- `is_chatbot` and `generates_synthetic_content` are stored as independent boolean columns on `ai_systems`.
- The compliance module generates both high-risk and transparency obligations/requirements when `co_issued_transparency` is set on the AI system (snapshotted onto the assessment at issuance).

### 9.5 Governance chain traceability

```
Specific evidence file (MinIO, versioned)
  → approved by named CO (audit event)
  → fulfils specific requirement (REQ-identifier, e.g. P-RM-01)
  → fulfils obligation (cluster, e.g. P-RM "Risk Management System")
  → contributes to assessment score
  → determines ai_systems.compliance (0–100)
```

Auditors can drill from a compliance score down to the original uploaded document.

### 9.6 Classification history and snapshots

When an assessment is approved, the classification is **snapshotted** onto the assessment row (`tier`, `org_role`, `is_chatbot`, `generates_synthetic_content`, `classification_rationale`). Historical assessments remain readable with the classification that was current at approval time, even if the system is later reclassified.

### 9.7 Organisational role (org_role)

| org_role | Description |
|---|---|
| `pending` | Default at registration — before first CO risk classification issuance |
| `provider` | Places the AI system on the market |
| `deployer` | Uses the AI system in a professional context |
| `both` | Develops and deploys the system internally |
| `importer` | Imports an AI system from outside the EU |
| `distributor` | Makes an AI system available on the market |
| `authorised_representative` | Represents a non-EU provider within the EU |

When `org_role = "both"`, the platform generates the **union** of provider and deployer obligation sets (disjoint cluster IDs, no duplicates).

### 9.8 Obligation clusters

Each cluster maps to one obligation in the compliance chain. Requirements within a cluster are stored with a stable `requirement_ref` (e.g. `P-RM-01`). Clusters marked **Limited** apply to the `transparency` tier; all others apply to `high`.

#### Provider obligations

| Requirement ID | Cluster ID | Obligation | AI Act basis | Risk | Requirement title |
|---|---|---|---|---|---|
| `P-RM-01` | `P-RM` | Establish Risk Management System | Article 9 (1)(2); Recital 65, 66 | High | Establish and maintain the risk management system |
| `P-RM-02` | `P-RM` | Establish Risk Management System | Article 9 (2)(a), (b); Recital 65, 66 | High | Identify and assess known and foreseeable risks |
| `P-RM-03` | `P-RM` | Establish Risk Management System | Article 9 (2)(c); Recital 65, 66 | High | Analyse additional risks during operation |
| `P-RM-04` | `P-RM` | Establish Risk Management System | Article 9 (2)(d); Recital 65, 66 | High | Implement risk mitigation measures |
| `P-RM-05` | `P-RM` | Establish Risk Management System | Article 9 (6), (7), (8); Recital 65, 66 | High | Test the effectiveness of risk controls |
| `P-RM-06` | `P-RM` | Establish Risk Management System | Article 72 (2); Article 9 (2); Recital 65, 66 | High | Communicate risk management |
| `P-RM-07` | `P-RM` | Establish Risk Management System | Art. 11, Annex IV | High | Document risk management |
| `P-DG-01` | `P-DG` | Data Governance | Art. 10 (2) (a)-(e), (h), Recital 67-70, 122 | High | Data Management Practices |
| `P-DG-02` | `P-DG` | Data Governance | Art. 10 (2)(f), (g) | High | Bias and Discrimination |
| `P-DG-03` | `P-DG` | Data Governance | Art. 10 (3) | High | Relevance of Datasets |
| `P-DG-04` | `P-DG` | Data Governance | Art. 10 (3) | High | Sufficient Representativeness of Datasets |
| `P-DG-05` | `P-DG` | Data Governance | Art. 10 (3) | High | Best Possible Freedom from Errors and Completeness |
| `P-DG-06` | `P-DG` | Data Governance | Art. 10 (3) | High | Appropriate Statistical Properties |
| `P-DG-07` | `P-DG` | Data Governance | Art. 10 (4) | High | Context-Specific Fitness of Data |
| `P-DG-08` | `P-DG` | Data Governance | Art. 10 (5) | High | Processing of Special Categories of Personal Data for Bias Detection and Correction |
| `P-TD-01` | `P-TD` | Technical Documentation | Article 11; Recital 67, 71, 173; Annex IV | High | Prepare technical documentation before placing on the market |
| `P-TD-02` | `P-TD` | Technical Documentation | Article 11; Recital 67, 71, 173; Annex IV | High | Maintain technical documentation |
| `P-TD-03` | `P-TD` | Technical Documentation | Article 18 (1)(a) | High | Retention of Technical Documentation |
| `P-TD-04` | `P-TD` | Technical Documentation | Art. 11 (1) | High | Minimum Content of the Technical Documentation |
| `P-TD-05` | `P-TD` | Technical Documentation | Article 72(3) | High | Post-market monitoring plan included in technical documentation |
| `P-RK-01` | `P-RK` | Logging and Log Retention | Articles 12 (1) | High | Implement logging |
| `P-RK-02` | `P-RK` | Logging and Log Retention | Articles 12 (2) | High | Use and protect logs appropriately |
| `P-RK-03` | `P-RK` | Logging and Log Retention | Article 19 (1) | High | Retain logs for the required period |
| `P-TR-01` | `P-TR` | Provider → Deployer Information Sharing | Article 13 (1) | High | Transparency and Comprehensibility |
| `P-TR-02` | `P-TR` | Provider → Deployer Information Sharing | Article 13 (2) | High | Provide instructions for use |
| `P-HO-01` | `P-HO` | Human Oversight | Article 14 (3)(a) | High | Integrate human oversight safeguards |
| `P-HO-02` | `P-HO` | Human Oversight | Article 14 (3)(b) | High | Define and document oversight measures |
| `P-HO-03` | `P-HO` | Human Oversight | Article 14 (4)(a) | High | Enable effective human supervision |
| `P-HO-04` | `P-HO` | Human Oversight | Article 14 (4)(b),(c) | High | Automation Bias |
| `P-HO-05` | `P-HO` | Human Oversight | Article 14 (4)(d) | High | Interruption and override |
| `P-HO-06` | `P-HO` | Human Oversight | Article 14 (4)(e) | High | Stop Function |
| `P-HO-07` | `P-HO` | Human Oversight | Article 14; Recital 73 | High | Effective Human Control |
| `P-ARC-01` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (1) | High | Lifecycle |
| `P-ARC-02` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (3) | High | Accuracy |
| `P-ARC-02` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (3) | High | Accuracy Communication |
| `P-ARC-03` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Robustness of AI system |
| `P-ARC-03` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Robustness of operating environment |
| `P-ARC-04` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Feedback loops |
| `P-ARC-05` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (5) | High | Cybersecurity |
| `P-QMS-01` | `P-QMS` | Quality Management System | Article 17(1) | High | QMS - usage |
| `P-QMS-01` | `P-QMS` | Quality Management System | Article 17(1) | High | QMS - Documentation |
| `P-QMS-01` | `P-QMS` | Quality Management System | Article 17(1) | High | QMS - regular update |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - Before market placement |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - before putting into service |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - after a substantial modification where required |
| `P-DOC-01` | `P-DOC` | EU Declaration of Conformity | Article 47 | High | Issue the EU declaration of conformity |
| `P-CE-01` | `P-CE` | CE Marking | Article 48 | High | Affix the CE marking |
| `P-REG-01` | `P-REG` | Registration in EU Database | Article 49 (1) | High | Register Annex III high-risk (≠ critical infrastructure use case) |
| `P-REG-02` | `P-REG` | Registration in EU Database | Article 49 (2) | All | Register Art. 6(3) declassified ("not high-risk") |
| `P-REG-03` | `P-REG` | Registration in EU Database | Article 49 (5) | High | Register Annex III No. 2 (critical infrastructure use case) |
| `P-CAI-01` | `P-CAI` | Corrective Actions and Duty to Inform | Article 20(1) and (2) | High | Corrective actions and duty of information |
| `P-PMM-01` | `P-PMM` | Post-Market Monitoring | Article 72(1) | High | Post-market monitoring system - Establishment |
| `P-PMM-01` | `P-PMM` | Post-Market Monitoring | Article 72(1) | High | Post-market monitoring system - Documentation |
| `P-PMM-02` | `P-PMM` | Post-Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Collection |
| `P-PMM-02` | `P-PMM` | Post-Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Documentation |
| `P-PMM-02` | `P-PMM` | Post-Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Analysis |
| `P-PMM-03` | `P-PMM` | Post-Market Monitoring | Article 72(3) | High | Post-market monitoring documentation |
| `P-ACC-01` | `P-ACC` | Accessibility | Article 26 (l) | High | Accessibility |
| `P-INC-01` | `P-INC` | Reporting of Serious Incidents | Article 73 | High | Reporting of serious incidents |
| `P-LIM-01` | `P-LIM` | Transparency Obligations — Provider | Art. 50 (1) | Limited | Direct Interaction |
| `P-LIM-02` | `P-LIM` | Transparency Obligations — Provider | Art. 50 (2) | Limited | Generative AI |

#### Deployer obligations

| Requirement ID | Cluster ID | Obligation | AI Act basis | Risk | Requirement title |
|---|---|---|---|---|---|
| `D-RM-01` | `D-RM` | Risk Management | Article 26 AI Act | High | Deployer's risk management |
| `D-RM-02` | `D-RM` | Risk Management | Article 26 AI Act | High | Deployer's risk management - Risk Framework |
| `D-TOM-01` | `D-TOM` | Technical and Organisational Measures | Article 26(1) AI Act | High | Technical and organisational measures |
| `D-HO-01` | `D-HO` | Human Oversight | Article 26(2) AI Act, Recital 91 | High | Delegation of human oversight |
| `D-ID-01` | `D-ID` | Input Data | Article 26(4) AI Act | High | Input data corresponds to intended purpose |
| `D-ID-02` | `D-ID` | Input Data | Article 26(4) AI Act | High | Sufficiently representative input data |
| `D-OMI-01` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act, Article 72 | High | Operational monitoring - usage |
| `D-OMI-01` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act, Article 72 | High | Operational monitoring - post market monitoring plan |
| `D-OMI-03` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Suspension of use |
| `D-OMI-04` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Informing the provider about risks |
| `D-OMI-05` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Reporting serious incidents |
| `D-IE-01` | `D-IE` | Duty to Inform Employees | Article 26(7) AI Act | High | Duty to inform employees |
| `D-FIO-01` | `D-FIO` | Further Information Obligations | Article 26 AI Act | High | Further information obligations |
| `D-RL-01` | `D-RL` | Retention of Logs | Article 26(6) AI Act | High | Retention of logs |
| `D-DPIA-01` | `D-DPIA` | Data Protection Impact Assessment | Article 26(11) AI Act | High | Data protection impact assessment |
| `D-FRIA-01` | `D-FRIA` | Fundamental Rights Impact Assessment | Article 27 AI Act | High | Fundamental rights impact assessment |
| `D-FRIA-02` | `D-FRIA` | Fundamental Rights Impact Assessment | Article 27(3) AI Act | High | Report FRIA results to the authority |
| `D-REG-01` | `D-REG` | Registration in EU Database | Article 49 (3) | High | Register Annex III high-risk (≠ critical infrastructure use case) |
| `D-REG-02` | `D-REG` | Registration in EU Database | Article 49 (5) | High | Register Annex III No. 2 (critical infrastructure use case) |
| `D-LIM-01` | `D-LIM` | Transparency Obligations — Deployer | Article 50 (3) | Limited | Emotion Recognition or Biometric Categorisation System |
| `D-LIM-01` | `D-LIM` | Transparency Obligations — Deployer | Article 50 (3) | Limited | Emotion Recognition |
| `D-LIM-02` | `D-LIM` | Transparency Obligations — Deployer | Art. 50 (4) subpara. 1 | Limited | Deepfake |
| `D-LIM-03` | `D-LIM` | Transparency Obligations — Deployer | Art. 50 (4) subpara. 2 | Limited | Text intended for publication |

---

## 10. Known Limitations

| Limitation | Detail |
|---|---|
| **Multi-replica document-indexing-worker** | The current single-replica design uses a simple `FOR UPDATE SKIP LOCKED` queue. A multi-replica setup would require a heartbeat/lease mechanism to handle crashed workers safely. |

---

## 11. Glossary

| Term | Definition |
|---|---|
| **EU AI Act** | Regulation (EU) 2024/1689 — the EU legal framework classifying AI systems by risk level |
| **Annex III** | Annex to the EU AI Act listing 9 high-risk AI use cases (e.g. biometric ID, critical infrastructure, employment) |
| **Art. 5** | EU AI Act article listing prohibited AI practices (e.g. social scoring, real-time biometric surveillance) |
| **Art. 50** | EU AI Act article requiring transparency disclosures for chatbots and synthetic content generators |
| **Assessment** | A formal evaluation of an AI system against an EU AI Act framework; has a lifecycle from draft through approval |
| **Audit event** | An immutable log record of a significant platform action, stored in ClickHouse |
| **Business Owner** | The person responsible for a business domain who registers and owns an AI system |
| **Cascade** | Automatic propagation of an approval upward through requirements → obligations → assessment score → compliance |
| **Classifier** | The deterministic Python function (`classifier.py`) that assigns an EU AI Act tier from input flags |
| **Cluster ID** | Stable identifier for an obligation group, e.g. `P-RM` (Provider — Risk Management) |
| **CO** | Compliance Officer — the role that reviews and approves assessments |
| **cognee** | Open-source graph-based knowledge engine used by cognee-eval to store and query the EU AI Act as a structured graph |
| **Compliance Advisor** | The grounded EU AI Act chatbot embedded in the assessment UI; backed by cognee-eval (Act Q&A) and document-indexing (RAG) |
| **Compliance score** | A float (0–100) on `ai_systems.compliance`, auto-recalculated whenever evidence is approved or rejected |
| **Document chunk** | A passage extracted from an indexed document, stored with a pgvector embedding for similarity search |
| **Evidence** | A file (PDF, DOCX, etc.) uploaded to prove fulfilment of a requirement; versioned and stored in MinIO |
| **Framework** | A reference compliance standard (e.g. EU AI Act) under which assessments are conducted |
| **GPAI** | General Purpose AI model — an AI model trained on a broad range of data for general use |
| **Helm** | Kubernetes package manager used to deploy the platform |
| **Kind** | Kubernetes in Docker — the local development cluster tool |
| **Langfuse** | Open-source LLM observability platform used for tracing Compliance Advisor turns and running benchmark evaluations |
| **LLM** | Large Language Model — used for AI-assisted registration and assessment prefill |
| **Luigi** | The micro-frontend orchestration framework rendering the shell and MFE bundles |
| **MFE** | Micro-Frontend — an independently built React SPA loaded into the Luigi shell |
| **MinIO** | S3-compatible object storage used for evidence files, documents, and branding assets |
| **MVP-off** | A feature implemented but disabled in the current deployment via config toggles |
| **Obligation** | A specific EU AI Act compliance requirement assigned to a system (e.g. "Establish a risk management system") |
| **OCM** | Open Component Model — the packaging format used to deploy the platform to Gardener |
| **oauth2-proxy** | Reverse-proxy that enforces OIDC authentication at the cluster edge; all browser traffic passes through it before reaching any backend |
| **OpenFGA** | Open Fine-Grained Authorisation — the RBAC engine used for all permission checks |
| **org_role** | The EU AI Act organisational role of the entity using the system: `pending` (pre-classification default), `provider`, `deployer`, `both`, `importer`, `distributor`, `authorised_representative` |
| **pgvector** | PostgreSQL extension providing vector similarity search, used for document chunk embeddings (384-dim) |
| **Prefill** | Automatic population of assessment answers using the LLM questionnaire pipeline |
| **Requirement** | A specific, verifiable step within an obligation (e.g. `P-RM-01 "Document risk management procedures"`) |
| **RRF** | Reciprocal Rank Fusion — the fusion algorithm combining dense (pgvector) and FTS retrieval results for hybrid document search |
| **Systemic risk** | A GPAI model with training compute ≥ 10²⁵ FLOPs, triggering enhanced obligations under the EU AI Act |
| **Thalamus** | The platform's default OpenAI-compatible LLM inference backend; also used for embeddings (`THALAMUS_EMBEDDING_MODEL`) |
| **Tier** | The EU AI Act risk classification assigned to an AI system: `prohibited`, `gpai-systemic`, `gpai-standard`, `high`, `transparency`, `minimal_no`, `pending` |
| **Waterfall** | The sequential classifier logic: each tier is checked from highest risk down; classification stops at the first match |
| **Workflow status** | The lifecycle state of an AI system: draft, business_pending, technical_pending, pending_review, info_requested, approved, rejected, returned |
