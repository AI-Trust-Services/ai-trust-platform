<p align="center">
  <img alt="AI Trust Platform logo" src="https://ai-trust-services.github.io/logo.svg" width="120"/>
</p>

<h1 align="center">AI Trust Platform</h1>

<p align="center">
  <strong>EU AI Act compliance by design.</strong><br/>
  Build trust into every AI system — from day one.
</p>

<p align="center">
  <a href="https://api.reuse.software/info/github.com/AI-Trust-Services/ai-trust-platform"><img alt="REUSE status" src="https://api.reuse.software/badge/github.com/AI-Trust-Services/ai-trust-platform"/></a>
  <img alt="License" src="https://img.shields.io/github/license/AI-Trust-Services/ai-trust-platform?style=flat-square"/>
  <img alt="Status" src="https://img.shields.io/badge/status-alpha-orange?style=flat-square"/>
</p>

---

## About this project

**AI Trust Platform** is an open-source, cloud-native governance system that helps organisations register, classify, and continuously manage their AI portfolio in full compliance with the [EU AI Act](https://eur-lex.europa.eu/legal-content/EN/TXT/?uri=CELEX:32024R1689) (Regulation (EU) 2024/1689).

> **⚠️ Alpha:** The platform is under active development and is not yet intended for production use. APIs, data models, and interfaces may change without notice.

The platform is built on two layers:

- **Governance layer** — AI system registry, deterministic EU AI Act classification, structured assessments, obligation and requirement tracking, evidence lifecycle, immutable audit trail, and compliance posture dashboards.
- **Intelligence layer** — Three LLM pipelines for assessment prefill, a grounded Compliance Advisor chatbot backed by EU AI Act graph Q&A and hybrid RAG over your own documents, and an optional GenAI observability stack.

### Why AI Trust Platform

| Property | Description |
|---|---|
| **Deterministic classification** | EU AI Act risk tier assigned by a pure-Python rule engine — no LLM influence on the final decision. Same inputs always produce the same tier. Fully auditable. |
| **LLM-assisted workflows** | Three pipelines prefill questionnaire answers, derive risk labels, and seed assessments with AI-generated answers and confidence scores — all reviewable and overridable by the owner before submission. |
| **Compliance Advisor** | An in-assessment chatbot grounded in the EU AI Act full text (graph Q&A via cognee-eval) and your system's uploaded documents (hybrid RAG). Every answer cites sources; ungrounded citations are dropped server-side. |
| **Immutable audit trail** | Instrumented actions write audit events atomically with their business transaction and archive them to ClickHouse. Registry assessment submission, issuance, and return are recorded as workflow steps separately; they are not currently archived as ClickHouse audit events. |
| **Full evidence chain** | Every compliance score is traceable from an approved evidence file → specific requirement → obligation → assessment score → system compliance. |
| **Role separation** | OpenFGA gates submission and approval permissions, and users may hold at most one role. Built-in owner roles cannot issue risk classifications, but CO and custom roles can combine write and approve permissions; single-role assignment does not by itself prevent self-approval. |
| **Bring-Your-Own-LLM** | Connect any OpenAI-compatible endpoint (Azure OpenAI, private inference server) via the Admin UI. SSRF guard rejects unsafe URLs. |
| **Multi-tenant deployment** | Single-tenant by default; schema-per-tenant multi-tenant mode requires `TENANCY_MODE=jwt`, a trusted `TENANCY_JWKS_ISSUER_BASE`, and provisioned tenant infrastructure. See [docs/tenancy-model.md](docs/tenancy-model.md) for setup and isolation details. |
| **Hybrid RAG retrieval** | Documents are chunked, embedded (multilingual-e5-small, 384-dim, pgvector), and retrieved via dense + full-text search fused with Reciprocal Rank Fusion. |
| **OpenFGA RBAC** | Flat role-based access control with fail-closed enforcement. Standard roles ship out of the box; custom roles can be created in the IAM UI. |

### Who is it for

- **AI Compliance Officers** — review and approve AI systems, assessments, and evidence with separation-of-duties enforcement and a full audit trail.
- **AI Engineers** — register AI systems, answer EU AI Act questionnaires with AI assistance, upload evidence, and track open tasks.
- **Business Owners** — own AI systems within their business domain and manage the registration and assessment lifecycle.
- **Platform Administrators** — manage users, assign roles, and configure platform settings — with no access to system or assessment data by design.

### Architecture at a glance

```
Browser
  └─ oauth2-proxy (OIDC, port 8080)
       └─ nginx shell (MFE orchestrator — React micro-frontends)
            ├─ ai-system-registry  — registration, classification, LLM pipelines, Compliance Advisor
            ├─ compliance          — assessments, obligations, requirements, evidence
            ├─ overview            — compliance posture dashboard and landing page
            ├─ audit               — immutable audit trail query UI
            ├─ users               — user management, role assignment
            ├─ admin               — SMTP, branding, LLM provider, external API
            ├─ document-indexing   — document chunking, embedding, hybrid RAG retrieval
            └─ cognee-eval         — EU AI Act graph Q&A (Kuzu graph DB)

  Infrastructure (shared by all services)
  ├─ PostgreSQL 16 + pgvector   (primary store)
  ├─ ClickHouse 24.5            (append-only audit + telemetry)
  └─ MinIO                      (evidence files, documents, branding assets)
```

See [docs/architecture.md](docs/architecture.md) for the full component map, GenAI observability data flow, and service startup order.

### MVP status

| Capability | Status |
|---|---|
| AI system registry, EU AI Act classification, AI-assisted registration | ✅ Enabled |
| Compliance assessments, obligations, requirements, evidence lifecycle | ✅ Enabled |
| LLM assessment prefill (questionnaire → classification → prefill) | ✅ Enabled |
| Compliance Advisor (grounded EU AI Act chatbot) | ✅ Enabled |
| Document indexing and hybrid RAG retrieval | ✅ Enabled |
| Immutable audit trail and audit query API | ✅ Enabled |
| IAM, custom roles, OpenFGA RBAC | ✅ Enabled |
| Platform administration (SMTP, branding, BYO-LLM) | ✅ Enabled |
| GenAI observability (monitoring, alerts, Decision Trace Analyzer) | 🔧 Implemented, config-toggle to enable |
| OTLP ingestion pipeline (otel-collector, RabbitMQ) | 🔧 Implemented, config-toggle to enable |
| AI test bed (EU AI Act classification test harness) | 🔧 Implemented, config-toggle to enable |

---

## Getting started

### Requirements

- Docker
- [kind](https://kind.sigs.k8s.io/) (Kubernetes in Docker)
- [kubectl](https://kubernetes.io/docs/tasks/tools/)
- [Helm](https://helm.sh/)

### Quick start

```bash
cp .env.example .env   # fill in credentials — defaults work for local dev
make up                # prompts for tenancy mode (default: single-tenant), then creates a kind cluster, builds images, and deploys
```

The platform is then available at **http://localhost:8080**.

See [k8s/README.md](k8s/README.md) for the full local setup guide.

### Tear down

```bash
make down   # uninstall Helm release + delete kind cluster (keeps .env)
```

### Development workflow

After `make up`, you don't need to recreate the cluster for every change:

```bash
make build && make upgrade && make rollout   # after a code change — rebuild images, redeploy, restart Deployments
make upgrade                                 # after a Helm/config-only change — no image rebuild needed
make lint                                    # format Python files in-place + run ruff lint check
```

For a code change to a backend or worker: `make build && make upgrade && make rollout`. The `make rollout` step is required because all local images share the `:local` tag — without it, Deployments keep running the old image. For a Helm/config-only change: `make upgrade` alone is enough.

---

## Documentation

| Document | Description |
|---|---|
| [docs/technical.md](docs/technical.md) | Full technical reference — data model, workflows, security, EU AI Act compliance traceability, deployment, env vars, glossary |
| [docs/architecture.md](docs/architecture.md) | Component layout, GenAI observability data flow, service startup order |
| [docs/auth-flow.md](docs/auth-flow.md) | Authentication and authorisation in detail |
| [docs/ci-cd.md](docs/ci-cd.md) | GitHub Actions workflows, Gardener deployment |
| [docs/tenancy-model.md](docs/tenancy-model.md) | Single vs. multi-tenant architecture |
| [docs/llm-pipelines.md](docs/llm-pipelines.md) | LLM questionnaire, classification, and prefill pipelines |

---

## Testing

Every backend and worker has a two-tier test structure:

| Directory | What runs | Infrastructure needed |
|---|---|---|
| `tests/unit/` | Pure Python — mocked I/O, no DB | None |
| `tests/e2e/` | Full stack via ASGITransport | Postgres (and ClickHouse where applicable) |

```bash
cd <component>        # e.g. cd compliance/backend
make setup            # first time only — creates .venv, installs deps
make test-unit        # unit tests only, no Docker needed
make test-e2e         # e2e tests, requires Postgres
make test             # all tests
```

Integration tests (cross-service, requires a live platform):

```bash
make test-int         # kind cluster, namespace ai-trust
```

See [docs/tests.md](docs/tests.md) for the full test strategy and conftest patterns.

---

## Support, Feedback, Contributing

This project is open to feature requests, bug reports, and contributions via [GitHub issues](https://github.com/AI-Trust-Services/ai-trust-platform/issues). For contribution guidelines, project structure, and DCO requirements, see [CONTRIBUTING.md](CONTRIBUTING.md).

## Security / Disclosure

If you find a bug that may be a security problem, follow our [security policy](https://github.com/AI-Trust-Services/ai-trust-platform/security/policy). Please do not create GitHub issues for security-related problems.

## Code of Conduct

We as members, contributors, and leaders pledge to make participation in our community a harassment-free experience for everyone. By participating in this project, you agree to abide by its [Code of Conduct](https://github.com/AI-Trust-Services/.github/blob/main/CODE_OF_CONDUCT.md) at all times.

## Licensing

Copyright 2026 SAP SE or an SAP affiliate company and ai-trust-platform contributors. Please see our [LICENSE](LICENSE) for copyright and license information. Detailed information including third-party components and their licensing/copyright information is available [via the REUSE tool](https://api.reuse.software/info/github.com/AI-Trust-Services/ai-trust-platform).

<p align="center"><img alt="Bundesministerium für Wirtschaft und Klimaschutz (BMWK)-EU funding logo" src="https://apeirora.eu/assets/img/BMWK-EU.png" width="400"/></p>
