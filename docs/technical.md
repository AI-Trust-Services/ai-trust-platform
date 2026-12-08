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

| Requirement ID | Cluster ID | Obligation | AI Act basis | Risk | Requirement title | Description |
|---|---|---|---|---|---|---|
| `P-RM-01` | `P-RM` | Establish Risk Management System | Article 9 (1)(2); Recital 65, 66 | High | Establish and maintain the risk management system | Establish and maintain a risk management system for the AI system, including regular review and updating to maintain its effectiveness and relevance over time. |
| `P-RM-02` | `P-RM` | Establish Risk Management System | Article 9 (2)(a), (b); Recital 65, 66 | High | Identify and assess known and foreseeable risks | Identify and assess all known and foreseeable risks arising from the use or potential misuse of the AI system, particularly with regard to impacts on health, safety, and fundamental rights. |
| `P-RM-03` | `P-RM` | Establish Risk Management System | Article 9 (2)(c); Recital 65, 66 | High | Analyse additional risks during operation | Analyse additional risks that may emerge during operation, incorporating insights from market surveillance and automated event logging. |
| `P-RM-04` | `P-RM` | Establish Risk Management System | Article 9 (2)(d); Recital 65, 66 | High | Implement risk mitigation measures | Integrate appropriate risk mitigation measures during the design and development phase to reduce identified hazards to an acceptable residual risk level. |
| `P-RM-05` | `P-RM` | Establish Risk Management System | Article 9 (6), (7), (8); Recital 65, 66 | High | Test the effectiveness of risk controls | Conduct systematic testing to ensure that the implemented risk management measures effectively address the identified risks. |
| `P-RM-06` | `P-RM` | Establish Risk Management System | Article 72 (2); Article 9 (2); Recital 65, 66 | High | Communicate risk management | Promote continuous information exchange between provider and users regarding risk-related aspects throughout the entire lifecycle of the AI system. |
| `P-RM-07` | `P-RM` | Establish Risk Management System | Art. 11, Annex IV | High | Document risk management | Ensure comprehensive documentation of the risk management system within the technical documentation and the quality management system, making it traceable and verifiable. |
| `P-DG-01` | `P-DG` | Data Governance | Art. 10 (2) (a)-(e), (h), Recital 67-70, 122 | High | Data Management Practices | Implement data management practices for training, validation and testing datasets that are appropriate to the intended purpose of the high-risk AI system. |
| `P-DG-02` | `P-DG` | Data Governance | Art. 10 (2)(f), (g) | High | Bias and Discrimination | Identify, prevent and mitigate potential biases in the data sets that could affect the health and safety of individuals or lead to discrimination prohibited under Union law. |
| `P-DG-03` | `P-DG` | Data Governance | Art. 10 (3) | High | Relevance of Datasets | Ensure that training, validation and testing datasets are relevant in view of the intended purpose of the high-risk AI system. |
| `P-DG-04` | `P-DG` | Data Governance | Art. 10 (3) | High | Sufficient Representativeness of Datasets | Ensure that training, validation and testing datasets are sufficiently representative in view of the intended purpose of the high-risk AI system. |
| `P-DG-05` | `P-DG` | Data Governance | Art. 10 (3) | High | Best Possible Freedom from Errors and Completeness | Ensure that training, validation and testing datasets are, to the best extent possible, free of errors and complete in view of the intended purpose of the high-risk AI system. |
| `P-DG-06` | `P-DG` | Data Governance | Art. 10 (3) | High | Appropriate Statistical Properties | Ensure that training, validation and testing datasets have the appropriate statistical properties, including, where applicable, in relation to the persons or groups of persons on whom the high-risk AI system is intended to be used. |
| `P-DG-07` | `P-DG` | Data Governance | Art. 10 (4) | High | Context-Specific Fitness of Data | Ensure that datasets take into account, to the extent required by the intended purpose, the characteristics or elements that are particular to the specific geographical, contextual, behavioural or functional setting within which the high-risk AI system is intended to be used. |
| `P-DG-08` | `P-DG` | Data Governance | Art. 10 (5) | High | Processing of Special Categories of Personal Data for Bias Detection and Correction | Process special categories of personal data for the purpose of ensuring bias detection and correction only where this is strictly necessary and only subject to the conditions and safeguards laid down in Article 10(5). |
| `P-TD-01` | `P-TD` | Technical Documentation | Article 11; Recital 67, 71, 173; Annex IV | High | Prepare technical documentation before placing on the market | Prepare the technical documentation prior to placing the high-risk AI system on the market or putting it into service. |
| `P-TD-02` | `P-TD` | Technical Documentation | Article 11; Recital 67, 71, 173; Annex IV | High | Maintain technical documentation | Update the documentation throughout the entire lifecycle to reflect all modifications and further developments. |
| `P-TD-03` | `P-TD` | Technical Documentation | Article 18 (1)(a) | High | Retention of Technical Documentation | Ensure that the technical documentation is retained for at least 10 years after the AI system has been placed on the market or made available. |
| `P-TD-04` | `P-TD` | Technical Documentation | Art. 11 (1) | High | Minimum Content of the Technical Documentation | Ensure that the technical documentation contains at least the elements required under Annex IV, (e.g. general system description, the relevant technical components, the development process, the monitoring and control mechanisms, and the implemented risk management approach.) |
| `P-TD-05` | `P-TD` | Technical Documentation | Article 72(3) | High | Post-market monitoring plan included in technical documentation | Base the post-market monitoring system on a post-market monitoring plan and include that plan in the technical documentation referred to in Annex IV. |
| `P-RK-01` | `P-RK` | Implement Logging and Log Retention | Articles 12 (1) | High | Implement logging | Automatic logging must be possible throughout the entire life cycle of the high-risk AI system. |
| `P-RK-02` | `P-RK` | Implement Logging and Log Retention | Articles 12 (2) | High | Use and protect logs appropriately | Ensure that logging supports risk monitoring during use, tracking of substantial modifications, market surveillance, and fulfilment of monitoring obligations by users or operators. |
| `P-RK-03` | `P-RK` | Implement Logging and Log Retention | Article 19 (1) | High | Retain logs for the required period | Retain logs for a minimum period of six months to the extent such logs are under provider’s control. |
| `P-TR-01` | `P-TR` | Provider >Deployer Information Sharing | Article 13 (1) | High | Transparency and Comprehensibility | The high-risk AI system must be designed and developed in such a way that its operation sufficiently transparent to enable deployers to interpret a system’s output and use it appropriately. |
| `P-TR-02` | `P-TR` | Provider >Deployer Information Sharing | Article 13 (2) | High | Provide instructions for use | Provide users with Instructions for Use that include concise, complete, correct and clear information that is relevant, accessible and comprehensible to deployers.  They shall contain at least:•	the identity and contact details of the provider and, where applicable, its authorized representative; •	the characteristics, capabilities and performance limitations of the high-risk AI system, including: o	its intended purpose; o	its expected accuracy, robustness and cybersecurity, including relevant metrics and any  known or foreseeable factors that may affect them; o	any known or foreseeable circumstances of intended use or reasonably foreseeable misuse that may create risks to health, safety or fundamental rights; o	where applicable, its technical capabilities to provide information relevant for explaining its output; o	where appropriate, its performance in relation to specific persons or groups of persons; o	where appropriate, input data specifications or other relevant information on the training, validation and testing datasets used; o	where applicable, information enabling deployers to interpret and use the system’s output appropriately; •	any changes to the system and its performance predetermined by the provider at the time of the initial conformity assessment; •	the human oversight measures referred to in Article 14, including technical measures supporting deployers in interpreting outputs; •	the computational and hardware resources required, the expected lifetime of the system, and any necessary maintenance, care and update measures, including their frequency; •	where relevant, a description of the mechanisms enabling deployers to collect, store and interpret logs in accordance with Article 12 |
| `P-HO-01` | `P-HO` | Human Oversight | Article 14 (3)(a) | High | Integrate human oversight safeguards | Identify and build appropriate human oversight measures into the high-risk AI system |
| `P-HO-02` | `P-HO` | Human Oversight | Article 14 (3)(b) | High | Define and document oversight measures | Identify and document appropriate human oversight measures that are to be implemented by the deployer. |
| `P-HO-03` | `P-HO` | Human Oversight | Article 14 (4)(a) | High | Enable effective human supervision | Ensure that the oversight person understands the system, is able to monitor its operation, and can detect anomalies. |
| `P-HO-04` | `P-HO` | Human Oversight | Article 14 (4)(b),(c) | High | Automation Bias | Raise awareness of automation bias and ensure that outputs of the system are interpreted correctly. |
| `P-HO-05` | `P-HO` | Human Oversight | Article 14 (4)(d) | High | Interruption and override | Empower the oversight person to interrupt or override the system when necessary. |
| `P-HO-06` | `P-HO` | Human Oversight | Article 14 (4)(e) | High | Stop Function | Provide a mechanism for intervention, such as a stop function. |
| `P-HO-07` | `P-HO` | Human Oversight | Article 14; Recital 73 | High | Effective Human Control | Ensure that these safeguards cannot be overridden by the AI system itself and are responsive to human input. |
| `P-ARC-01` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (1) | High | Lifecycle | Ensure accuracy, robustness and cybersecurity throughout the lifecycle. |
| `P-ARC-02` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (3) | High | Accuracy | Ensure appropriate and context-specific accuracy of the AI system throughout its entire lifecycle and clearly communicate its accuracy and relevant performance metrics in the instructions for use. |
| `P-ARC-02` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (3) | High | Accuracy Communication | clearly communicate accuracy of the AI system and relevant performance metrics in the instructions for use. |
| `P-ARC-03` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Robustness of AI system | Implement measures to ensure robustness against errors, faults and inconsistencies, both within the system and its operating environment. |
| `P-ARC-03` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Robustness of operating environment | Implement measures to ensure robustness against errors, faults and inconsistencies, both within the system and its operating environment. |
| `P-ARC-04` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (4) | High | Feedback loops | Mitigate the risk of possibly biased outputs influencing input for future operations (feedback loops) in systems that continue to learn after deployment. |
| `P-ARC-05` | `P-AR` | Accuracy, Robustness and Cybersecurity | Article 15 (5) | High | Cybersecurity | Protect the system against manipulation by unauthorised third parties, and implement targeted cybersecurity measures to defend against AI-specific threats such as data poisoning, adversarial examples, and confidentiality attacks. |
| `P-QMS-01` | `P-QMS` | QMS | Article 17(1) | High | QMS - usage | Providers of high-risk AI systems must introduce a quality management system. |
| `P-QMS-01` | `P-QMS` | QMS | Article 17(1) | High | QMS - Documentation | Providers of high-risk AI systems must document a quality management system. |
| `P-QMS-01` | `P-QMS` | QMS | Article 17(1) | High | QMS - regular update | Providers of high-risk AI systems must regularly update a quality management system. |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - Before market placement | Carry out the applicable conformity assessment procedure for the high-risk AI system before placing it on the market. |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - before  putting into service | Carry out the applicable conformity assessment procedure for the high-risk AI system before putting it into service. |
| `P-CA-01` | `P-CA` | Conformity Assessment | Article 43 | High | Conformity Assessment - after a substantial modification where required | Carry out the applicable conformity assessment procedure for the high-risk AI system , where required, after a substantial modification. |
| `P-DOC-01` | `P-DOC` | Conformity Assessment | Article 47 | High | Issue the EU declaration of conformity | Draw up, keep available, and maintain an up-to-date EU declaration of conformity for each high-risk AI system in accordance with Article 47. |
| `P-CE-01` | `P-CE` | Conformity Assessment | Article 48 | High | Affix the CE marking | Affix the digital CE marking visibly, legibly, and permanently to the high-risk AI system. |
| `P-REG-01` | `P-REG` | Registration in EU Database | Article 49 (1) | High | Register Annex III high-risk (≠ critical infrastructure use case) | Register the provider and the high-risk AI system in the EU database referred to in Article 71 before placing on the market or putting into service any high-risk AI system listed in Annex III, except for systems referred to in point 2 of Annex III (critical infrastructure). |
| `P-REG-02` | `P-REG` | Registration in EU Database | Article 49 (2) | All | Register Art. 6(3) declassified (“not high-risk”) | Register the provider and the AI system in the EU database referred to in Article 71 before placing on the market or putting into service any AI system that the provider has concluded is not high-risk pursuant to Article 6(3). |
| `P-REG-03` | `P-REG` | Registration in EU Database | Article 49 (5) | High | Register Annex III No. 2 (critical infrastructure use case) | Register high-risk AI systems referred to in point 2 of Annex III (critical infrastructure) at national level instead of in the EU database. |
| `P-LIM-01` | `P-LIM` | Registration in EU Database | Art. 50 (1) | Limited | Direct Interaction | Providers of AI systems intended for direct interaction with natural persons shall ensure that such systems are designed and developed in a way that the individuals concerned are informed that they are interacting with an AI system, unless this is obvious from the context. |
| `P-LIM-02` | `P-LIM` | Registration in EU Database | Art. 50 (2) | Limited | Generative AI | Ensure that synthetic audio, image, video or text content generated or significantly manipulated by the AI system is machine-readable and clearly identifiable as artificially generated or manipulated, using solutions that are, where technically feasible, effective, interoperable, robust and reliable, unless the system merely assists with standard processing or does not substantially alter the input data or its meaning. |
| `P-CAI-01` | `P-CAI` | Registration in EU Database | Article 20(1) and (2) | High | Corrective actions and duty of information | Immediately carry out an investigation into the causes of nonconformity of a high risk system with the EU AI Act and, in accordance with the applicable conditions, inform the national competent authority where the organization, acting as a provider, is aware that the high-risk AI system poses a risk within the meaning of Article 79(1). |
| `P-PMM-01` | `P-PMM` | Post Market Monitoring | Article 72(1) | High | Post-market monitoring system - Establishment | Establish a post-market monitoring system. |
| `P-PMM-01` | `P-PMM` | Post Market Monitoring | Article 72(1) | High | Post-market monitoring system - Documentation | Document a post-market monitoring system. |
| `P-PMM-02` | `P-PMM` | Post Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Collection | Actively and systematically collect relevant post-market data on the performance of high-risk AI systems throughout their lifetime in order to assess their continuous compliance with the requirements set out in Chapter III, Section 2, including, where relevant, their interaction with other AI systems. |
| `P-PMM-02` | `P-PMM` | Post Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Documentation | Actively and systematically document  relevant post-market data on the performance of high-risk AI systems throughout their lifetime in order to assess their continuous compliance with the requirements set out in Chapter III, Section 2, including, where relevant, their interaction with other AI systems. |
| `P-PMM-02` | `P-PMM` | Post Market Monitoring | Article 72(2) | High | Data Collection Requirements of the PMM - Analysis | Actively and systematically  analyse relevant post-market data on the performance of high-risk AI systems throughout their lifetime in order to assess their continuous compliance with the requirements set out in Chapter III, Section 2, including, where relevant, their interaction with other AI systems. |
| `P-PMM-03` | `P-PMM` | Post Market Monitoring | Article 72(3) | High | Post-market monitoring documentation | Base the post-market monitoring system on a post-market monitoring plan. |
| `P-ACC-01` | `P-ACC` | Post Market Monitoring | Article 26 (l) | High | Accessibility | Ensure that the high-risk AI system complies with accessibility requirements in accordance with Directives (EU) 2016/2102 and (EU) 2019/882. |
| `P-INC-01` | `P-INC` | Post Market Monitoring | Article 73 | High | Reporting of serious incidents | Report any serious incident to the market surveillance authorities of the Member States where that incident occurred. |

#### Deployer obligations

| Requirement ID | Cluster ID | Obligation | AI Act basis | Risk | Requirement title | Description |
|---|---|---|---|---|---|---|
| `D-RM-01` | `D-RM` | Post Market Monitoring | Article 26 AI Act | High | Deployer's risk management | Carry out risk management activities for the high-risk AI system in accordance with the deployer obligations under Article 26 and the organization’s Risk Framework. |
| `D-RM-02` | `D-RM` | Post Market Monitoring | Article 26 AI Act | High | Deployer's risk management - Risk Framework | Carry out risk management activities for the high-risk AI system in accordance with the deployer obligations under Article 26 and the organization’s Risk Framework. |
| `D-TOM-01` | `D-TOM` | Post Market Monitoring | Article 26(1) AI Act | High | Technical and organisational measures | Deployers of high-risk AI systems must implement appropriate technical and organisational measures to ensure the systems are used strictly in accordance with their instructions for use. |
| `D-HO-01` | `D-HO` | Human Oversight | Article 26(2) AI Act, Recital 91 | High | Delegation of human oversight | Assign human oversight to persons who have the necessary competence, training and authority, as well as the necessary support. |
| `D-ID-01` | `D-ID` | Obligations regarding Input Data | Article 26(4) AI Act | High | Input data corresponds to intended purpose | The input data must correspond to the intended purpose. |
| `D-ID-02` | `D-ID` | Obligations regarding Input Data | Article 26(4) AI Act | High | Sufficiently representative input data | The input data must be sufficiently representative. |
| `D-OMI-01` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act, Article 72 | High | Operational monitoring - usage | Monitor the operation on the basis of the instructions for use and, where relevant, inform providers in accordance with Provider's Post-Market Monitoring Plan. |
| `D-OMI-01` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act, Article 72 | High | Operational monitoring - post market monitoring plan | Monitor the operation on the basis of the instructions for use and, where relevant, inform providers in accordance with Provider's Post-Market Monitoring Plan. |
| `D-OMI-03` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Suspension of use | Suspend the use of the high-risk AI system without undue delay |
| `D-OMI-04` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Informing the provider about risks | Inform the provider or distributor, as well as the relevant market surveillance authority, where there is reason to consider that the system, when used in accordance with the instructions, may present a risk within the meaning of Article 79(1). |
| `D-OMI-05` | `D-OMI` | Operational Monitoring | Article 26(5) AI Act | High | Reporting serious incidents | Inform the provider without delay, and subsequently the importer or distributor and the relevant market surveillance authorities, where a serious incident has been identified. |
| `D-IE-01` | `D-IE` | Operational Monitoring | Article 26(7) AI Act | High | Duty to inform employees | Employees must be informed about the deployment of the AI system. |
| `D-FIO-01` | `D-FIO` | Operational Monitoring | Template text provided by user; linked by user to Article 26 AI Act | High | Further information obligations | If the AI system makes or supports decisions affecting natural persons, those individuals must be informed. |
| `D-RL-01` | `D-RL` | Operational Monitoring | Article 26(6) AI Act | High | Retention of logs | Retain logs automatically generated by the high-risk AI system, to the extent they are under the deployer’s control, for an appropriate period and at least six months. |
| `D-DPIA-01` | `D-DPIA` | DPIA | Article 26(11) AI Act | High | Data protection impact assessment | A data protection impact assessment must be carried out. |
| `D-FRIA-01` | `D-FRIA` | FRIA | Article 27 AI Act | High | Fundamental rights impact assessment | A fundamental rights impact assessment must be carried out. |
| `D-FRIA-02` | `D-FRIA` | FRIA | Article 27(3) AI Act | High | Report FRIA results to the authority | The results of the fundamental rights impact assessment must be reported to the competent market surveillance authority. |
| `D-REG-01` | `D-REG` | FRIA | Article 49 (3) | High | Register Annex III high-risk (≠  critical infrastructure use case) | Where the organization acts as a deployer that is a public authority, a Union institution, body, office or agency, or a person acting on its behalf, register itself, select the system and register the use of any high-risk AI system listed in Annex III in the EU database referred to in Article 71 before putting it into service or using it, except for systems referred to in point 2 of Annex III (critical infrastructure). |
| `D-REG-02` | `D-REG` | FRIA | Article 49 (5) | High | Register Annex III No. 2 (critical infrastructure use case) | Register high-risk AI systems referred to in point 2 of Annex III (critical infrastructure) at national level instead of in the EU database. |
| `D-LIM-01` | `D-LIM` | FRIA | Article 50 (3) | Limited | Emotion Recognition or Biometric Categorisation System | Inform affected natural persons about the operation of the emotion recognition or biometric categorisation system. |
| `D-LIM-01` | `D-LIM` | FRIA | Article 50 (3) | Limited | Emotion Recognition | Process personal data in accordance with the applicable EU data protection legislation where the organization deploys such a system. |
| `D-LIM-02` | `D-LIM` | FRIA | Art. 50 (4) subpara. 1 | Limited | Deepfake | Disclose that content constituting a deepfake has been artificially generated or manipulated where the organization deploys an AI system that generates or manipulates image, audio, text or video content. |
| `D-LIM-03` | `D-LIM` | FRIA | Art. 50 (4) subpara. 2 | Limited | Text intended for publication | Disclose that text intended for publication to inform the public on matters of public interest has been artificially generated or manipulated where the organization deploys an AI system that generates or manipulates such text. |


### 9.9 Obligation reference — key requirements per cluster

Each obligation cluster is broken down into individual, verifiable requirements. The tables below provide an overview of the main requirements per cluster based on the AI Act Requirements ID Structure v3.1. This list is not exhaustive and may not reflect all edge cases or national implementations.

#### Provider obligations

##### `P-RM` — Establish Risk Management System

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-RM-01` | Article 9 (1)(2); Recital 65, 66 | Establish and maintain the risk management system | Establish and maintain a risk management system for the AI system, including regular review and updating to maintain its effectiveness and relevance over time. |
| `P-RM-02` | Article 9 (2)(a), (b); Recital 65, 66 | Identify and assess known and foreseeable risks | Identify and assess all known and foreseeable risks arising from the use or potential misuse of the AI system, particularly with regard to impacts on health, safety, and fundamental rights. |
| `P-RM-03` | Article 9 (2)(c); Recital 65, 66 | Analyse additional risks during operation | Analyse additional risks that may emerge during operation, incorporating insights from market surveillance and automated event logging. |
| `P-RM-04` | Article 9 (2)(d); Recital 65, 66 | Implement risk mitigation measures | Integrate appropriate risk mitigation measures during the design and development phase to reduce identified hazards to an acceptable residual risk level. |
| `P-RM-05` | Article 9 (6), (7), (8); Recital 65, 66 | Test the effectiveness of risk controls | Conduct systematic testing to ensure that the implemented risk management measures effectively address the identified risks. |
| `P-RM-06` | Article 72 (2); Article 9 (2); Recital 65, 66 | Communicate risk management | Promote continuous information exchange between provider and users regarding risk-related aspects throughout the entire lifecycle of the AI system. |
| `P-RM-07` | Art. 11, Annex IV | Document risk management | Ensure comprehensive documentation of the risk management system within the technical documentation and the quality management system, making it traceable and verifiable. |

##### `P-DG` — Data Governance

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-DG-01` | Art. 10 (2)(a)-(e), (h); Recital 67-70, 122 | Data Management Practices | Implement data management practices for training, validation and testing datasets that are appropriate to the intended purpose of the high-risk AI system. |
| `P-DG-02` | Art. 10 (2)(f), (g) | Bias and Discrimination | Identify, prevent and mitigate potential biases in the data sets that could affect the health and safety of individuals or lead to discrimination prohibited under Union law. |
| `P-DG-03` | Art. 10 (3) | Relevance of Datasets | Ensure that training, validation and testing datasets are relevant in view of the intended purpose of the high-risk AI system. |
| `P-DG-04` | Art. 10 (3) | Sufficient Representativeness of Datasets | Ensure that training, validation and testing datasets are sufficiently representative in view of the intended purpose of the high-risk AI system. |
| `P-DG-05` | Art. 10 (3) | Best Possible Freedom from Errors and Completeness | Ensure that training, validation and testing datasets are, to the best extent possible, free of errors and complete in view of the intended purpose of the high-risk AI system. |
| `P-DG-06` | Art. 10 (3) | Appropriate Statistical Properties | Ensure that training, validation and testing datasets have the appropriate statistical properties, including, where applicable, in relation to the persons or groups of persons on whom the high-risk AI system is intended to be used. |
| `P-DG-07` | Art. 10 (4) | Context-Specific Fitness of Data | Ensure that datasets take into account, to the extent required by the intended purpose, the characteristics or elements that are particular to the specific geographical, contextual, behavioural or functional setting within which the high-risk AI system is intended to be used. |
| `P-DG-08` | Art. 10 (5) | Processing of Special Categories of Personal Data for Bias Detection and Correction | Process special categories of personal data for the purpose of ensuring bias detection and correction only where this is strictly necessary and only subject to the conditions and safeguards laid down in Article 10(5). |

##### `P-TD` — Technical Documentation

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-TD-01` | Article 11; Recital 67, 71, 173; Annex IV | Prepare technical documentation before placing on the market | Prepare the technical documentation prior to placing the high-risk AI system on the market or putting it into service. |
| `P-TD-02` | Article 11; Recital 67, 71, 173; Annex IV | Maintain technical documentation | Update the documentation throughout the entire lifecycle to reflect all modifications and further developments. |
| `P-TD-03` | Article 18 (1)(a) | Retention of Technical Documentation | Ensure that the technical documentation is retained for at least 10 years after the AI system has been placed on the market or made available. |
| `P-TD-04` | Art. 11 (1) | Minimum Content of the Technical Documentation | Ensure that the technical documentation contains at least the elements required under Annex IV (e.g. general system description, the relevant technical components, the development process, the monitoring and control mechanisms, and the implemented risk management approach). |
| `P-TD-05` | Article 72(3) | Post-market monitoring plan included in technical documentation | Base the post-market monitoring system on a post-market monitoring plan and include that plan in the technical documentation referred to in Annex IV. |

##### `P-RK` — Logging and Log Retention

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-RK-01` | Article 12 (1) | Implement logging | Automatic logging must be possible throughout the entire life cycle of the high-risk AI system. |
| `P-RK-02` | Article 12 (2) | Use and protect logs appropriately | Ensure that logging supports risk monitoring during use, tracking of substantial modifications, market surveillance, and fulfilment of monitoring obligations by users or operators. |
| `P-RK-03` | Article 19 (1) | Retain logs for the required period | Retain logs for a minimum period of six months to the extent such logs are under the provider's control. |

##### `P-TR` — Provider → Deployer Information Sharing

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-TR-01` | Article 13 (1) | Transparency and Comprehensibility | The high-risk AI system must be designed and developed in such a way that its operation is sufficiently transparent to enable deployers to interpret a system's output and use it appropriately. |
| `P-TR-02` | Article 13 (2) | Provide instructions for use | Provide deployers with Instructions for Use that include concise, complete, correct and clear information relevant, accessible and comprehensible to deployers, covering at minimum: provider identity and contact details; system capabilities, limitations, accuracy, robustness and cybersecurity metrics; known risks from intended use or misuse; human oversight measures; computational and hardware requirements; expected lifetime and maintenance; and log collection mechanisms per Article 12. |

##### `P-HO` — Human Oversight

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-HO-01` | Article 14 (3)(a) | Integrate human oversight safeguards | Identify and build appropriate human oversight measures into the high-risk AI system. |
| `P-HO-02` | Article 14 (3)(b) | Define and document oversight measures | Identify and document appropriate human oversight measures that are to be implemented by the deployer. |
| `P-HO-03` | Article 14 (4)(a) | Enable effective human supervision | Ensure that the oversight person understands the system, is able to monitor its operation, and can detect anomalies. |
| `P-HO-04` | Article 14 (4)(b),(c) | Automation Bias | Raise awareness of automation bias and ensure that outputs of the system are interpreted correctly. |
| `P-HO-05` | Article 14 (4)(d) | Interruption and override | Empower the oversight person to interrupt or override the system when necessary. |
| `P-HO-06` | Article 14 (4)(e) | Stop Function | Provide a mechanism for intervention, such as a stop function. |
| `P-HO-07` | Article 14; Recital 73 | Effective Human Control | Ensure that these safeguards cannot be overridden by the AI system itself and are responsive to human input. |

##### `P-AR` — Accuracy, Robustness and Cybersecurity

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-ARC-01` | Article 15 (1) | Lifecycle | Ensure accuracy, robustness and cybersecurity throughout the lifecycle. |
| `P-ARC-02` | Article 15 (3) | Accuracy | Ensure appropriate and context-specific accuracy throughout the entire lifecycle and clearly communicate accuracy and relevant performance metrics in the instructions for use. |
| `P-ARC-03` | Article 15 (4) | Robustness | Implement measures to ensure robustness against errors, faults and inconsistencies, both within the system and its operating environment. |
| `P-ARC-04` | Article 15 (4) | Feedback loops | Mitigate the risk of possibly biased outputs influencing input for future operations (feedback loops) in systems that continue to learn after deployment. |
| `P-ARC-05` | Article 15 (5) | Cybersecurity | Protect the system against manipulation by unauthorised third parties and implement targeted cybersecurity measures to defend against AI-specific threats such as data poisoning, adversarial examples, and confidentiality attacks. |

##### `P-QMS` — Quality Management System

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-QMS-01` | Article 17(1) | Quality Management System | Providers of high-risk AI systems must introduce, document, and regularly update a quality management system. |

##### `P-CA` — Conformity Assessment

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-CA-01` | Article 43 | Conformity Assessment | Carry out the applicable conformity assessment procedure for the high-risk AI system before placing it on the market, before putting it into service, and, where required, after a substantial modification. |

##### `P-DOC` — EU Declaration of Conformity

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-DOC-01` | Article 47 | Issue the EU declaration of conformity | Draw up, keep available, and maintain an up-to-date EU declaration of conformity for each high-risk AI system in accordance with Article 47. |

##### `P-CE` — CE Marking

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-CE-01` | Article 48 | Affix the CE marking | Affix the digital CE marking visibly, legibly, and permanently to the high-risk AI system. |

##### `P-REG` — Registration in EU Database

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-REG-01` | Article 49 (1) | Register Annex III high-risk (≠ critical infrastructure) | Register the provider and the high-risk AI system in the EU database before placing on the market or putting into service any high-risk AI system listed in Annex III, except for systems under point 2 of Annex III. |
| `P-REG-02` | Article 49 (2) | Register Art. 6(3) declassified systems | Register the provider and the AI system in the EU database before placing on the market any AI system that the provider has concluded is not high-risk pursuant to Article 6(3). |
| `P-REG-03` | Article 49 (5) | Register Annex III No. 2 (critical infrastructure) | Register high-risk AI systems referred to in point 2 of Annex III at national level instead of in the EU database. |

##### `P-CAI` — Corrective Actions and Duty to Inform

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-CAI-01` | Article 20(1) and (2) | Corrective actions and duty of information | Immediately investigate causes of nonconformity and inform the national competent authority where the system poses a risk within the meaning of Article 79(1). |

##### `P-PMM` — Post-Market Monitoring

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-PMM-01` | Article 72(1) | Post-market monitoring system | Establish and document a post-market monitoring system. |
| `P-PMM-02` | Article 72(2) | Data collection, documentation and analysis | Actively and systematically collect, document and analyse relevant post-market data on system performance throughout the system's lifetime to assess continuous compliance with Chapter III, Section 2. |
| `P-PMM-03` | Article 72(3) | Post-market monitoring plan | Base the post-market monitoring system on a post-market monitoring plan included in the technical documentation. |

##### `P-ACC` — Accessibility

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-ACC-01` | Article 26(l) | Accessibility | Ensure that the high-risk AI system complies with accessibility requirements in accordance with Directives (EU) 2016/2102 and (EU) 2019/882. |

##### `P-INC` — Reporting of Serious Incidents

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-INC-01` | Article 73 | Reporting of serious incidents | Report any serious incident to the market surveillance authorities of the Member States where that incident occurred. |

##### `P-LIM` — Transparency Obligations — Provider *(Limited — applies to transparency tier)*

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `P-LIM-01` | Art. 50 (1) | Direct Interaction | Ensure that AI systems intended for direct interaction with natural persons are designed so that the individuals concerned are informed they are interacting with an AI system, unless this is obvious from the context. |
| `P-LIM-02` | Art. 50 (2) | Generative AI | Ensure that synthetic audio, image, video or text content generated or significantly manipulated by the AI system is machine-readable and clearly identifiable as artificially generated or manipulated, using technically feasible, interoperable, robust and reliable solutions. |

---

#### Deployer obligations

##### `D-RM` — Risk Management

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-RM-01` | Article 26 AI Act | Risk management | Carry out risk management activities for the high-risk AI system in accordance with the deployer obligations under Article 26 and the organisation's risk framework. |
| `D-RM-02` | Article 26 AI Act | Risk management — risk framework alignment | Ensure that risk management activities are aligned with the organisation's risk framework and documented accordingly. |

##### `D-TOM` — Technical and Organisational Measures

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-TOM-01` | Article 26(1) AI Act | Technical and organisational measures | Implement appropriate technical and organisational measures to ensure the high-risk AI system is used strictly in accordance with its instructions for use. |

##### `D-HO` — Human Oversight

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-HO-01` | Article 26(2) AI Act; Recital 91 | Delegation of human oversight | Assign human oversight to persons who have the necessary competence, training and authority, as well as the necessary support. |

##### `D-ID` — Input Data

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-ID-01` | Article 26(4) AI Act | Input data corresponds to intended purpose | The input data must correspond to the intended purpose of the high-risk AI system. |
| `D-ID-02` | Article 26(4) AI Act | Sufficiently representative input data | The input data must be sufficiently representative. |

##### `D-OMI` — Operational Monitoring

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-OMI-01` | Article 26(5) AI Act; Article 72 | Operational monitoring | Monitor the operation on the basis of the instructions for use and, where relevant, inform providers in accordance with the provider's post-market monitoring plan. |
| `D-OMI-03` | Article 26(5) AI Act | Suspension of use | Suspend the use of the high-risk AI system without undue delay where there is reason to consider it presents a risk. |
| `D-OMI-04` | Article 26(5) AI Act | Inform the provider about risks | Inform the provider or distributor and the relevant market surveillance authority where there is reason to consider that the system may present a risk within the meaning of Article 79(1). |
| `D-OMI-05` | Article 26(5) AI Act | Report serious incidents | Inform the provider without delay, and subsequently the importer or distributor and the relevant market surveillance authorities, where a serious incident has been identified. |

##### `D-IE` — Duty to Inform Employees

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-IE-01` | Article 26(7) AI Act | Duty to inform employees | Inform employees and their representatives about the deployment of the high-risk AI system before putting it into service. |

##### `D-FIO` — Further Information Obligations

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-FIO-01` | Article 26 AI Act | Further information obligations | Where the AI system makes or supports decisions affecting natural persons, those individuals must be informed. |

##### `D-RL` — Retention of Logs

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-RL-01` | Article 26(6) AI Act | Retention of logs | Retain logs automatically generated by the high-risk AI system, to the extent they are under the deployer's control, for an appropriate period and at least six months. |

##### `D-DPIA` — Data Protection Impact Assessment

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-DPIA-01` | Article 26(11) AI Act | Data protection impact assessment | Carry out a data protection impact assessment in accordance with applicable EU data protection law. |

##### `D-FRIA` — Fundamental Rights Impact Assessment

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-FRIA-01` | Article 27 AI Act | Fundamental rights impact assessment | Carry out a fundamental rights impact assessment before deploying the high-risk AI system. |
| `D-FRIA-02` | Article 27(3) AI Act | Report FRIA results to the authority | Report the results of the fundamental rights impact assessment to the competent market surveillance authority. |

##### `D-REG` — Registration in EU Database

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-REG-01` | Article 49 (3) | Register Annex III high-risk (≠ critical infrastructure) | Where acting as a deployer that is a public authority or EU institution, register and select the system in the EU database before putting it into service, except for systems under point 2 of Annex III. |
| `D-REG-02` | Article 49 (5) | Register Annex III No. 2 (critical infrastructure) | Register high-risk AI systems referred to in point 2 of Annex III at national level instead of in the EU database. |

##### `D-LIM` — Transparency Obligations — Deployer *(Limited — applies to transparency tier)*

| Requirement ID | AI Act Basis | Title | Requirement |
|---|---|---|---|
| `D-LIM-01` | Article 50 (3) | Emotion Recognition or Biometric Categorisation | Inform affected natural persons about the operation of the emotion recognition or biometric categorisation system and process personal data in accordance with applicable EU data protection law. |
| `D-LIM-02` | Art. 50 (4) subpara. 1 | Deepfake | Disclose that content constituting a deepfake has been artificially generated or manipulated where the AI system generates or manipulates image, audio, text or video content. |
| `D-LIM-03` | Art. 50 (4) subpara. 2 | Text intended for publication | Disclose that text intended for publication to inform the public on matters of public interest has been artificially generated or manipulated. |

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
