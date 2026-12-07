# Cognee knowledge brain — architecture, audit and accuracy strategy

> **Status:** internal working document, AI-assisted (Claude). Static review of code and public sources only: no cluster, registry, snapshot image or secret was accessed and nothing was executed. **Validate with the owners of both repos before sharing outside the team.** Nothing here is legal advice or certifies the correctness of EU AI Act content, gold labels or classification output.
> **Version 2 — 2026-12-07.** Restructures and extends v1 (2026-11-23); risk IDs R1–R22 are unchanged. Changes are listed in [Appendix F](#appendix-f-change-log).
> **Evidence base:** `ai-trust-platform` `origin/main` @ `4f88eadc` (cognee-relevant files identical to `4531d686` except the registry advisor); `ai-test-lab` `main` @ `1598318` (remote `main` unchanged on 2026-12-07); cognee upstream up to **v1.6.12** (2026-12-04); external sources read on 2026-12-07.

**How to read claims.** `[F]` fact backed by a `path:line` you can open · `[A]` analysis derived from facts · `[O]` opinion or recommendation. Paths are in `ai-trust-platform` unless prefixed `lab:` (= `ai-test-lab`). External projects are linked in [§8](#8-open-source-reference-catalogue); maturity signals (stars, foundation status) are snapshots from 2026-12-07.

## Contents

1. [Executive summary](#1-executive-summary)
2. [Current architecture (as built)](#2-current-architecture-as-built)
3. [Architecture audit](#3-architecture-audit)
4. [Good practice from cognee and its ecosystem](#4-good-practice-from-cognee-and-its-ecosystem)
5. [Compatibility contract between the two repos](#5-compatibility-contract-between-the-two-repos)
6. [Accuracy: how to evaluate and test the brain](#6-accuracy-how-to-evaluate-and-test-the-brain)
7. [Target architecture and roadmap](#7-target-architecture-and-roadmap)
8. [Open-source reference catalogue](#8-open-source-reference-catalogue)
- Appendices: [A Verification log](#appendix-a-verification-log) · [B Environment variables](#appendix-b-environment-variables) · [C Glossary](#appendix-c-glossary) · [D Open assumptions](#appendix-d-open-assumptions) · [E If graph structure ever matters](#appendix-e-if-graph-structure-ever-matters) · [F Change log](#appendix-f-change-log)

---

## 1. Executive summary

### 1.1 What the brain is

Two repos, one brain. **`ai-test-lab`** ingests the EU AI Act (one document per article, annex and recital) into cognee and freezes the resulting store files as an OCI data image. **`ai-trust-platform`** mirrors that image, unpacks it into a stateless pod and serves it **read-only** through `cognee-eval-backend` (cognee 1.6.2 with embedded SQLite, LanceDB and Kuzu/Ladybug). Its only runtime consumer is the registry's **Compliance Advisor** (tool `search_eu_ai_act`).

Despite the "knowledge graph" name, a question is answered by **chunk retrieval plus one LLM call**. The graph is used only for a startup health check and for inspection routes.

### 1.2 Audit verdict

| # | Dimension | Rating | Headline |
|---|---|---|---|
| A | Grounding and retrieval design | **Amber** | Plain top-10 vector search over *every* chunk in the snapshot, with no dataset scope and no similarity floor; two LLM hops per Act question; the "knowledge gap" flag almost never fires |
| B | Accuracy measurement | **Red** | Nothing measures retrieval or grounding on the serving path; both lab retrieval metrics are broken; 0 gold items are human-verified |
| C | Build reproducibility and provenance | **Red** | Operator-run builds; three embedders and five documented archive layouts in play; nothing inside the image says how it was built |
| D | Compatibility between the repos | **Red** | The contract is implicit; builder and runtime pin different store-library versions; an incompatible seed has already broken a lab deployment |
| E | Serving operations | **Amber** | Fail-closed startup and digest pinning are good; but liveness shares the readiness check, resources are unset, transitive store libraries float, and the candidate-test cluster is configured differently from production |
| F | Security, privacy and governance | **Amber** | No per-route authorization (stored questions readable by any authenticated user); cognee telemetry on; possible personal data in snapshots; the Act tool bypasses a tenant's own LLM-provider choice |

**What is already right `[A]`.**
- The immutable, digest-pinned, read-only snapshot is the one-writer / many-readers pattern cognee itself documents (§4.1).
- Serving fails closed when the graph is empty or unreadable.
- Graph-mutating routes are not mounted in read-only mode.
- The advisor degrades gracefully when cognee-eval is unavailable.
- Serving by chunk retrieval instead of cognee's graph completion is consistent with three independent studies in which cognee's graph modes scored below plain RAG (§4.4).

### 1.3 Key findings

1. **The graph is not on the answer path** (R7). One embedding call, a direct LanceDB top-k and one chat completion answer every question.
2. **Production answers may be grounded on unreviewed or non-binding text** (R23, *new*, to verify). Retrieval searches the whole shared chunk table; the lab's Publish snapshots the whole writer volume with no dataset filter; that volume holds the non-binding FAQ, legacy datasets and a `corrections` dataset filled from free text by any logged-in lab user.
3. **Nothing measures the brain** (R1, R2, R32). The 339-scenario benchmark never touches cognee; the lab judge loop's retrieval metric is constant 0.0 and its advanced benchmark scores the wrong field; gold is 0 % verified.
4. **Compatibility is implicit and has already broken once** (R9, R10, R21, R29). Runtime 1.6.2 reads Ladybug 0.19.0 files; lab builders from 1.6.8 write Ladybug 0.22.3; six Alembic revisions separate 1.6.2 and 1.6.10; a lab commit records a seed that "crashes on every fresh deploy".
5. **Embedder parity is an unverified contract** (R3). The platform queries with `snowflake-arctic-embed-m` (768); the lab builds with nomic (Compose), bge-small (Helm) or snowflake (template), depending on how it is run.
6. **Answers cannot be traced to a build** (R4, R5, R27). Images carry no manifest; evaluations carry no graph tag; the mirror trusts any tag already in the platform package; the resolved digest is never committed.
7. **The cluster that would test candidates is not configured like production** (R24, *new*). `ai-trust-main` sets cognee's system roots and graph provider; `ai-trust-test` does not.
8. **Governance flags** (R12, R22, R26, R35). Consult the Data Privacy Officer about feedback text in published datasets, telemetry, Act queries going to Thalamus despite a tenant's own provider, and stored questions readable across tenants.

### 1.4 Top recommendations `[O]`

1. **Close the unknowns first** (stage S1: no code, about one afternoon). Open the deployed snapshot offline and record its vector width, embedding metadata, distinct documents and datasets, and row, node and edge counts (Appendix D1, D2, D4, D11).
2. **Turn the hand-off into a consumer-driven contract** (§5):
   - manifest v1 and OCI annotations emitted by the lab;
   - a platform-owned conformance kit that both repos run;
   - a mirror that copies by digest and fails closed;
   - the digest committed in git.
3. **Add serving guards** (§7.4): embedder-parity check, dataset allowlist in retrieval, `/v1/graph/info`, graph tag on every answer, separate liveness and readiness probes, pinned store libraries, `TELEMETRY_DISABLED=1` and `ENABLE_AUTO_MIGRATIONS=false`.
4. **Measure the serving path** (§6):
   - a gold set and a harness running against `/v1/evaluate`;
   - deterministic retrieval scores (ranx) from provision ids recovered through the graph;
   - answers judged by a different model family;
   - one Langfuse experiment and one committed scorecard per graph digest;
   - a relative gate now, an absolute gate on verified gold later.
5. **Decide the answer path with data** (§7.3). Trial a context-only tool that returns passages with provision ids to the advisor (one LLM hop, per-citation grounding) against today's two-hop design.

### 1.5 Decisions

**Taken (2026-11-23), still valid**

| Topic | Decision |
|---|---|
| Accuracy means | Retrieval plus grounded answers (graph-structure audit out of scope, Appendix E) |
| Production pattern | Evolve the snapshot model; external databases only as graduation triggers |
| Harness home | This repo, against `/v1/evaluate` (the real serving path) |
| Gate policy | Relative now, absolute later (on verified gold) |
| Results store | Committed JSON per graph tag plus a Langfuse experiment |

**Open (owner needed)**

| Decision | Options | Suggested owner | See |
|---|---|---|---|
| Which datasets may ground production answers | binding legal text only; or also the FAQ, labelled non-binding | Legal/Compliance with the platform owner | R23, §7.4 H7 |
| Answer path | A: two hops (today) · B: context-only tool · C: cognee native search | platform architect | §7.3 |
| Judge model | a family other than Mistral, available through Thalamus | platform owner with gateway owner | §6.5 |
| Act-tool LLM routing when a tenant activates its own provider | keep Thalamus · follow the tenant's provider | product owner with the Data Privacy Officer | R26 |
| Lab snapshot backend | filesystem archive (consumed today) · `pg_dump` (lab branch) | both repo owners, **before** the lab branch merges | §5.1 |
| Contract owner | platform (consumer-driven) recommended | both repo owners | §5.6 |

---

## 2. Current architecture (as built)

> **Key points.** The lab is the only writer; the platform is a read-only reader. The hand-off is an archive inside a busybox image, identified by a date tag and resolved to a digest at deploy time. Serving bypasses cognee's own retrieval and reads LanceDB directly. Nothing in the artifact describes how it was built.

### 2.1 Responsibilities

| Concern | ai-test-lab | ai-trust-platform |
|---|---|---|
| Corpus acquisition and parsing | Yes, out of band (`CORPUS_RAW_DIR`) | — |
| Ingest and graph build (the cognee writer) | Yes: cognee server 1.6.5 (Helm) or 1.6.6 (Compose) | A build/test StatefulSet exists but is not the production source |
| Snapshot packaging and publish | Yes: in-app Publish or `promote-graph.yml` | Manual fallback `promote-graph.yml` |
| Mirror, digest resolution, deploy | — | Yes: CI composite action plus Flux |
| Read-only serving | — | Yes: `cognee-eval-backend` |
| Consumers | lab UI and judge loop | registry Compliance Advisor |
| Evaluation | judge loop and gold candidates (unverified) | 339-scenario classification benchmark (does not touch cognee) |

### 2.2 System context

```mermaid
flowchart LR
  subgraph LAB["ai-test-lab - builds the graph"]
    SRC["EU AI Act corpus<br/>markdown, obtained out of band"]
    CGL["cognee 1.6.x service<br/>POST /api/v1/remember"]
    PUB["export or Publish<br/>graph.tar.gz"]
  end
  GL[("GHCR<br/>ai-test-lab/cognee-graph:TAG")]
  MIR["mirror-cognee-graph<br/>composite action"]
  GP[("GHCR<br/>ai-trust-platform/cognee-graph@sha256")]
  subgraph PLAT["ai-trust-platform - serves the graph read-only"]
    INIT["init container<br/>hydrate-graph"]
    CE["cognee-eval-backend<br/>FastAPI :8014, cognee 1.6.2"]
    REG["registry<br/>Compliance Advisor"]
    NGX["shell nginx<br/>/api/cognee/"]
  end
  TH["Thalamus gateway<br/>LLM + embeddings"]
  SRC --> CGL --> PUB --> GL --> MIR --> GP --> INIT --> CE
  CGL -. "LLM + embeddings at ingest" .-> TH
  CE -. "query embedding + answer" .-> TH
  REG -->|"POST /v1/evaluate"| CE
  NGX --> CE
```

- [F] Single runtime consumer: the advisor's `search_eu_ai_act` tool (`ai-system-registry/backend/app/advisor/agent.py:8-9, 55-56, 294-300, 385-418` on `origin/main`). The AI test bed's "cognee" source is a Postgres JSONB stub that does not call cognee-eval (`ai-test-bed/CLAUDE.md`).
- [F] Browser and API access go through the shell nginx: `/api/cognee/` → `cognee-eval-backend:8014`, resolved per request, `proxy_read_timeout 600s` (`shell/nginx.conf:213-228`).

### 2.3 Build side (ai-test-lab)

**How the corpus becomes cognee data**
- [F] **One provision = one document**: an article, annex, recital or GPAI section (`lab: rag-service/app/ingest/ingest_from_files.py:386-548`).
- [F] Documents go in batches of 5 per multipart `POST /api/v1/remember`, with `datasetName`, `node_set` (folder path or `eu-ai-act-{kind}s`) and `external_metadata` (`:586-608, 706`). The lab describes `/remember` as add + cognify + improve (`lab: rag-service/app/cognee_client.py:609`).
- [F] **The provision label appears once, at the top of each document** ("Art. 26 — verbatim text:", `ingest_from_files.py:95-104`). The CELEX reference exists only in `external_metadata` (`:242`).
  - The lab itself notes that only the first chunk keeps such a header (`lab: rag-service/app/ingest/faq_ingest.py:80-84`). It stamps every FAQ paragraph as a workaround; legal documents are not stamped.
- [F] Neither repo passes chunker settings, a `graph_model`, an ontology or custom prompts, so cognee defaults apply.
- [F] `scripts/import_data.sh:20-33` ingests `ai_act_v3` (legal text, about 60 min) and then `ai_act_faq`.
  - The Kubernetes import path runs a different ingester whose default dataset is `ai_act`, even though its label says "ai_act_v3" (`lab: k8s-import-data.sh:132-133`; `lab: ingest_articles.py:51`).

**Lab run modes — they differ from each other and from the platform**

| Mode | cognee | Relational / vector / graph | Access control | Ingest LLM | Embedder (dim) | Evidence |
|---|---|---|---|---|---|---|
| Docker Compose | 1.6.6 | Postgres / pgvector / Postgres (`postgres_demo` adapter `[A]`) | on | `Mistral-Small-4-119B-2603` | `nomic-embed-text-v1.5` (768) | `lab: platform/docker-compose.platform.yml:19, 29-67` |
| Helm on `main` | 1.6.5 | SQLite / LanceDB / Kuzu | off | none in values (unknown) | fastembed `bge-small-en-v1.5` (384 natively; no dimension set) | `lab: k8s/helm/ai-test-lab/values.yaml:58, 76-86`; `cognee-deployment.yaml:104-108` |
| env template, `up.sh` | — | — | — | — | `snowflake-arctic-embed-m`, **ignored by Compose**, which hard-codes its own values | `lab: platform/platform.env.template:27-33`; `lab: scripts/up.sh:42-45` |
| Branch `mircea/cognee1610` | 1.6.10 (Compose only) | as Compose | | | | commit `dd0b868` |
| Branch `fix/cognee-helm-postgres-backends` | 1.6.6 (Helm) | Postgres / pgvector / Postgres | on | none | nomic (768) | the snapshot becomes `pg_dump -Fc`, a different artifact type |

**Datasets**

| What | Value | Evidence |
|---|---|---|
| Lab legal and FAQ | `ai_act_v3` (319 legal documents), `ai_act_faq` (60 Q/A, **non-binding**), legacy `ai_act`, `ai_act_v2`, `eu_ai_act` | `lab: rag-service/app/config.py:18-61` |
| Lab runtime datasets | `corrections`, `approved_corrections`, `prod_corrections`, `eval_judge_feedback` | `lab: config.py:33, 44, 48, 53` |
| Corpus version | `02024R1689-20260727` with an Official Journal SHA-256 (deterministic SQLite layer with `provision_id`s such as `article_26_5`, no cognee calls) | `lab: rag-service/app/legal/corpus_parser.py:42-49` |
| Platform dataset | `eu_ai_act_v1`, used only by the platform's own build/test mode | `cognee-eval/backend/app/cognee_client.py:17, 297-308` |

### 2.4 Hand-off: artifact and promotion

```mermaid
flowchart TB
  subgraph LABSIDE["ai-test-lab - operator-run, manual"]
    C1["1 obtain corpus out of band<br/>CORPUS_RAW_DIR"]
    C2["2 start cognee with ingest LLM + embedder<br/>scripts/up.sh"]
    C3["3 ingest via scripts/import_data.sh<br/>remember to ai_act_v3 about 60 min<br/>then ai_act_faq"]
    PA["Path A - in-app Publish<br/>scale cognee to 0, tar czh system data, kaniko push"]
    PB["Path B - promote-graph.yml<br/>workflow_dispatch with graph_tar_url"]
    PC["Path C - laptop script<br/>unmerged branch only"]
    C1 --> C2 --> C3
    C3 --> PA
    C3 --> PB
    C3 --> PC
  end
  TAGL[("ghcr.io/ai-trust-services/ai-test-lab/cognee-graph<br/>tag eu-ai-act-YYYYMMDD")]
  PA --> TAGL
  PB --> TAGL
  PC --> TAGL
  OP["operator sets COGNEE_GRAPH_TAG<br/>in k8s/env/CLUSTER/.env"]
  subgraph CI["ai-trust-platform CI"]
    MIR2["mirror-cognee-graph action<br/>reuse tag if present, else pull and re-push"]
    DIG["resolve manifest digest<br/>cognee-graph@sha256"]
    BOOT["bootstrap.sh writes COGNEE_GRAPH_IMAGE<br/>into ai-trust-flux-values-NS"]
  end
  TAGL --> MIR2
  OP --> MIR2
  MIR2 --> DIG --> BOOT --> FLUX["Flux valuesFrom to cogneeEval.graphImage"]
  FLUX --> INIT2["init container unpacks into emptyDir"]
  INIT2 --> GATE["startup consistency_check: Node count above 0<br/>/health is 503 until it passes"]
```

**What the artifact is today**

| Aspect | Today | Evidence |
|---|---|---|
| Content | `graph.tar.gz` of the writer's **whole** `system` and `data` volumes (symlinks dereferenced), with no dataset filter | `lab: rag-service/app/graph_publish.py:240-246` |
| Producer checks | `system/databases/cognee_db` exists; `data/` is not empty | `graph_publish.py:247-253` |
| Image | Path A: `busybox:stable` (unpinned), built with kaniko `:latest`. Path B: `busybox:1.37.0@sha256` | `graph_publish.py:256-261`; `lab: config.py:156-158`; `lab: .github/workflows/promote-graph.yml:60, 81` |
| Repository and tag | Path A: `ai-test-lab/cognee-graph:eu-ai-act-YYYYMMDD[-N]`. Path B: **`ai-test-lab/graph:<tag>`**, a different repository | `lab: config.py:142-145`; `graph_publish.py:112-128` |
| Metadata | **None** from the lab: no labels, annotations or manifest. The platform writes `manifest.json` only on its own manual fallback path | `.github/workflows/promote-graph.yml:72-98` |
| Documented layouts | **Five**: `system/` + `data/`; contents of `system` only; `s/` + `d/`; `cognee-storage/…`; `pg_dump -Fc` | lab docs, Appendix A |
| Deployed tag | `eu-ai-act-20261030` on both Gardener clusters | `k8s/env/ai-trust-main/.env:140`; `k8s/env/ai-trust-test/.env:134` |

**Promotion steps**

| Step | Fact | Evidence |
|---|---|---|
| Mirror | Reads `COGNEE_GRAPH_TAG` from the cluster env file and **skips silently** when it is blank. If that tag already exists in the platform package it is **reused without comparison to the source**; otherwise it is copied with `docker pull`, `tag` and `push`. The digest is then read from the destination | `.github/actions/mirror-cognee-graph/action.yml:66-73, 75-91, 100-103` |
| Digest delivery | Gardener: Flux `valuesFrom` (`optional: true`) from `ai-trust-flux-values-<ns>`. kind: the Makefile resolves the tag with `imagetools inspect` and falls back to the StatefulSet with a warning | `k8s/ocm/manifests.yaml:85-93`; `k8s/scripts/bootstrap.sh:127-133`; `Makefile:64-86` |
| Chart guard | `graphImage` must end in `@sha256:<64 hex>` | `k8s/helm/ai-trust-platform/templates/cognee-eval.yaml:3-5` |
| Startup gate | Read-only mode runs `consistency_check()`; `/health` returns 503 until the Kuzu `Node` count is above 0 | `cognee-eval/backend/app/main.py:35-41, 106-113` |
| Approval | A human picks the tag; there is no second approver and no evaluation gate ("Promotion is manual by design") | `cognee-eval/README.md:97` |

> **A compatibility break has already happened `[F]`.** Lab commit `fda880c` (unmerged branch) records that the `martin-30102026` seed "was built against Cognee 1.6.5 with embedded Kuzu/LanceDB backends. Its tarball uses s/d/ path layout (not system/data/) and contains kuzu+lancedb files that Cognee 1.6.6's postgres backend cannot import". Commit `dc0d7cd` adds: "the seed-restore init container crashes on every fresh deploy". The same branch reverses the mirror direction, so the lab pulls from the platform's package.

### 2.5 Serving side (ai-trust-platform)

```mermaid
flowchart TB
  subgraph NS["namespace: ai-trust or per-developer namespace"]
    subgraph POD["Deployment cognee-eval-backend - graphImage set"]
      IC["initContainer hydrate-graph<br/>image: cognee-graph@sha256<br/>tar xzf /graph.tar.gz"]
      MC["container cognee-eval-backend<br/>COGNEE_READONLY=true<br/>no resources, runs as root"]
      ED[("emptyDir 5Gi<br/>/app/.cognee_system")]
      IC -->|"unpack"| ED
      ED --> MC
    end
    SVC["Service cognee-eval-backend :8014"]
    STS["StatefulSet fallback - graphImage unset<br/>PVC data 5Gi RWO, all routers mounted"]
    SEC["Secret ai-trust-env<br/>THALAMUS_* and cognee roots via envFrom"]
    PULL["Secret ghcr-pull-secret"]
    NGX["shell nginx<br/>/api/cognee/"]
    REG["registry backend<br/>COGNEE_BACKEND_URL"]
  end
  subgraph OCM["ocm-system - Gardener only"]
    FLX["Secret ai-trust-flux-values-NS<br/>COGNEE_GRAPH_IMAGE"]
    HR["Flux HelmRelease<br/>valuesFrom to cogneeEval.graphImage"]
  end
  SEC --> MC
  PULL -.-> IC
  FLX --> HR --> POD
  SVC --> MC
  NGX --> SVC
  REG --> SVC
  STS -. "alternative to POD" .-> SVC
```

| Item | Detail | Evidence |
|---|---|---|
| Gate | Whole template behind `cogneeEval.enabled` (default `true`) | `cognee-eval.yaml:1`; `values.yaml:128-131` |
| Read-only mode | `Deployment`, 1 replica; init container `hydrate-graph` runs `tar xzf` with **no integrity check**; `emptyDir` sized 5Gi; `COGNEE_READONLY=true` hard-coded | `cognee-eval.yaml:12-71` |
| Build/test mode | `StatefulSet` with an RWO PVC; `COGNEE_READONLY` comes from the Secret, not the chart | `cognee-eval.yaml:72-135` |
| Probes | Readiness **and** liveness both call `/health`, which is 503 until the graph is ready; liveness `failureThreshold: 10` × 30 s | `cognee-eval.yaml:53-67`; `main.py:106-113` |
| Resources and security | No requests or limits, no `securityContext`; the image has no `USER` (runs as root); base `python:3.12-slim` not pinned by digest | `cognee-eval.yaml` (absent); `cognee-eval/backend/Dockerfile` |
| Dependencies | `cognee==1.6.2` is the **only** pin; `lancedb` and `ladybug`/`kuzu` arrive transitively; no lock or constraints file | `cognee-eval/backend/requirements.txt:1` |
| Authorization | No OpenFGA; identity is the forwarded username header only. Any authenticated user reaches `/v1/evaluate` (including `GET`, which lists stored questions and answers) and `/v1/graph/*` | `cognee-eval/CLAUDE.md` Notes; `routers/evaluate.py:63-71` |

**Configuration per environment** (the cluster env files feed the `ai-trust-env` Secret through `bootstrap.sh`)

| Setting | kind (`.env.example`) | `ai-trust-test` | `ai-trust-main` |
|---|---|---|---|
| `COGNEE_GRAPH_TAG` | blank (`:224`) | `eu-ai-act-20261030` (`:134`) | `eu-ai-act-20261030` (`:140`) |
| `SYSTEM_ROOT_DIRECTORY`, `DATA_ROOT_DIRECTORY` | `/app/.cognee_system/system`, `/app/.cognee_system/data` (`:194-195`) | **not set**, so cognee library defaults apply | `/app/.cognee_system/system`, `/app/.cognee_system/data` (`:124-125`) |
| `GRAPH_DATABASE_PROVIDER` | `kuzu` (`:196`) | not set | `kuzu` (`:126`) |
| `COGNEE_READONLY` in the Secret | `true` (`:205`) | not set | `false` (`:131`), overridden to `true` by the Deployment |
| Resulting workload | Blank tag → StatefulSet **with** `COGNEE_READONLY=true` → empty graph, `/health` 503, ingest unmounted: neither serving nor writable `[A]` | read-only Deployment | read-only Deployment |

### 2.6 Runtime path: how a question is answered

**Advisor level** (two LLM hops per Act question)

```mermaid
sequenceDiagram
  autonumber
  participant U as User in registry UI
  participant ADV as Advisor agent
  participant L1 as Advisor LLM - tenant provider or Thalamus
  participant CE as cognee-eval
  participant L2 as Thalamus LLM - Mistral-Small-4
  U->>ADV: compliance question about a system
  ADV->>L1: system prompt, question, tools
  L1-->>ADV: call search_eu_ai_act with a query
  ADV->>CE: POST /v1/evaluate question=query
  CE->>L2: first 5 passages + query
  L2-->>CE: grounded answer or refusal sentence
  CE-->>ADV: answer, knowledge_gap, 5 passages
  Note over ADV: act_grounded = no gap and answer not empty
  ADV->>L1: tool result
  L1-->>ADV: final answer with act and document citations
  Note over ADV: act citations kept only if act_grounded
  ADV-->>U: answer + filtered citations
```

**Inside cognee-eval**

```mermaid
sequenceDiagram
  autonumber
  participant ADV as Registry Advisor
  participant CE as cognee-eval /v1/evaluate
  participant TH as Thalamus
  participant LDB as LanceDB DocumentChunk_text
  participant SQL as cognee_eval.db
  ADV->>CE: POST question
  CE->>TH: POST /embeddings (snowflake-arctic-embed-m, 768-dim)
  TH-->>CE: query vector
  CE->>LDB: vector search, limit 10, no filter
  LDB-->>CE: rows with text, id, _distance
  Note over CE: knowledge_gap = no rows returned
  CE->>TH: POST /chat/completions (first 5 passages, answer only from passages)
  TH-->>CE: answer
  CE->>SQL: INSERT evaluations row
  CE-->>ADV: answer, knowledge_gap, source_evidence
```

- [F] **`recall()` bypasses cognee.** It embeds the query through Thalamus, opens `<COGNEE_DATA_PATH>/system/databases/cognee.lancedb` and searches table `DocumentChunk_text` (`cognee_client.py:126-184`). The docstring gives the reason: cognee's own recall needs the per-dataset registry, which the promoted snapshot predates (`:129-134`).
- [F] **No dataset or node-set filter, and no similarity threshold** (`cognee_client.py:165-183`). `[A]` Every chunk in the snapshot is eligible, whatever dataset it came from (R23).
- [F] **10 rows are retrieved; the first 5 are used and stored.** The system prompt is "Answer ONLY using the provided passages", with a fixed refusal sentence when nothing is relevant. No temperature is set (`cognee_client.py:255-294`; `routers/evaluate.py:38-52`).
- [F] **`knowledge_gap = len(passages) == 0`** (`evaluate.py:39`), so a refusal does not set it.
- [F] **The advisor** applies a 20 s timeout (`agent.py:74`) and sets `act_grounded` whenever the reply is non-gap and non-empty (`:406-411`). It keeps Act citations only if that run-level flag is set (`:518-530`), because "Cognee's output has no per-reference anchor" (`:164-168`).
- [F] The advisor's own LLM is resolved **per turn**, and since #442 may be a tenant-configured provider (`agent.py:176-193`). The #442 commit states "cognee-eval stays on the default", so the inner answer always comes from Thalamus.
- [F] The evidence payload is `{text, node_id (LanceDB row id), score (_distance)}`, with no provision identifier.

**Which cognee APIs each repo actually calls**

| API | ai-trust-platform (cognee-eval) | ai-test-lab |
|---|---|---|
| `remember` | library `cognee.remember()` (build mode and feedback only, `cognee_client.py:103, 308`) | HTTP `POST /api/v1/remember` |
| `add`, `cognify`, `memify`, `prune` | not called | not called |
| `recall` | **not used** | HTTP `/api/v1/recall` with `onlyContext` |
| `search` | `GRAPH_COMPLETION`, only for `/graph/stats` and `/graph/entities` (`cognee_client.py:228-252`) | HTTP `/api/v1/search` with `CHUNKS` (returns `document_name`, `chunk_index`) |
| `datasets` | `cognee.datasets().list_datasets()` | `GET /api/v1/datasets` |
| Configuration | `set_llm_config`, `set_embedding_config`, litellm globals (`cognee_client.py:44-90`) | server environment |
| Ontology, `DataPoint` models, custom tasks, chunker | none | none |

### 2.7 Data stores and graph shape

```mermaid
flowchart LR
  subgraph FS["/app/.cognee_system - emptyDir 5Gi"]
    LDB[("system/databases/cognee.lancedb<br/>table DocumentChunk_text")]
    KZ[("system/databases/DATASET-UUID/*.lbug or *.pkl<br/>Kuzu graph")]
    SQ[("cognee relational SQLite<br/>root from SYSTEM_ROOT_DIRECTORY if set")]
    APP[("cognee_eval.db<br/>evaluations and feedback<br/>excluded from snapshots")]
  end
  R1["recall()"] --> LDB
  R2["consistency_check()<br/>/graph/raw, /graph/viz"] --> KZ
  R3["cognee.search GRAPH_COMPLETION<br/>/graph/stats, /graph/entities"] --> LDB
  R3 --> KZ
  R3 -. "dataset registry, likely" .-> SQ
  R4["evaluate + feedback routers"] --> APP
```

- [F] The Kuzu file is chosen by **largest size** among `*/*.pkl`, `*/*.lbug` and a legacy flat file (`routers/graph.py:20-35`; `cognee_client.py:203-212`). `cognee-eval/CLAUDE.md` says "most recently written".
- [F] `/graph/raw` and `/graph/viz` load **all** nodes and edges per request (`routers/graph.py:64-144`). `/graph/stats` returns an LLM summary, not counts (`cognee_client.py:228-238`).
- Graph contents (node, edge and chunk counts) have not been measured (Appendix D4).

**Illustrative graph shape.** These are cognee default labels and are **not verified** against the snapshot; confirm with `GET /api/cognee/v1/graph/raw`.

```mermaid
flowchart LR
  DOC["Document<br/>one per ingested file"] -->|"contains"| CH["DocumentChunk<br/>text + vector"]
  CH -->|"contains"| EN["Entity<br/>extracted by the LLM"]
  EN -->|"is_a"| ET["EntityType"]
  EN -->|"relation edges"| EN2["Entity"]
  CH -->|"summarised by"| SUM["TextSummary"]
  CH -. "dates" .-> TS["Timestamp<br/>since 1.6.3"]
```

> **The graph's most valuable near-term role is provenance, not retrieval `[A]`.** The viz groups show that `DocumentChunk` and `TextDocument` are graph nodes (`routers/graph.py:133-139`). In cognee's default model each chunk links to its document, and the lab names documents by file stem (e.g. `article-26`). If the LanceDB row id equals the chunk node id (Appendix D2), every retrieved passage can be mapped to its provision **without any lab change**. That would unlock provision-level retrieval metrics and per-citation grounding.

### 2.8 Models, versions and dependencies

| Component | cognee | Ladybug (Kuzu fork) | LanceDB | Embedder | LLM | Evidence |
|---|---|---|---|---|---|---|
| Platform runtime | 1.6.2 | 0.19.0 (pinned by cognee 1.6.2) | `>=0.24.3,<1.0` (floating range) | query: Thalamus `Snowflake/snowflake-arctic-embed-m` (768), overridable by `THALAMUS_EMBEDDING_MODEL` | `THALAMUS_MODEL`, default `mistralai/Mistral-Small-4-119B-2603`, for extraction and answers | `requirements.txt:1`; `cognee_client.py:19-26, 63-90`; upstream `pyproject.toml` @ v1.6.2 |
| Platform stub/CI | — | — | — | fastembed `BAAI/bge-small-en-v1.5` (384) | none | `cognee_client.py:76-81` |
| Lab Helm `main` | 1.6.5 | 0.19.0 `[A]` (before 1.6.8) | per 1.6.5 | bge-small (384) | unknown | §2.3 |
| Lab Compose | 1.6.6 | n/a (Postgres) | n/a (pgvector) | nomic (768) | Mistral-Small-4 | §2.3 |
| Lab branch | 1.6.10 | 0.22.3 | `>=0.39,<0.40` | — | — | upstream `pyproject.toml` @ v1.6.10 |
| cognee latest | 1.6.12 | 0.22.3 | `>=0.39,<0.40` | keyless default changed to `pplx-embed-v1-0.6b` (1024) in 1.6.11 | — | GitHub releases |
| Lab answer / judge | — | — | — | — | answer default `Mistral-Medium-3.5-128B` (Helm secret: Small-4); judge `Mistral-Medium-3.5-128B` | `lab: config.py:109`; `lab: main.py:1288` |

`[A]` Notes:
- Kuzu upstream was **archived on 2025-10-10** (final release 0.11.3). cognee ships its own fork, Ladybug, so graph-file compatibility is now tied to cognee releases.
- cognee documents that newer Ladybug opens older files ("0.17.1 to 0.19.0 in place"), never the reverse.
- Six Alembic revisions separate 1.6.2 from 1.6.10.
- Lance warns that newer file versions may not be readable by older readers.
- Docs drift: `cognee-eval/CLAUDE.md` gives `Mistral-Medium-3.5-128B` as the model default, while the code uses `Mistral-Small-4-119B-2603`.

### 2.9 Observability, tests and accuracy measurement today

- [F] **No Langfuse or OTel in cognee-eval.** It writes JSON request logs with `duration_ms` and a correlation id (`main.py:60-91`), captures no tokens or cost, and ignores the `LANGFUSE_*` variables it receives.
- [F] **Advisor tracing is opt-in** (`ADVISOR_TRACING`) and records a span for the tool call; there are no scores.
- [F] **19 e2e tests mock every `cognee_client` function** (`cognee-eval/backend/tests/e2e/conftest.py`). The real `recall()`, `answer_question()`, `consistency_check()`, `/v1/graph/*` and read-only startup never run in CI.
- [F] `docs/tests.md:244-246` still says AI output evaluation is "To be refined".

| Mechanism | Measures | Touches the serving path? | Gate | Results kept | Known defects |
|---|---|---|---|---|---|
| 339-scenario benchmark (`tests/langfuse_benchmark/benchmark.py`) | risk-tier accuracy and per-tier P/R/F1 | **No**: `/classify/evaluate` gets name and purpose only | no | Langfuse | cannot detect any cognee regression |
| Lab judge loop, 40 questions (17 dev / 23 held-out; 15 marked `gold_reviewed`) | LLM-judge dimensions, accept rate, citation validity | No: the lab stack answers with up to 12 passages and a different prompt and retrieval API | no | JSONL in `/tmp/eval_runs`, which is ephemeral (`lab: judge_loop.py:904-908`) | the judge sees the answer's own passages and is the same model family as the answer model |
| Lab `retrieval_recall` | intended: share of expected provisions retrieved | — | no | — | **Bug 1:** it reads `pe.get("provisions")`, but the loop emits `named_provisions`/`normalized`, so the score is always 0.0. Even fixed, it scores provisions *named in the question* (`lab: eval_metrics.py:161-177`; `judge_loop.py:587-593`) |
| Lab advanced benchmark (100 held-out, 327 propositions) | answer modes, propositions, required articles | No | `gate_required` is echoed, never enforced | — | **Bug 2:** `expected_articles` is built from `allowed_instruments` ("Regulation (EU) 2024/1689"), so `required_articles` is never used (`lab: main.py:1828-1831`). `gold_status` is 97 `DRAFT` and 3 `PENDING_SOURCE_BOUNDARY_REVIEW` |
| Lab revised candidates | 25 items with mandatory/conditional provisions and forbidden claims | — | — | — | all `review_status: pending` |
| `cognee-eval` `evaluations` table | nothing; it is a Q&A log | Yes | no | ephemeral SQLite in read-only mode | no graph tag, model or latency |

- [F] No lab workflow runs pytest or evals; lab CI only builds and deploys.

---

## 3. Architecture audit

> **Key points.** The storage pattern is sound. The weaknesses are what surrounds it: **provenance, measurement, the compatibility contract and grounding scope**. Fix them in that order of leverage.

### 3.1 Method and criteria

- **Sources of criteria:**
  1. cognee's own documented guidance (§4.1);
  2. RAG and legal-QA evaluation practice (§6, §8.2–8.4);
  3. the four areas of Google's *ML Test Score* rubric (Breck et al., IEEE BigData 2017; not re-read for this review): data, model, infrastructure, monitoring;
  4. supply-chain and data-contract practice (§5, §8.7).
- **Ratings:**
  - **Red** = no control, or a known defect on the critical path.
  - **Amber** = a control exists but is incomplete or unverified.
  - **Green** = aligned with guidance.
- **Limits:** static review only. Every `[A]` about runtime behaviour has a check in Appendix D.

### 3.2 Findings by dimension

**A. Grounding and retrieval design — Amber**
- Retrieval is dense-only top-10 over every chunk, with no lexical or hybrid search, no reranking, no similarity floor and no dataset scope (R7, R23, R6).
- The provision identity is lost after the first chunk of each article. Neither the answer model nor the citation filter can tell which provision a continuation chunk belongs to (R34).
- Two LLM hops: the advisor's model paraphrases cognee-eval's model. That doubles latency and cost, compounds paraphrase errors, makes attribution hard to measure and keeps Act grounding run-level (R25).
- Strengths: a strict grounding prompt with a refusal sentence, and server-side dropping of ungrounded Act citations.

**B. Accuracy measurement — Red**
- No measurement on the serving path, and no gate (R2).
- The lab's metrics are broken (R1) and do not transfer to the platform path anyway (R32).
- Gold labels are unverified, and there are no out-of-scope or false-premise items.
- The tests mock the real retrieval (R20).

**C. Build reproducibility and provenance — Red**
- Builds are manual and operator-specific: three embedders (R3), five archive layouts (R10), mutable seed tags and no manifest (R4).
- Manifest fields are ambiguous even where a manifest exists (R17).

**D. Compatibility between the repos — Red**
- Version skew between builder and runtime (R9, R21).
- Floating transitive store libraries on the runtime (R29).
- A mirror that trusts existing tags and does not record digests (R27).
- cognee code paths may try migrations against a snapshot from a newer cognee (R30).
- An incompatible artifact has already broken a lab deployment (§2.4).

**E. Serving operations — Amber**
- Fail-closed startup is good, but liveness shares the readiness check, so a bad snapshot produces a restart loop rather than a stable NotReady. The kind default is neither serving nor writable (R28).
- No resources and runs as root (R13).
- Candidate-test cluster configured differently from production (R24).
- Docs drift (R15–R19).

**F. Security, privacy and governance — Amber**
- No per-route authorization (R8). Stored advisor questions can be listed by any authenticated user, and across tenants in `jwt` mode (R35).
- Inspection routes are unbounded and load an unpinned CDN script (R31).
- Telemetry on (R22); credentials in lab docs (R14).
- Personal data may reach snapshots (R12, R23).
- The Act tool ignores a tenant's own provider choice (R26).

### 3.3 Risk register

Severity is `[O]`. IDs R1–R22 are carried over from v1; R23–R35 are new. "Stage" refers to the roadmap in §7.6.

| ID | Sev | Finding | Evidence | Stage |
|---|---|---|---|---|
| R23 | **High** | **Retrieval is not dataset-scoped.** The shared `DocumentChunk_text` table is searched in full. The lab tars the whole writer volume, so the FAQ (non-binding), legacy datasets and `corrections` (unreviewed free text, written by any logged-in lab user through `POST /api/feedback`) may be served as "EU AI Act grounded answer". `[A]`, verify with D11 | `cognee_client.py:165-169`; `lab: graph_publish.py:240-246`; `lab: main.py:1196-1228`; `lab: cognee_client.py:607-632, 685-707` | S1, S3 |
| R1 | High | Both lab retrieval metrics are broken: key mismatch (constant 0.0) and `expected_articles` taken from `allowed_instruments`. Both also score question-named rather than retrieved provisions | `lab: eval_metrics.py:161-177`; `lab: judge_loop.py:587-593`; `lab: main.py:1828-1831` | S4 |
| R2 | High | No retrieval or grounding measurement, and no enforced gate, on either side; gold 0 % verified | §2.9 | S4–S5 |
| R3 | High | Ingest/query embedder parity is unverified and unrecorded; three embedders across lab modes | §2.3, §2.8 | S1, S3 |
| R4 | High | No build manifest in lab images; the platform manifest exists only on the manual path; seed references are mutable tags | `lab: graph_publish.py:256-261`; `.github/workflows/promote-graph.yml:72-98` | S2 |
| R35 | Med-High | **Stored questions readable by any authenticated user.** `GET /v1/evaluate` lists stored questions and answers newest-first with no authorization. Advisor tool queries can contain system details, and the graph is tenant-agnostic, so in `TENANCY_MODE=jwt` this crosses tenants. `[A]`; the data is ephemeral (emptyDir) but lives for the pod's lifetime | `routers/evaluate.py:63-71`; `agent.py:8-9, 385-394` | S0 |
| R21 | Med-High | On-disk compatibility between runtime 1.6.2 and newer builders: Ladybug 0.19.0 vs 0.22.3 from 1.6.8, six Alembic revisions, Lance format versions. A Kuzu open failure fails closed (`/health` 503); relational mismatches hit the cognee-library routes | §2.8; upstream `pyproject.toml` @ v1.6.2/v1.6.10 | S0, S2 |
| R5 | Med-High | Evaluations carry no graph tag, digest, model or latency, and live on an emptyDir in read-only mode | `routers/evaluate.py:43-54`; `cognee-eval.yaml:68-71` | S3 |
| R24 | Med-High | **Environment drift between clusters.** `ai-trust-main` sets `SYSTEM_ROOT_DIRECTORY`, `DATA_ROOT_DIRECTORY` and `GRAPH_DATABASE_PROVIDER=kuzu`; `ai-trust-test`, where candidates would be scored, sets none of them. This affects every cognee-library path (`/graph/stats`, `/graph/entities`, any future native search) | `k8s/env/ai-trust-main/.env:124-126`; `k8s/env/ai-trust-test/.env` (absent) | S0 |
| R6 | Medium | `knowledge_gap` is almost unreachable; refusals are counted as grounded | `evaluate.py:39`; `cognee_client.py:165-183, 269-271`; `agent.py:406-411` | S3 |
| R7 | Medium | Naming does not match behaviour: a "knowledge graph" product with a chunk-RAG serving path | `cognee_client.py:126-138` | S6 |
| R8 | Medium | No per-route authorization (no OpenFGA) on `/v1/graph/*` and `/v1/evaluate`; in build mode also on ingest and feedback approval | `cognee-eval/CLAUDE.md` Notes | S3 |
| R9 | Medium | Version skew 1.6.2 / 1.6.5 / 1.6.6 / 1.6.10 (latest upstream 1.6.12) | §2.8 | S0 |
| R10 | Medium | Snapshot layout assumptions: file chosen by size versus the documented recency; five layouts in lab docs; the lab Postgres branch changes the artifact type; one break already recorded | `cognee_client.py:212`; §2.4 | S2 |
| R11 | Medium | Promotion is a single human decision with no evaluation gate; the mirror skips silently on a blank tag | `mirror-cognee-graph/action.yml:66-73`; `README.md:97` | S5 |
| R12 | Medium | Personal-data path: lab feedback free text goes to `corrections` with no review step and the Publish has no dataset filter. In Postgres mode, cognee and the lab app share one database, so a full `pg_dump` would also carry lab users, chats and corrections. The PII guard only blocks `cognee_eval.db`, a file the lab never creates | `lab: main.py:1196-1228`; `lab: docker-compose.platform.yml:96-106`; `lab: .github/workflows/promote-graph.yml:50-55` | S1, S2 |
| R13 | Medium | No pod resources or `securityContext`; the container runs as root; the base image is not digest-pinned | `cognee-eval.yaml`; `cognee-eval/backend/Dockerfile` | S0 |
| R25 | Medium | Two-stage generation (advisor LLM over cognee-eval LLM): double latency and cost, compounding paraphrase, run-level grounding only, attribution hard to measure | `agent.py:385-418, 518-530`; `cognee_client.py:255-294` | S6 |
| R26 | Medium | Since #442 a tenant can route registry LLM calls to its own provider, but the Act tool still sends the query to Thalamus, and the Act answer comes from a different model than the rest of the conversation. The dossier records the registry's model and host but nothing about cognee | commit `80b3ed9d`; `agent.py:176-193`; `cognee_client.py:279-284` | decision |
| R27 | Medium | The mirror reuses any existing tag in the platform package without comparing digests with the source. `docker pull/push` may not preserve the digest or attached attestations. The resolved digest is never committed, so the serving build at a past date cannot be reconstructed. The lab branch mirrors in the opposite direction | `mirror-cognee-graph/action.yml:82-103`; §2.4 | S2 |
| R28 | Medium | Liveness and readiness share `/health`, so a bad snapshot causes restarts roughly every 5 minutes instead of a stable NotReady. The kind default (`COGNEE_READONLY=true`, blank tag) yields a StatefulSet that neither serves nor ingests | `cognee-eval.yaml:53-67, 72-135`; `.env.example:205, 224` | S0 |
| R29 | Medium | The runtime pins only `cognee==1.6.2`: the `lancedb` range floats, there is no lock file and the base image is unpinned, so a rebuild can change the reader without any graph change. Kuzu upstream is archived, so readers and writers are coupled to cognee's Ladybug releases | `requirements.txt:1`; §2.8 | S0 |
| R34 | Medium | The provision label survives only on the first chunk of each document, so continuation chunks carry no provision identity | `lab: ingest_from_files.py:95-104`; `lab: faq_ingest.py:80-84` | S3 |
| R14 | Low-Med | Default credentials in lab Compose and Helm values and in `backups/README.md` (values not reproduced). Confirm they are not reused in shared environments, and rotate them | `lab: platform/docker-compose.platform.yml`; `lab: k8s/helm/ai-test-lab/values.yaml`; `lab: backups/README.md` | — |
| R22 | Low-Med | cognee telemetry is on unless `TELEMETRY_DISABLED` is set to any non-empty value (code-confirmed); it is set in neither repo | upstream `cognee/shared/utils.py`; grep of both repos | S0 |
| R30 | Low-Med | cognee 1.6.2 runs Alembic auto-migrations unless `ENABLE_AUTO_MIGRATIONS=false`. When library paths touch a hydrated relational DB from a newer cognee, the unknown head may fail them or the migrations may write. A runtime on 1.6.11 or later would try to re-embed bge-small-built datasets. `[A]`, verify with D12 | upstream `cognee/modules/migrations/startup.py` @ v1.6.2; 1.6.11 release notes | S0 |
| R31 | Low-Med | Unbounded routes: `/graph/raw` returns the whole graph unpaginated. `/graph/viz` loads `vis-network` from unpkg with no version or SRI and inlines node names with `json.dumps` (no `</` escaping). `/v1/evaluate` has no input-length or rate limit | `routers/graph.py:64-144`; `schemas/__init__.py:9-10` | S3 |
| R32 | Low-Med | Lab evaluations do not transfer to the serving path: different `top_k` (12 vs 5), prompt and retrieval API, and a judge from the same family as the answer model | `lab: judge_loop.py:680-686`; §2.9 | S4 |
| R15 | Low | Docs claim a committed default `graphImage` that the chart does not set; a blank tag yields a StatefulSet, not a frozen graph | `k8s/ocm/manifests.yaml:89-93`; `values.yaml:128-136`; `mirror-cognee-graph/action.yml:69` | S0 |
| R16 | Low | README says the platform "always" runs a pinned graph and tells readers to edit `values-kind.yaml`; the chart and Makefile support the fallback | `cognee-eval/README.md:4, 83-87`; `values-kind.yaml:47-50` | S0 |
| R17 | Low | Manifest field `source_doc_sha256` means the archive hash in the workflow but the source-document hash in CLAUDE.md; `archive_sha256` duplicates it | `promote-graph.yml:72-98` | S2 |
| R18 | Low | `COGNEE_DATA_PATH` is described as "where Cognee stores its databases"; in code it is the app DB and path-lookup root. cognee's own roots come from `SYSTEM_ROOT_DIRECTORY`/`DATA_ROOT_DIRECTORY` (R24) | `cognee-eval/CLAUDE.md`; `cognee_client.py:145-150` | S0 |
| R19 | Low | Stale docs: `/health` "reports PDF mount status"; `/graph/stats` described as counts; `?type=` is an LLM query | `main.py:106-113`; `cognee_client.py:228-252` | S0 |
| R20 | Low | Test mocks hide the real `recall`/`answer_question` and the read-only startup | `tests/e2e/conftest.py` | S3 |
| R33 | Low | cognee docs show `COGNEE_READ_ONLY` in a deployment example, but no cognee code reads it. Do not adopt it as a safety control; the platform's `COGNEE_READONLY` is its own app flag | §4.1 | — |

### 3.4 Privacy, security and legal flags (consult the owners; not decided here)

- **Personal data in snapshots and logs** (R12, R23, R35). Involve the **Data Privacy Officer** before the next Publish. The same applies before sending gold items or production traces to any external judge or SaaS.
- **Act-tool data flow under a tenant's own LLM provider** (R26) is a product and privacy decision. Involve the Data Privacy Officer.
- **Telemetry** (R22): confirm with security and privacy what the library sends from a pod that handles legal text, then disable it.
- **Credentials in lab docs and values** (R14): treat as exposed to anyone with repo access; rotate if reused.
- **Licences of external benchmarks and tools** (§8): the facts listed here are not legal advice; confirm with Legal before reuse.
- **Legal content:** verification of the Act text, gold labels and outputs belongs to Legal and Compliance, not to tooling.

---

## 4. Good practice from cognee and its ecosystem

> **Key points.** cognee documents the snapshot-reader pattern used here, so keep it. Its eval framework is a good design reference but has no regression gate. Few credible third-party projects run cognee in production. The most transferable lessons are **refuse mismatched embedders** and **pin, then contract-test**. Independent studies put cognee's graph completion below plain RAG, which supports chunk retrieval as the measured baseline.

### 4.1 cognee's own guidance versus this setup

| Practice (cognee docs, read 2026-12-07) | This setup | Verdict `[A]` |
|---|---|---|
| One writer runs `remember()` and publishes a snapshot; many read-only readers pull it at startup; benchmark snapshot size because it drives cold start ([deployment options](https://docs.cognee.ai/how-to-guides/cognee-sdk/deployment/deployment-options.md)) | Lab writer, platform read-only Deployment | **Aligned** (no cold-start benchmark) |
| Embedded Ladybug is rated "Production use: No": one writer, one machine, no replication, "not suitable for concurrent use" ([graph stores](https://docs.cognee.ai/setup-configuration/graph-stores)) | Read-only reader; the writer is offline | **Acceptable** under snapshots; see triggers in §7.5 |
| "Typical production shape": Postgres/RDS; pgvector, Qdrant, Pinecone or Chroma; Neo4j or the FalkorDB adapter | Not used | Not needed for a read-only static corpus |
| The `postgres_demo` graph adapter is "Demo in core" | Lab Compose and the lab Helm branch use a Postgres graph | **Misaligned** for lab builds |
| Pin cognee per environment, run migrations before deploying the writer, test restore on every release | Four versions in play, no restore test | **Misaligned** (R9, R21) |
| Rebuild collections when the embedding dimension, distance metric or metadata schema changes; set `EMBEDDING_DIMENSIONS` explicitly (a mismatch is fatal in the embedding worker since 1.6.8) | Three embedders; lab Helm sets no dimension | **Misaligned** (R3) |
| `TELEMETRY_DISABLED`: any non-empty value disables telemetry (code-confirmed, also dlt telemetry since 1.6.8) | Unset | **Open** (R22) |
| `COGNEE_READ_ONLY` appears only in a docs YAML example; no code reads it | The platform uses its own `COGNEE_READONLY` | **Do not rely on it** (R33) |
| Native tracing (`COGNEE_TRACING_ENABLED`) and `LLM_CALL_CAPTURE_ENABLED` (model, stage, tokens, timing as JSONL) | None | **Candidate**: record build cost in the manifest; trace the writer |
| Edge evidence / `include_references=True` (document title and URL since 1.6.8); `/api/v1/provenance` | Bypassed by direct LanceDB recall | Usable only with answer-path option C (§7.3) |
| Eval framework: retrieval-context metrics separate from answer metrics; a score and a reason per item | None | **Borrow the design** (§6), not the tooling (§4.3) |

### 4.2 Release notes that affect this setup

| Release | Change | Why it matters here `[A]` |
|---|---|---|
| 1.6.3 | `Timestamp` nodes for dates; `TEMPORAL` runs hybrid search; first Alembic revision after 1.6.2 | Graph shape and relational schema differ from 1.6.2 |
| 1.6.5 | `CYPHER` and `NATURAL_LANGUAGE` search off by default; `BROAD` added; triplet embedding removed | Lab Helm builder |
| 1.6.6 | `SUMMARY_METHOD` default changed; with no usable LLM key, `recall()` returns the assembled prompt instead of chunks; a migration drops `run_info` (its downgrade restores nothing) | Lab Compose builder |
| 1.6.8 | **Ladybug 0.19.0 → 0.22.3** (opens older stores in place, not the reverse); ontology grounding on by default; `include_references` adds title and URL; provenance API | First builder whose graph files a 1.6.2 reader may be unable to open |
| 1.6.9 | pgvector ≥ 0.7.0; JSON-schema graph models | Lab Postgres builds |
| 1.6.10 | LLM call capture schema v2 | Unmerged lab branch |
| 1.6.11 | Keyless local embedding default → `pplx-embed-v1-0.6b` (1024) with a **re-embed data migration** | A runtime on 1.6.11 or later with auto-migrations could rewrite a bge-small snapshot (R30) |
| 1.6.12 (2026-12-04) | New Alembic revision; databases on object stores limited to LanceDB or server DBs; LoCoMo/BEAM reports added to CI (output check, **no accuracy gate**) | Latest upstream |

Source: the [cognee changelog](https://docs.cognee.ai/changelog.md), which stops at 1.6.11, and the [GitHub releases](https://github.com/topoteretes/cognee/releases), read on 2026-12-07.

### 4.3 How others use cognee — and what transfers

[GitHub dependents](https://github.com/topoteretes/cognee/network/dependents) lists about 193 repositories, but only a handful of third-party ones are popular. Most integrations are maintained by the cognee team.

| Project | Signal | Pattern | Lesson for us |
|---|---|---|---|
| [superlinked/sie `sie_cognee`](https://github.com/superlinked/sie/blob/main/integrations/sie_cognee/README.md) | ~3.6k★, active | Pins cognee 1.6.7; `SearchType.CHUNKS` **only** (rejects graph completion); SQLite + LanceDB + Ladybug; **refuses to reuse an index with a different embedding model/dimension pair** | The closest analogue to our serving path. Copy the refusal as our parity guard (H6) |
| [cognee-mcp](https://github.com/topoteretes/cognee/tree/main/cognee-mcp) | in core repo | `remember`/`recall`/`forget`; direct, API and cloud modes; client/server test suite covering recall | Test recall end to end against a real store, not mocks (T2) |
| [cognee-integrations](https://github.com/topoteretes/cognee-integrations) | ~113★ | LangGraph, CrewAI, Google ADK, Strands, n8n, Dify ("tested with cognee 1.6.1"), Mastra and others; "CI currently only runs import smoke tests" | Integrations are not a quality signal; we must test our own path |
| [cognee-community](https://github.com/topoteretes/cognee-community) | ~113★ | Graph and vector adapters (Qdrant, Milvus, Memgraph, FalkorDB, …) "outside core's release testing" | Prefer core-tested adapters if we ever graduate (§7.5) |
| [LlamaIndex `llama-index-graph-rag-cognee`](https://github.com/run-llama/llama_index) | inside a ~53k★ repo | add → cognify → search; uses `INSIGHTS`, which no longer exists in `SearchType` | Integration drift is real: **pin, then contract-test** (§5) |
| [future-agi/traceAI `traceai-cognee`](https://github.com/future-agi/traceAI) | ~270★ | Exports cognee's native OTel spans (`COGNEE_TRACING_ENABLED=true`) | An option for tracing the writer and cognee-library paths |
| [NousResearch/hermes-agent cognee plugin](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/cognee.yaml) | large repo; community-tier plugin | Pins cognee 1.6.6; states "cognee sends anonymous telemetry unless TELEMETRY_DISABLED=1" | Disclose and disable telemetry (R22) |

**cognee's own eval framework** ([docs](https://docs.cognee.ai/integrations/eval-framework.md); code in `cognee/eval_framework`; results in [`evals/`](https://github.com/topoteretes/cognee/blob/main/evals/README.md))

- **Design worth borrowing:**
  - four stages: corpus builder → answer generation → evaluation → dashboard;
  - "build once, answer many";
  - correctness/EM/F1 kept separate from context metrics (`contextual_relevancy`, `context_coverage`);
  - a score and a reason per item;
  - mean plus a 95 % bootstrap CI over 10,000 resamples.
- **Pitfalls not to copy:**
  - The bootstrap is **unseeded**, so CI bounds differ between runs.
  - A metric that still fails after 5 retries becomes `None` and is **silently dropped**.
  - The configured judge (`gpt-4o-mini`) reaches only the correctness metric; the context metrics fall back to DeepEval's own default model.
  - The LoCoMo workflow states "This is an output check, not an accuracy threshold" and "There is no accuracy gate" ([workflow](https://github.com/topoteretes/cognee/blob/v1.6.12/.github/workflows/locomo_eval.yml)).
  - Vendor numbers (LoCoMo about 91 %, BEAM 0.79) concern conversational memory and are not baselines for legal text.

### 4.4 Independent evidence on cognee retrieval quality

| Study | Setting | Result | Caveat |
|---|---|---|---|
| [Wolff & Bennati, arXiv 2601.07978](https://arxiv.org/abs/2601.07978) (COMPSAC 2026) | LoCoMo, cognee on Qdrant + Neo4j | cognee 55.3 % ± 3.6 vs 77–81 % for mem0, plain RAG and full context; the gap is attributed to "retrieval incompleteness" | turn-by-turn ingestion may disadvantage cognee; version not stated |
| [Owolabi, SocialMemBench, arXiv 2605.17789](https://arxiv.org/abs/2605.17789) (EACL 2027) | social memory | Mem0, LangMem, Graphiti and cognee all 0.12–0.18 vs 0.35 for uncompressed retrieval | different domain |
| [Sheverev et al., arXiv 2607.16848](https://arxiv.org/abs/2607.16848) | cognee `GRAPH_COMPLETION` | Simple RAG beats cognee by +1.97 (95 % CI +1.29 to +2.65) | the authors propose a competing system |

`[A]` None of these studies uses legal text, and none is decisive for this corpus. Together they argue that **chunk retrieval should remain the measured baseline**, and that any graph-based mode must **win a paired A/B through our own harness** before it reaches production (stage S8). No independent comparison of cognee with LightRAG, HippoRAG or Microsoft GraphRAG was found.

---

## 5. Compatibility contract between the two repos

> **Key points.** Today the platform silently assumes at least eight properties of the artifact, and only one (a readable, non-empty Kuzu graph) is checked before traffic. Make the contract **explicit, versioned and consumer-driven**:
> - the platform owns the spec and a conformance kit;
> - the lab emits a manifest and runs the kit before publishing;
> - the platform re-checks at PR, admission and startup.
>
> The compatibility rule is **FORWARD**: the deployed (older) consumer must be able to read the new artifact, and anything else bumps `format_major` and waits for a consumer release.

### 5.1 The implicit contract today

| # | What the platform assumes | Coded in | If violated | Detected before traffic? |
|---|---|---|---|---|
| 1 | The image contains `/graph.tar.gz` and a `tar` binary | `cognee-eval.yaml:31` | init container fails | yes (pod fails) |
| 2 | The archive root holds `system/databases/…` (`system` + `data` layout) | `cognee_client.py:145-150, 198-206` | Kuzu missing → 503; LanceDB missing → 500 at the first query | partly |
| 3 | LanceDB table `DocumentChunk_text` with a `vector` column and `payload.text` | `cognee_client.py:165-179` | 500 on every query | **no** |
| 4 | Vector width 768 in the embedding space of `snowflake-arctic-embed-m` | `cognee_client.py:24-26, 83-89` | width 384: exception; same width, other model: **silent quality loss** | **no** |
| 5 | A Kuzu file under `*/*.pkl`, `*/*.lbug` or legacy, readable by Ladybug 0.19.0, with table `Node(id, name, type)` and `EDGE.relationship_name` | `cognee_client.py:203-216`; `routers/graph.py:75-86` | 503 at startup | yes |
| 6 | Every chunk comes from text the platform intends to serve as law | nowhere (no filter) | grounding contamination (R23) | **no** |
| 7 | cognee's relational DB is at an Alembic head known to 1.6.2 | cognee-library paths (`cognee.search`) | 500 on `/graph/stats` and `/graph/entities`, or migration writes (R30) | **no** |
| 8 | No personal data in the archive | only `cognee_eval.db` excluded by name, platform fallback path only (`promote-graph.yml:63-70`) | privacy breach (R12) | **no** |

**Artifact-type decision needed now.** The lab branch `fix/cognee-helm-postgres-backends` would publish `pg_dump -Fc` archives. The platform cannot consume them, and a full dump of the shared lab database would also carry lab users and chats (R12). Agree whether the lab keeps a **filesystem-store writer** for publishing (recommended `[O]`, it matches what the platform reads) or whether the platform gets a second consumer, **before** that branch merges.

### 5.2 Contract design (graph artifact spec v1)

**Principles `[O]`**
1. **Consumer-driven**, as in [Pact](https://docs.pact.io/getting_started/how_pact_works): the platform writes down what it needs and ships the check, and the lab runs it. Pact tooling fits a file artifact poorly; the pattern fits well.
2. **FORWARD compatibility**, in [Confluent schema-registry](https://docs.confluent.io/platform/current/schema-registry/fundamentals/schema-evolution.html) terms. A change the deployed consumer cannot read bumps `format_major` ([SemVer](https://semver.org/) MAJOR) and needs a consumer release first.
3. **Three carriers, one truth:**
   - an **embedded `manifest.json`** is the source of truth;
   - **OCI annotations** ([spec](https://github.com/opencontainers/image-spec/blob/main/annotations.md)) allow inspection without a pull;
   - optionally, an **in-toto attestation** over the same JSON makes it tamper-evident (§5.4).
4. **The digest is the identity, the tag is a label.** Deployments, scorecards and evaluations reference the digest.

**Manifest v1** (written by the lab at Publish and validated against a JSON Schema owned by the platform; it extends the platform's existing manifest at `promote-graph.yml:72-98`). Field names borrow from the [ModelPack](https://github.com/modelpack/model-spec) config, [DVC](https://doc.dvc.org/user-guide/project-structure/dvcyaml-files) locks and the [LanceDB embedding registry](https://docs.lancedb.com/embedding).

```json
{
  "contract_version": "1.0.0",
  "format_major": 1,
  "snapshot_id": "eu-ai-act-20261104",
  "created_at": "2026-11-04T09:12:00Z",
  "source": { "repo": "ai-test-lab", "commit": "<sha>", "build_path": "publish|workflow|laptop", "actor": "<ci-or-operator-id>" },
  "producer": {
    "cognee": "1.6.5",
    "cognee_image": "cognee/cognee@sha256:<digest>",
    "ladybug": "0.19.0",
    "lancedb": "<exact version>",
    "lance_data_storage_version": "<e.g. 2.0>",
    "alembic_head": "<revision id>",
    "access_control": false
  },
  "models": {
    "extraction_llm": { "model": "mistralai/Mistral-Small-4-119B-2603", "gateway": "thalamus" },
    "embedding": { "model": "Snowflake/snowflake-arctic-embed-m", "revision": "<model revision>", "dimensions": 768, "distance": "<metric>", "normalized": true }
  },
  "corpus": {
    "act_version": "02024R1689-20260727",
    "source_sha256": "<oj-sha256>",
    "preprocess_commit": "<sha>",
    "documents": 319,
    "chunking": { "chunker": "cognee-default", "per_chunk_provision_label": false }
  },
  "datasets": [
    { "name": "ai_act_v3", "documents": 319, "binding": true },
    { "name": "ai_act_faq", "documents": 60, "binding": false }
  ],
  "excluded_datasets": ["corrections", "approved_corrections", "prod_corrections", "eval_judge_feedback"],
  "stats": { "nodes": 0, "edges": 0, "chunks": 0 },
  "layout": { "root": "system+data", "lancedb": "system/databases/cognee.lancedb", "graph_glob": "system/databases/*/*.lbug" },
  "files": [ { "path": "<relative path>", "sha256": "<sha>", "size": 0 } ],
  "governance": { "approved_feedback_ids": [], "personal_data_review": "<ticket or n/a>", "approver": "<id>" }
}
```

**OCI annotations.** Strings only; consumers ignore unknown keys.
- Standard keys: `org.opencontainers.image.created`, `.source`, `.revision` (lab commit), `.version` (`snapshot_id`), `.title`.
- Custom reverse-domain keys, for example under `com.github.ai-trust-services.cognee-graph.`: `format-major`, `contract-version`, `cognee-version`, `embedding-model`, `embedding-dimensions`, `act-version`, `manifest-sha256`.

**Change classification**

| Change in a new build | Class | Required before promotion |
|---|---|---|
| Embedding model, revision, dimension or distance | **Breaking** (`format_major`+1) | Consumer configuration release; full re-embed; scorecard re-baseline. Never mix models in one index ([Weaviate migration guide](https://docs.weaviate.io/weaviate/tutorials/vectorizer-migration)) |
| Ladybug version different from the runtime's | **Breaking** unless runtime ≥ builder | Align pins first ([Kuzu archived](https://github.com/kuzudb/kuzu); Ladybug follows cognee) |
| Lance data storage version above the runtime's reader | **Breaking** | Upgrade the runtime `lancedb` first ([Lance versioning](https://lance.org/format/file/versioning/)) |
| Alembic head unknown to the runtime | **Breaking** for cognee-library routes | Align the cognee minor version |
| Layout path change, or store backend (filesystem → `pg_dump`) | **Breaking** (new artifact type) | New consumer code |
| Dataset added or removed | Structurally compatible; **content change** | Allowlist review (Legal/Compliance) and scorecard |
| New consolidated Act version | Compatible | Gold refresh and scorecard |
| Chunker, per-chunk labels, extraction model, approved feedback merged | Compatible | Scorecard re-baseline; personal-data review for feedback |

### 5.3 Version policy and current compatibility

**Policy `[O]`:**
- builder and runtime run the **same cognee minor version** and the **exact same Ladybug version**;
- the runtime's `lancedb` reader is at least the writer's storage version;
- all three are pinned in both repos (a constraints file on the platform; the cognee image digest in the lab);
- changing any of them is a coordinated, two-PR change: consumer first, then producer.

| Builder → runtime 1.6.2 | Ladybug | LanceDB | Alembic | Layout | Verdict `[A]` |
|---|---|---|---|---|---|
| Lab Helm 1.6.5 (filesystem stores) | 0.19.0 = 0.19.0 | ranges overlap (exact pins unknown) | 1.6.5 has revisions unknown to 1.6.2 | `system` + `data` | Retrieval and health work; cognee-library routes at risk |
| Lab Compose 1.6.6 / branch 1.6.10 (Postgres) | n/a | n/a | n/a | not a filesystem store | **Not consumable** |
| Lab Helm ≥ 1.6.8 (filesystem, future) | 0.22.3 vs 0.19.0 | `>=0.39` vs a floating range | unknown heads | `system` + `data` | **Likely incompatible**: Kuzu open fails, `/health` 503 |

### 5.4 Verification chain

```mermaid
flowchart LR
  subgraph LAB2["ai-test-lab"]
    P1["build snapshot<br/>pinned cognee, embedder, LLM"]
    P2["emit manifest.json<br/>+ OCI annotations"]
    P3["run conformance kit<br/>owned by the platform"]
    P4["publish, record digest<br/>optional: attest"]
    P1 --> P2 --> P3 --> P4
  end
  subgraph PCI["ai-trust-platform CI"]
    M1["mirror: copy by digest<br/>assert source = destination"]
    M2["graph bump PR<br/>commit digest + tag"]
    M3["required checks<br/>conformance + scorecard"]
    M1 --> M2 --> M3
  end
  subgraph CL["cluster"]
    K1["admission, optional<br/>verify signature + attestation"]
    K2["init: verify archive sha256<br/>against manifest"]
    K3["startup guards<br/>versions, parity, counts, datasets"]
    K4["/v1/graph/info<br/>graph tag on every answer"]
    K1 --> K2 --> K3 --> K4
  end
  P4 --> M1
  M3 --> K1
```

| # | Check | Runs where | Tooling | Blocks |
|---|---|---|---|---|
| V1 | Producer self-check: manifest complete and schema-valid, dataset allowlist respected, no excluded datasets or personal-data files, file hashes recorded | lab Publish and CI | small script + JSON Schema | publish |
| V2 | **Conformance kit**, platform-owned and run with the platform's pinned libraries (`cognee-eval/contract/check_snapshot.py`, shipped as a container image the lab pulls):<br/>• opens LanceDB, checks table, columns, vector width and `embedding_functions` schema metadata if present<br/>• opens Ladybug read-only, checks `Node`/`EDGE`, compares counts with the manifest<br/>• lists distinct documents and node sets<br/>• runs a **golden retrieval fingerprint**: stored query vectors → expected top-k provisions, with no network | lab before publish; platform graph-bump PR | pytest-style script | publish / merge |
| V3 | Mirror by digest: `crane copy`, `oras cp`, `skopeo copy` or `docker buildx imagetools create` (each preserves the manifest digest, unlike pull and push), then assert destination digest = source digest, and **fail closed** when the manifest or annotations are missing | platform CI | [crane](https://github.com/google/go-containerregistry/blob/main/cmd/crane/README.md), [ORAS](https://oras.land/docs/), [skopeo](https://github.com/containers/skopeo) | deploy |
| V4 | The digest is committed next to the tag (`COGNEE_GRAPH_DIGEST` in `k8s/env/<cluster>/.env`); bumps arrive as PRs with required checks (V2 and the scorecard) | platform PR | [Renovate regex manager](https://docs.renovatebot.com/modules/manager/regex/) or a small workflow | merge |
| V5 | *Phase 2:* signed provenance and a custom predicate over `manifest.json` | lab CI; verified in the platform PR | [`actions/attest`](https://github.com/actions/attest) + [`gh attestation verify`](https://cli.github.com/manual/gh_attestation_verify), or [`cosign attest`](https://github.com/sigstore/cosign/blob/main/doc/cosign_attest.md) | merge |
| V6 | *Phase 2:* admission verification of the graph image's signature and attestation conditions | cluster | [Kyverno `verifyImages`](https://release-1-18-0.kyverno.io/docs/policy-types/cluster-policy/verify-images/sigstore/) or [Sigstore policy-controller](https://docs.sigstore.dev/policy-controller/overview/) | pod admission |
| V7 | Startup guards: manifest present, archive hash, versions, embedder parity, allowlisted datasets only; expose all of it on `/v1/graph/info` | cognee-eval | app code (§7.4 H5–H7) | readiness |

Notes:
- GHCR support for the OCI 1.1 referrers API, which cosign v3 bundles rely on, is unverified (D13). GitHub's own attestation store avoids that dependency.
- [Flux `OCIRepository` verification](https://fluxcd.io/flux/components/source/ocirepositories/) covers artifacts Flux fetches itself, not the init-container image.

### 5.5 Packaging evolution (optional, later)

- **Kubernetes image volumes** (`volumes[].image`, KEP-4639) are GA and on by default in Kubernetes 1.36, according to the [Kubernetes docs](https://kubernetes.io/docs/tasks/configure-pod-container/image-volumes/) read on 2026-12-07. [Gardener](https://gardener.cloud/docs/gardener/shoot-operations/supported_k8s_versions/) supports 1.33–1.37.
  - This removes the untar step and the emptyDir: the snapshot is mounted read-only, and the digest is the volume.
  - Requires the snapshot files to be unpacked in the image layer (`FROM scratch` + `COPY snapshot/ /`), and testing LanceDB and Ladybug on a read-only filesystem (D14). Open SQLite with `immutable=1` ([SQLite URI docs](https://www.sqlite.org/uri.html)); check the node containerd version (D15).
- **ModelPack and KitOps** standardise OCI packaging for models and datasets. Borrow their field names; a migration is not justified for one artifact.

### 5.6 Ownership

| Item | Owner `[O]` | Consulted |
|---|---|---|
| Contract spec, JSON Schema, conformance kit, compatibility matrix | platform (consumer-driven) | lab |
| Manifest emission, producer self-check, dataset allowlist enforcement at build | lab | platform |
| Which datasets are servable as law | Legal / Compliance | both |
| Gold set content and verification | platform maintains; Legal / Compliance verify | lab (seeds) |
| Promotion decision (graph bump PR approval) | platform owner + a second approver | lab |
| Personal-data review before Publish | lab owner | Data Privacy Officer |

---

## 6. Accuracy: how to evaluate and test the brain

> **Key points.** Measure **what users hit**: the platform's serving path, per graph digest. Score retrieval deterministically wherever possible (provision ids recovered through the graph, ranx), judge answers with a calibrated model from a different family, compare candidates *paired* against the deployed baseline, and keep humans (Legal/Compliance) as the only source of legal truth.

### 6.1 What accuracy means here

Decision of 2026-11-23: **retrieval plus grounded answers**. Graph-structure quality is out of scope while serving does not traverse the graph (Appendix E). Layer L0 is added in v2 because an artifact that breaks the contract makes every other number meaningless.

```mermaid
flowchart LR
  ART["graph artifact"] --> M0["L0 Artifact<br/>conformance, parity, counts"]
  Q["gold question"] --> E["embed<br/>query vector"]
  E --> S["search<br/>top-k chunks"]
  S --> A["answer<br/>LLM over first 5 passages"]
  S --> M1["L1 Retrieval<br/>hit@k, recall@k, MRR, purity"]
  A --> M2["L2 Grounding<br/>faithfulness, misgrounding, abstention"]
  A --> M3["L3 Correctness<br/>propositions, forbidden claims"]
  E --> M4["L4 Operations<br/>latency, tokens, errors"]
  S --> M4
  A --> M4
  M0 --> SC["scorecard per graph digest"]
  M1 --> SC
  M2 --> SC
  M3 --> SC
  M4 --> SC
```

### 6.2 Test strategy: a test pyramid for the brain

```mermaid
flowchart TB
  T7["T7 Production monitoring<br/>nightly canary, span attributes, drift"]
  T6["T6 Advisor end-to-end<br/>citations survive the advisor"]
  T5["T5 Answer evaluation<br/>/v1/evaluate + judge, Langfuse experiment"]
  T4["T4 Retrieval evaluation<br/>gold qrels, ranx, cached query vectors"]
  T3["T3 Contract conformance<br/>candidate snapshot vs spec, offline"]
  T2["T2 Component<br/>real LanceDB + Ladybug on a mini snapshot"]
  T1["T1 Unit<br/>gap rule, parsing, normaliser, manifest schema"]
  T7 --- T6 --- T5 --- T4 --- T3 --- T2 --- T1
```

Higher levels are fewer, slower, costlier and noisier; lower levels are more numerous, fast and deterministic.

| Level | Proves | Data | LLM | Deterministic | When | Tooling |
|---|---|---|---|---|---|---|
| T1 Unit | gap rule, payload parsing, provision normaliser, manifest validation | none | no | yes | every PR (existing unit gate) | pytest |
| T2 Component | the real `recall()` (embedding replaced by stored vectors), `consistency_check()`, `/v1/graph/*`, read-only startup; **closes R20** | a mini snapshot of about 10 provisions, built once by a script with the pinned cognee | no | yes | every PR (existing e2e gate) | pytest with real `lancedb` and `ladybug` |
| T3 Conformance | the candidate meets the contract (§5.4 V2) | candidate image | no | yes | lab publish; platform graph-bump PR | conformance kit |
| T4 Retrieval | the right provisions are retrieved | gold questions + qrels; **query vectors cached per embedder** in the repo | no (vectors cached) | yes for a fixed embedder | graph-bump PR; nightly | [ranx](https://github.com/AmenRa/ranx) |
| T5 Answer | grounded, correct, abstains correctly | gold set via `/v1/evaluate` | answer + judge | no, so repeat runs | `cognee-score` label; graph-bump PR | Langfuse experiments + custom evaluators |
| T6 Advisor E2E | Act citations survive the advisor's second hop and filter | a subset | yes | no | before release | pattern of `tests/langfuse_benchmark/` |
| T7 Monitoring | no drift in production | golden subset + span attributes | yes | — | nightly / continuous | scheduled workflow + Langfuse |

`[O]` **Cached query vectors** make T4 free and offline: CI needs no Thalamus credentials, and the result is exactly reproducible. Re-embedding one canary question nightly and comparing it with its cached vector (cosine below 0.999 → alert) also detects a **silent embedder change behind the gateway**.

### 6.3 Metrics

| Layer | Metric | Definition | Ground truth | Borrowed from |
|---|---|---|---|---|
| L0 | conformance, parity, count deltas | §5.4 V2, V7 | manifest | — |
| L1 | `hit@k` (k = 1, 3, 5, 10), `recall@k`, `MRR`, `nDCG@10`, at a **loose** level (article) and a **strict** level (paragraph) | an expected provision appears in the top-k | provision qrels | [ranx](https://github.com/AmenRa/ranx); reference normalisation from the [EU AI Act benchmark 2026](https://github.com/regenold-GmbH/eu-ai-act-benchmark-2026); [BEIR](https://github.com/beir-cellar/beir) qrels format |
| L1 | retriever claim recall | share of gold propositions entailed by the retrieved passages; needs no provision ids | propositions | [RAGChecker](https://github.com/amazon-science/RAGChecker) |
| L1 | **dataset purity** | share of retrieved passages from allowlisted, binding datasets | manifest | new (R23) |
| L2 | faithfulness; self-knowledge | answer claims supported by the 5 passages actually given; claims not from the passages | judge | [RAGAS](https://docs.ragas.io/en/stable/concepts/metrics/available_metrics/), RAGChecker |
| L2 | **misgrounded rate** | the answer cites or relies on a provision that does not support the claim | judge + qrels | [Magesh et al.](https://arxiv.org/abs/2405.20362) |
| L2 | abstention: 2×2 table (should answer or abstain × did answer or abstain), abstention P/R, false-refusal rate, error among answered vs coverage | — | `expected_answer_mode`, false-premise items | [SQuAD 2.0](https://arxiv.org/abs/1806.03822); selective QA ([Kamath et al.](https://aclanthology.org/2020.acl-main.503/)) |
| L3 | proposition (claim) recall; forbidden-conclusion rate; contradiction class (no difference, excess, excess with contradiction, contradiction) | — | propositions, forbidden conclusions | RAGChecker; [BenchmarkQED](https://github.com/microsoft/benchmark-qed) assertions; [RTR](https://www.rtr.at/rtr/service/ki-servicestelle/chat/technical-documentation.en.html) four classes |
| L4 | latency p50/p95 per stage, tokens, error rate | — | logs (H8) | — |

**Retrieval ground truth without provision ids on passages** (use the best available; every scorecard states its mode):
1. **Graph-join mode** `[A]`, verify with D2: LanceDB row id → Kuzu `DocumentChunk` → its document → file stem (`article-26`). Exact at article level and needs no lab change.
2. **Span mode** ([LegalBench-RAG](https://github.com/ZeroEntropy-AI/legalbenchrag)): expected provisions are character spans of the consolidated text, and a passage counts when its normalised text overlaps a span. Paragraph-level, and it survives re-chunking between builds.
3. **Lexical-anchor mode** (v1 proposal): an anchor phrase found in the passage text. A crude fallback only.

`[A]` The 339-scenario classification F1 stays a downstream business KPI, reported alongside but **never attributed to cognee**.

### 6.4 Gold set

**Item schema** (JSONL, versioned in this repo)

```json
{
  "id": "G-0001",
  "question": "…",
  "type": "article_lookup | multi_provision | definition | obligation_scope | out_of_scope | false_premise | faq_nonbinding",
  "query_type": "local | multi_hop | global",
  "cluster": "art-6-annex-iii",
  "expected_provisions": ["Art. 6(1)", "Annex III(4)"],
  "expected_spans": [{ "doc": "02024R1689-20260727", "start": 0, "end": 0 }],
  "atomic_propositions": ["…"],
  "forbidden_conclusions": ["…"],
  "expected_answer_mode": "answer | abstain | partial",
  "critical": false,
  "split": "dev | heldout",
  "visibility": "open | hidden",
  "review_status": "DRAFT | IN_REVIEW | HUMAN_VERIFIED",
  "verified_by_role": "legal | compliance | null",
  "verified_on": "YYYY-MM-DD | null",
  "corpus_version": "02024R1689-20260727",
  "gold_version": 1,
  "origin": { "repo": "ai-test-lab", "commit": "<sha>", "id": "EUAI-ADV-001" }
}
```

**Seeds** (pinned by commit, never edited in place)

| Source | Items | State | Notes |
|---|---|---|---|
| `lab: rag-service/app/eval/questions.json` | 40 (17 dev / 23 held-out) | 15 `gold_reviewed`; no review lifecycle | expected articles, keywords, gold summary |
| `lab: …/questions_revised.json` | 25 (17 / 8) | all `review_status: pending` | best structured seed: mandatory/conditional provisions, forbidden claims |
| `lab: …/benchmarks/eu_ai_act_advanced_v1` | 100, all held-out; 327 propositions | `gold_status` 97 `DRAFT` / 3 `PENDING_SOURCE_BOUNDARY_REVIEW` | `required_articles`, propositions, forbidden conclusions; suites A/B/C |
| *External candidate:* [EU AI Act benchmark 2026](https://arxiv.org/abs/2611.04546) ([repo](https://github.com/regenold-GmbH/eu-ai-act-benchmark-2026)) | 110 expert-curated | code and annotations Apache-2.0 per the repo; scope as of 2026-05-01; **no unanswerable items** | an external held-out set after a licence check with Legal (D16) |

**Rules `[O]`**
- **At least 15 % out-of-scope, near-miss and false-premise items.** Without them neither abstention nor `knowledge_gap` can be evaluated; Magesh et al. used 22 false-premise queries out of 202.
- **A hidden half** (`visibility: hidden`) that graph builders never see, following the Austrian regulator's chatbot evaluation ([RTR](https://www.rtr.at/rtr/service/ki-servicestelle/chat/technical-documentation.en.html)).
- **Held-out items are never used for tuning** (thresholds, prompts, `top_k`, chunking).
- **Cluster labels** (article family) on every item, so standard errors can be clustered ([Miller 2024](https://arxiv.org/abs/2411.00640)). **Query-type tags** (local, multi-hop, global) are reported separately ([BenchmarkQED](https://github.com/microsoft/benchmark-qed)).
- Bump `gold_version` on any edit and re-baseline; refresh when `corpus_version` changes.
- **Verification** (`DRAFT → IN_REVIEW → HUMAN_VERIFIED`) is done by Legal or Compliance and recorded with role and date.
- **Resolution `[A]`:** a proportion near 0.8 has a 95 % half-width of about ±7.8 pp at N = 100, ±6.6 pp at N = 140 and ±3.9 pp at N = 400. With about 165 seed items, absolute numbers detect only coarse changes; paired comparison on the same items is tighter, and that is what the relative gate uses.

### 6.5 LLM judge: design and calibration

- **A different model family** from the answer model (self-preference bias: [Panickssery et al.](https://arxiv.org/abs/2404.13076)). It must be available through Thalamus; choosing it is an open decision (§1.5).
- **Reference-guided and pointwise:** judge against the gold propositions with a **binary verdict per criterion**, as in the EU AI Act benchmark 2026 (3 runs at low temperature; a human agreed with 50 of 50 sampled verdicts). Reference guidance sharply reduces grading failures ([Zheng et al.](https://arxiv.org/abs/2306.05685)).
- **Never give the judge more context than the answer model.** For faithfulness, give exactly the 5 passages it received.
- **Avoid pairwise win rates.** Two identical systems scored 90 % vs 10 % under the usual pairwise protocol ([Zeng et al.](https://arxiv.org/abs/2506.06331)). If pairwise judging is unavoidable, score both orders and allow ties.
- **Calibration:** collect at least 50, ideally several hundred, Legal-verified verdicts. Report the agreement (Cohen's κ) and correct the judge's bias with prediction-powered inference, as in [ARES](https://github.com/stanford-futuredata/ARES). Until then judge metrics are **advisory**.
- **Pin and record** the judge model id, prompt SHA-256 and number of repeats in every scorecard.

### 6.6 Scorecard, run protocol and statistics

```json
{
  "schema_version": 2,
  "graph": { "tag": "eu-ai-act-20261104", "digest": "sha256:…", "manifest_sha256": "…", "contract_version": "1.0.0" },
  "serving": { "cognee_eval_image": "…@sha256:…", "answer_model": "…", "query_embedder": "…", "top_k": 10, "passages_used": 5, "dataset_filter": ["ai_act_v3"] },
  "judge": { "model": "…", "prompt_sha256": "…", "repeats": 3 },
  "gold": { "version": 1, "langfuse_dataset_version": "…", "n_total": 0, "n_verified": 0, "n_hidden": 0, "retrieval_mode": "graph-join | span | lexical-anchor" },
  "run": { "answer_runs": 3, "started_at": "…", "workflow_run": "…" },
  "metrics": {
    "hit@5_loose": { "all": 0.0, "verified_only": null, "ci95": [0.0, 0.0] },
    "mrr": { "all": 0.0 },
    "dataset_purity": { "all": 1.0 },
    "faithfulness": { "all": 0.0, "advisory": true },
    "abstention": { "tp": 0, "fp": 0, "fn": 0, "tn": 0 },
    "latency_p95_ms": { "retrieve": 0, "answer": 0 }
  },
  "flips": { "critical_pass_to_fail": [] },
  "baseline": { "tag": "eu-ai-act-20261030", "digest": "sha256:…", "delta": { "hit@5_loose": 0.0 }, "verdict": "pass | warn | block" }
}
```

- **Determinism.** Retrieval is deterministic for a fixed embedder and snapshot. The answer call sets no temperature (`cognee_client.py:279-284`), so run the answer stage 3 times, or add a harness-only `temperature: 0`.
- **A/A noise floor.** Before any gate is active, run the baseline against itself (answers × 3, judge × 3) and set every tolerance to at least twice the observed spread.
- **Paired tests.**
  - Exact McNemar on per-item pass/fail ([Dietterich 1998](https://mlanthology.org/neco/1998/dietterich1998neco-approximate/)).
  - ranx `compare()` with a Fisher randomisation test for retrieval metrics.
  - A **seeded** paired bootstrap for continuous metrics; cognee's own bootstrap is unseeded.
  - Standard errors clustered by article family ([Miller 2024](https://arxiv.org/abs/2411.00640)).
- **Report twice:** every number for all items and for `HUMAN_VERIFIED` items only, with counts. **Count and report** failed evaluations instead of dropping them; cognee's framework drops them silently.

### 6.7 Gate policy (relative now, absolute later)

| Rule | Kind | Applies to | Effect |
|---|---|---|---|
| Missing manifest, conformance failure, parity failure | hard | always | **block** |
| Dataset purity below 100 % allowlisted | hard | all items | **block** |
| Deterministic retrieval metrics regress by more than δ with a significant paired test | hard | all items | **block** |
| Any `critical` item flips from pass to fail | hard | all items | **block** (override only with a recorded approval) |
| Judge metrics regress by more than max(δ, 2 × A/A spread) and the paired CI excludes 0 | soft | all items | **warn**; becomes block after calibration (§6.5) |
| Absolute thresholds | hard | `HUMAN_VERIFIED` only, once at least 100 items with at least 10 per type exist | inactive until then; values set from the verified baseline |

Starting δ `[O]` (tune after A/A): `hit@5` 3 pp · `mrr` 0.03 · faithfulness 3 pp · abstention accuracy 5 pp · `latency_p95` +25 %.

### 6.8 Where things live and which tools

```text
tests/cognee_benchmark/
  README.md                      # how to run, how to read a scorecard
  benchmark.py                   # click CLI, modelled on tests/langfuse_benchmark/benchmark.py
  gold/gold_v1.jsonl             # seeded from ai-test-lab @ <sha>; schema in SCHEMA.md
  gold/qrels_v1.json             # BEIR/TREC-style qrels, loose and strict levels
  gold/embeddings/<embedder>.npy # cached query vectors -> offline T4
  scorecards/<graph-tag>.json    # committed per graph tag = gate source of truth
  approved-baseline.json         # per-item verdicts from a reviewed run, never from the candidate
cognee-eval/contract/
  SPEC.md                        # the contract of section 5
  manifest.schema.json
  check_snapshot.py              # conformance kit (T3), pinned to the runtime libraries
cognee-eval/backend/tests/fixtures/mini_snapshot/   # T2
.github/workflows/cognee-scorecard.yml               # label "cognee-score"; required check on graph bumps
```

- [F] **Pattern to copy:** `tests/langfuse_benchmark/benchmark.py` is a `click` CLI. It logs in over OIDC, drives the deployed namespace with `httpx`, creates a Langfuse dataset and calls `run_experiment`; `langfuse-benchmark.yml` is label-triggered and posts a PR comment.
- **Minimal tool stack `[O]`:**
  - **Langfuse** (already in use) with [`langfuse/experiment-action`](https://github.com/langfuse/experiment-action): dataset-version pinning, a `RegressionError` gate, PR comments, and the [approved-baseline pattern](https://langfuse.com/docs/evaluation/experiments/experiments-ci-cd). Check compatibility with the self-hosted Langfuse instance first.
  - **ranx** for retrieval metrics and paired tests.
  - **RAGAS** metrics, or small custom evaluators implementing RAGChecker's claim definitions over our propositions.
  - A thin **stats module** (scipy/statsmodels) for McNemar, the seeded bootstrap, clustered standard errors and the A/A floor.
  - **Avoid** SaaS-bound baselines (DeepEval with Confident AI) and source-available licences (Arize Phoenix, Elastic License 2.0) unless Legal clears them.
- [O] Langfuse naming: dataset `cognee-gold-v<N>`, experiment `cognee-<graph-tag>-<timestamp>`, one score per item per metric, and `LANGFUSE_TRACING_ENVIRONMENT` = the namespace.

### 6.9 Production monitoring

| Signal | How | Alert when |
|---|---|---|
| Nightly golden subset on `ai-trust-main` | scheduled workflow runs the held-out *verified* subset and diffs it against the committed scorecard | any block-level regression |
| Embedder drift canary | re-embed one canary question and compare it with its cached vector | cosine below 0.999, i.e. the gateway model changed |
| Live dataset purity | top-k document names on live traffic checked against the allowlist (from H8 logs) | any non-allowlisted passage served |
| Advisor span attributes | `graph_tag`, top-1 `_distance`, `knowledge_gap`, `act_grounded` on the `search_eu_ai_act` span (opt-in `ADVISOR_TRACING`) | gap rate or distance distribution drifts from the baseline |
| Gold-free quality | the TruLens [RAG triad](https://www.trulens.org/getting_started/core_concepts/rag_triad/) (context relevance, groundedness, answer relevance) on a sample, advisory | sustained drop; consult the Data Privacy Officer before judging real user questions |
| Drift triggers | Act consolidated version, gateway model or embedder, cognee minor version | any trigger forces a re-score and a gold-version review |

### 6.10 Measurement pitfalls

- Measuring the lab path instead of the serving path (R32); copying the lab's `retrieval_recall` (R1).
- Letting the judge see more context than the answer model, or using the same model family.
- Pairwise win-rate judging without order swapping.
- Treating `DRAFT` gold as truth in an absolute gate.
- Attributing classification F1 to cognee.
- Re-baselining silently when gold, corpus or embedder changes; caching query vectors across an embedder change.
- Unseeded resampling, and silently dropped failed items.

---

## 7. Target architecture and roadmap

### 7.1 Principles `[O]`

1. A graph build is an **immutable, self-describing, digest-addressed artifact**.
2. The hand-off is a **versioned, consumer-driven contract**, checked on both sides.
3. **Nothing is promoted without being measured against what it replaces.**
4. **Every answer is traceable to a graph build.**
5. Serving **fails closed** on any build/runtime mismatch.
6. **Only reviewed, binding text grounds an answer presented as law.**
7. **Humans verify legal ground truth; automation only compares.**
8. **Surgical stages:** each step is independently shippable and reversible.

### 7.2 Target flow

```mermaid
flowchart LR
  subgraph B["Build - ai-test-lab"]
    B1["ingest with pinned cognee version,<br/>embedder and LLM"]
    B2["emit manifest.json into the image<br/>and OCI annotations"]
    B3["run platform conformance kit"]
    B4["publish cognee-graph:TAG<br/>record the digest"]
    B1 --> B2 --> B3 --> B4
  end
  subgraph C["Candidate check - ai-trust-platform on ai-trust-test"]
    C1["mirror by digest<br/>deploy candidate read-only"]
    C2["startup guards<br/>manifest, parity, datasets, counts"]
    C3["harness runs the gold set<br/>against /v1/evaluate"]
    C4["scorecard JSON<br/>plus Langfuse experiment"]
    C1 --> C2 --> C3 --> C4
  end
  subgraph G["Gate - pull request"]
    G1["paired comparison vs deployed baseline<br/>relative gate blocks regressions"]
    G2["absolute thresholds<br/>HUMAN_VERIFIED items only, later"]
    G3["PR bumps digest + tag for ai-trust-main<br/>and commits the scorecard"]
    G1 --> G3
    G2 --> G3
  end
  subgraph R["Run - ai-trust-main"]
    R1["serves the pinned digest"]
    R2["every evaluation stamped with graph tag"]
    R3["nightly golden-subset canary<br/>drift alert"]
    R1 --> R2 --> R3
  end
  B4 --> C1
  C4 --> G1
  G3 --> R1
```

### 7.3 Answer-path options

| | **A. Two hops** (today) | **B. Context-only tool** (recommended to trial) | **C. cognee native search** |
|---|---|---|---|
| Flow | advisor LLM → cognee-eval answers with the Thalamus LLM → advisor LLM rephrases | new `POST /v1/retrieve` returns passages with provision ids; the advisor LLM answers once | cognee-eval calls `cognee.search` (`CHUNKS`, `CHUNKS_LEXICAL`, `HYBRID_COMPLETION` or `GRAPH_COMPLETION` with `include_references`) |
| LLM calls per Act query | 2 | 1 | 1 or more |
| Act citation grounding | run-level | **per citation**, the same mechanism the advisor already applies to system documents (`agent.py:518-540`) | per reference |
| Follows a tenant's own LLM provider | no | **yes** | no |
| Prerequisites | none | provision ids (D2, H10); new route; advisor change behind a flag | a snapshot with a dataset registry the runtime can read; version alignment (R21) |
| Measurement | harness at `/v1/evaluate` | L1 at `/v1/retrieve`; L2/L3 at the advisor (T6) | the same harness, A/B |
| External evidence | — | the same shape as `search_system_documents` → document-indexing `/v1/retrieve` | independent studies put graph modes below plain RAG (§4.4) |

**Recommendation `[O]`.** Keep A in production. Build B behind a flag and decide with the harness: L1 is identical by construction, so compare L2, L3 and latency on the same gold items. Treat C as an S8 experiment only.

**Blast radius.** The consumers of `/v1/evaluate` are the advisor (`agent.py:385-418`), the cognee-eval UI (`/ui`) and the proposed harness. B is additive, and `/v1/evaluate` stays unchanged.

### 7.4 Serving backlog (changes to `cognee-eval` and its chart)

| # | Change | Closes | Where | Size | Stage |
|---|---|---|---|---|---|
| H1 | Pin the store libraries (`ladybug`, `lancedb`, `pylance`, `pyarrow`) in a constraints file and the base image by digest; apply the same pins to the lab builder | R29, R21 | `cognee-eval/backend/requirements*.txt`, `Dockerfile` | S | S0 |
| H2 | Set `TELEMETRY_DISABLED=1` and `ENABLE_AUTO_MIGRATIONS=false` in the read-only Deployment | R22, R30 | `cognee-eval.yaml` | S | S0 |
| H3 | Split probes: `/livez` (process alive) and `/readyz` (graph ready, fail-closed). In the StatefulSet branch, derive `COGNEE_READONLY` from the mode instead of the Secret | R28 | `main.py`, `cognee-eval.yaml`, `.env.example` | S | S0 |
| H4 | Move the cognee store variables (`SYSTEM_ROOT_DIRECTORY`, `DATA_ROOT_DIRECTORY`, `GRAPH_DATABASE_PROVIDER`) from the cluster env files into the chart, so every environment is identical | R24, R18 | `cognee-eval.yaml`; env files | S | S0 |
| H5 | Unmount `GET /v1/evaluate` (list) in read-only mode, or require a permission; do not persist question text in read-only mode unless tenant-scoped | R35 | `main.py`, `routers/evaluate.py` | S | S0 |
| H6 | Resources, a non-root `securityContext` and an image `USER` | R13 | chart, `Dockerfile` | S | S0 |
| H7 | **Dataset allowlist in `recall()`**: filter on node set, document or dataset per the manifest; fail closed if the allowlist cannot be applied | R23 | `cognee_client.py:165-169` | S–M | S3 |
| H8 | `/v1/graph/info` (manifest, digest, versions); the init container copies the manifest and verifies the archive SHA-256 before untar | R4, R5 | `cognee-eval.yaml:27-34`, `routers/graph.py` | S | S2 |
| H9 | **Parity guard** at startup: the manifest embedder and dimension must equal the query embedder, the LanceDB vector width and the LanceDB `embedding_functions` metadata if present; mismatch → not ready (the `sie_cognee` pattern) | R3 | `main.py` lifespan | S | S3 |
| H10 | Provision id per passage via the graph join; in the lab, stamp the provision label on every chunk as the FAQ ingest already does (measure the effect through the harness) | R34; enables §6 | `recall()`; `lab: ingest_from_files.py` | M | S3 |
| H11 | Structured `cognee.evaluate` log event: graph tag, models, `top_k`, per-stage latency, tokens, retrieved document names; the same as advisor span attributes | R5 | `routers/evaluate.py`; `agent.py` | S | S3 |
| H12 | Redefine `knowledge_gap` behind a flag: no rows, **or** best `_distance` above a threshold calibrated on out-of-scope items, **or** the answer equals the refusal sentence | R6 | `evaluate.py:39` | S–M | S3 |
| H13 | Per-route `require_permission` (a new permission string in `ai_trust_authorization.constants`); question-length cap and rate limit; paginate `/graph/raw`; vendor or pin `vis-network` with SRI; escape `</` in inline JSON | R8, R31 | `libs/authorization`, routers | M | S3 |
| H14 | Mirror copies by digest and asserts it; fails closed without a manifest; commit `COGNEE_GRAPH_DIGEST` | R27, R11 | mirror action, env files | S–M | S2 |
| H15 | Context-only `POST /v1/retrieve` (option B) behind a flag | R25, R26 | new route; advisor | M | S6 |

### 7.5 When to graduate to external databases

`[A]` cognee rates embedded Ladybug as not for production, because of writer concurrency. Under snapshots that constraint applies to the offline writer, not to read-only readers, so none of the triggers below applies today. Any one of them justifies evaluating a managed, core-tested store:
- online or frequent incremental ingest;
- multi-tenant, per-tenant corpora;
- snapshot size or hydrate time beyond the SLO (5Gi emptyDir today);
- graph traversal at scale on the answer path.

Read throughput is *not* a trigger: identical read-only replicas scale horizontally, at the cost of per-pod hydrate time.

### 7.6 Staged roadmap

| Stage | Content | Touches | Effort | Depends on |
|---|---|---|---|---|
| **S0** | Hygiene: H1–H6, doc drift (R15–R19), canonical embedder decision, version alignment plan | platform chart, Dockerfile, `cognee-eval/CLAUDE.md`, `README.md`; lab README/INSTALL | S | — |
| **S1** | **Close the unknowns** offline from the pinned image: vector width and schema metadata, distinct documents and node sets, counts, row id ↔ chunk node join (D1, D2, D4, D11); escalate R23 if contamination is found | no code | S | — |
| **S2** | Contract v1: SPEC + JSON Schema + conformance kit; manifest and annotations from the lab; H8, H14; artifact-type decision (§5.1) | lab `graph_publish.py`, `promote-graph.yml`; platform `cognee-eval/contract/`, mirror action, chart | M | S0, S1 |
| **S3** | Serving guards and traceability: H7, H9–H13; T2 mini-snapshot component tests | `cognee_client.py`, `main.py`, routers, tests | M | S2 |
| **S4** | Gold v1 + harness in **shadow mode**: T4 retrieval first, then T5 answers; A/A runs | `tests/cognee_benchmark/`, workflow | M–L | S1, S3 |
| **S5** | Relative gate as a required check on graph bumps | workflow + branch protection | S–M | S4 |
| **S6** | Answer-path trial: option B behind a flag, compared through the harness (H15) | cognee-eval, advisor | M | S3, S4 |
| **S7** | Verification campaign by Legal/Compliance → judge calibration → absolute thresholds | organisational + gold JSON | L | S4 |
| **S8** | Retrieval experiments through the harness: lexical/hybrid, chunk size and per-chunk labels, `top_k`, reranker, embedder (see [MLEB](https://arxiv.org/abs/2510.19365)), graph completion | `cognee_client.py` behind flags; lab ingest options | M each | S4–S5 |
| **S9** | Production canary and drift alerts; optional signed attestations, admission policy and image volumes (§5.4 V5–V6, §5.5) | scheduled workflow, `agent.py`, cluster policy | S–M each | S3, S4 |

---

## 8. Open-source reference catalogue

Maturity signals were read on 2026-12-07. Star counts are approximate snapshots. Licence notes are factual and not legal advice; confirm them with Legal before reuse.

### 8.1 cognee ecosystem

| Project | Signal | Use here | § |
|---|---|---|---|
| [cognee](https://github.com/topoteretes/cognee) ([docs](https://docs.cognee.ai)) | v1.6.12, 2026-12-04 | upstream; snapshot-reader pattern; release notes | 4.1, 4.2 |
| cognee eval framework / [`evals/`](https://github.com/topoteretes/cognee/blob/main/evals/README.md) | in core | stage design, score + reason per item; avoid its unseeded CI and silent drops | 4.3, 6 |
| [superlinked/sie `sie_cognee`](https://github.com/superlinked/sie/blob/main/integrations/sie_cognee/README.md) | ~3.6k★ | CHUNKS-only retrieval; refuse mismatched embedder → parity guard | 4.3, H9 |
| [cognee-mcp](https://github.com/topoteretes/cognee/tree/main/cognee-mcp) | in core | real-store recall tests | 4.3 |
| [cognee-integrations](https://github.com/topoteretes/cognee-integrations) · [cognee-community](https://github.com/topoteretes/cognee-community) | ~113★ each | integration and adapter landscape; outside core release testing | 4.3, 7.5 |
| [traceAI `traceai-cognee`](https://github.com/future-agi/traceAI) | ~270★ | cognee native OTel spans | 4.3 |

### 8.2 RAG and LLM evaluation frameworks

| Project | Licence · signal | Borrow for us | § |
|---|---|---|---|
| [Langfuse](https://github.com/langfuse/langfuse) + [experiment-action](https://github.com/langfuse/experiment-action) | MIT (except `ee`) · ~38k★ | versioned datasets, `RegressionError` CI gate, PR comment, approved baseline | 6.8 |
| [RAGAS](https://github.com/explodinggradients/ragas) | Apache-2.0 · ~16.6k★ · EACL 2024 demo | faithfulness, noise sensitivity, ID-based context precision once provision ids exist | 6.3 |
| [RAGChecker](https://github.com/amazon-science/RAGChecker) | Apache-2.0 · NeurIPS 2024 D&B | claim recall, retriever claim recall, self-knowledge; matches our propositions | 6.3 |
| [ARES](https://github.com/stanford-futuredata/ARES) | Apache-2.0 · NAACL 2024 | prediction-powered inference to correct judge bias with ≥ 50 human labels | 6.5 |
| [DeepEval](https://github.com/confident-ai/deepeval) | Apache-2.0 · ~19.9k★ | GEval-style rubric for forbidden conclusions; flaky-marking idea; avoid the SaaS baseline | 6.8 |
| [TruLens](https://github.com/truera/trulens) | MIT · ~3.7k★ | RAG triad for gold-free monitoring | 6.9 |
| [MLflow GenAI scorers](https://mlflow.org/docs/latest/genai/eval-monitor/scorers/llm-judge/predefined/) | Apache-2.0 · ~29k★ | `expected_facts` ↔ propositions; retrieval sufficiency separates retrieval from generation errors | 6.3 |
| [promptfoo](https://github.com/promptfoo/promptfoo) + [action](https://github.com/promptfoo/promptfoo-action) | MIT · ~28k★ | `repeat` / min-pass for nondeterminism; pass-rate gate | 6.7 |
| [Giskard](https://github.com/Giskard-AI/giskard-oss) | Apache-2.0 · ~6k★ (RAGET v2 unmaintained) | question-type taxonomy for growing the gold set | 6.4 |
| [Arize Phoenix](https://github.com/Arize-ai/phoenix) | **Elastic License 2.0** · ~12.6k★ | little; licence review needed | — |

### 8.3 Retrieval metrics and benchmarks

| Project | Signal | Borrow for us |
|---|---|---|
| [ranx](https://github.com/AmenRa/ranx) | MIT · ECIR 2022 | the retrieval scorer; `compare()` with paired significance tests |
| [ir_measures](https://github.com/terrierteam/ir_measures) · [pytrec_eval](https://github.com/cvangysel/pytrec_eval) | Apache-2.0 / MIT | metric strings in config; `Judged@k` exposes unlabelled passages; reference backend |
| [BEIR](https://github.com/beir-cellar/beir) | Apache-2.0 · NeurIPS 2021 D&B | corpus/queries/qrels file format for gold retrieval labels |
| [MTEB](https://github.com/embeddings-benchmark/mteb) · [MLEB](https://arxiv.org/abs/2510.19365) | Apache-2.0 · CC BY 4.0 | evidence for choosing an embedder (MLEB includes EU legal material); not a gate |

### 8.4 Legal and EU AI Act benchmarks and projects

| Project | Signal | Borrow for us |
|---|---|---|
| [EU AI Act benchmark 2026](https://github.com/regenold-GmbH/eu-ai-act-benchmark-2026) ([paper](https://arxiv.org/abs/2611.04546)) | Apache-2.0 code and annotations · new, 0★ | Article/Annex reference normaliser (loose and strict); binary per-criterion judge × 3; possible external held-out set (licence check first) |
| [LegalBench-RAG](https://github.com/ZeroEntropy-AI/legalbenchrag) ([paper](https://arxiv.org/abs/2408.10343)) | MIT | **character-span ground truth**, chunking-independent retrieval scoring |
| [Magesh et al., legal research tool hallucinations](https://arxiv.org/abs/2405.20362) | Stanford RegLab; J. Empirical Legal Studies 2025 | correctness × groundedness labels; report *misgrounded* and *incomplete* separately; false-premise items |
| [Legal RAG Bench](https://arxiv.org/abs/2603.01710) | CC BY 4.0 | "retrieval sets the ceiling"; attribute each error to retrieval or generation; build × LLM factorial design |
| [RTR `aia-rag`](https://github.com/rtr-ai/aia-rag) ([method](https://www.rtr.at/rtr/service/ki-servicestelle/chat/technical-documentation.en.html)) | Austrian regulator · Apache-2.0 | hidden half of the question pool; four-class contradiction scheme |
| [LegalBench](https://github.com/HazyResearch/legalbench) · [LexGLUE](https://github.com/coastalcph/lex-glue) · [CUAD](https://arxiv.org/abs/2103.06268) | established | low direct relevance (classification and contract tasks) |

### 8.5 GraphRAG systems and their evaluation

| Project | Signal | Borrow for us |
|---|---|---|
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) + [BenchmarkQED](https://github.com/microsoft/benchmark-qed) | MIT · ~37k★ (maintenance mode) | local, multi-hop and global query tags reported separately; assertion-based scoring |
| [GraphRAG-Bench (Xiang et al.)](https://github.com/GraphRAG-Bench/GraphRAG-Benchmark) ([paper](https://arxiv.org/abs/2506.05690)) | MIT | GraphRAG "frequently underperforms vanilla RAG", so keep a chunk-RAG control in every scorecard |
| [GraphRAG-Bench (Xiao et al.)](https://github.com/jeremycp3/GraphRAG-Bench) | research | flag answers that are right but rest on the wrong provision chain |
| [LightRAG](https://github.com/HKUDS/LightRAG) · [HippoRAG](https://github.com/OSU-NLP-Group/HippoRAG) | MIT · ~41k★ / ~4.2k★ | separate retrieval and QA evaluation scripts; beware pairwise win rates |
| [Zeng et al., unbiased GraphRAG evaluation](https://arxiv.org/abs/2506.06331) | research | order-swapped judging, length alignment, repeated trials |

### 8.6 Statistics and judge reliability

| Source | Borrow for us |
|---|---|
| [Miller, "Adding Error Bars to Evals" (2024)](https://arxiv.org/abs/2411.00640) | clustered standard errors, paired differences, power analysis |
| [Zheng et al., "Judging LLM-as-a-Judge" (NeurIPS 2023 D&B)](https://arxiv.org/abs/2306.05685) | position, verbosity and self-enhancement bias; reference-guided judging |
| [Panickssery et al. (2024)](https://arxiv.org/abs/2404.13076) | self-preference, so use a judge from a different family |
| [Dietterich (1998)](https://mlanthology.org/neco/1998/dietterich1998neco-approximate/) · [Dror et al. (ACL 2018)](https://aclanthology.org/P18-1128/) | McNemar for single-run comparisons; choosing significance tests |
| [SQuAD 2.0](https://arxiv.org/abs/1806.03822) · [Kamath et al. (ACL 2020)](https://aclanthology.org/2020.acl-main.503/) · [Geifman & El-Yaniv](https://arxiv.org/abs/1705.08500) · [Wen et al. (TACL 2025)](https://aclanthology.org/2025.tacl-1.26/) · [AbstentionBench](https://github.com/facebookresearch/AbstentionBench) | unanswerable items, coverage-risk trade-off, abstention metrics |

### 8.7 Artifact, supply-chain and contract tooling

| Standard or tool | Maturity | Use here | § |
|---|---|---|---|
| [OCI annotations](https://github.com/opencontainers/image-spec/blob/main/annotations.md) · [OCI 1.1 artifacts and referrers](https://opencontainers.org/posts/blog/2024-03-13-image-and-distribution-1-1/) | OCI spec | manifest keys readable without a pull; attach metadata to a digest | 5.2 |
| [ORAS](https://oras.land/docs/) · [crane](https://github.com/google/go-containerregistry/blob/main/cmd/crane/README.md) · [skopeo](https://github.com/containers/skopeo) | CNCF Sandbox / widely used | digest-preserving copy and artifact push | 5.4 V3 |
| [GitHub artifact attestations](https://docs.github.com/en/actions/concepts/security/artifact-attestations) ([`actions/attest`](https://github.com/actions/attest), [`gh attestation verify`](https://cli.github.com/manual/gh_attestation_verify)) | GA | signed provenance and a custom predicate over the manifest (SLSA Build L2, L3 with reusable workflows) | 5.4 V5 |
| [cosign attest](https://github.com/sigstore/cosign/blob/main/doc/cosign_attest.md) · [in-toto attestation](https://github.com/in-toto/attestation/blob/main/spec/README.md) · [SLSA](https://slsa.dev/spec/v1.0/levels) | Sigstore · CNCF Graduated · OpenSSF | the same, registry-native | 5.4 V5 |
| [Kyverno verifyImages](https://release-1-18-0.kyverno.io/docs/policy-types/cluster-policy/verify-images/sigstore/) · [Sigstore policy-controller](https://docs.sigstore.dev/policy-controller/overview/) · [Flux OCIRepository verify](https://fluxcd.io/flux/components/source/ocirepositories/) | CNCF Graduated / Sigstore / CNCF Graduated | admission-time verification (phase 2) | 5.4 V6 |
| [Pact](https://docs.pact.io/getting_started/how_pact_works) · [Confluent compatibility modes](https://docs.confluent.io/platform/current/schema-registry/fundamentals/schema-evolution.html) · [SemVer](https://semver.org/) | established | consumer-driven contract; FORWARD rule; `format_major` | 5.2 |
| [Open Data Contract Standard](https://github.com/bitol-io/open-data-contract-standard) · [datacontract-cli](https://github.com/datacontract/datacontract-cli) | LF AI & Data | optional description of relational tables; limited fit for vector and graph files | 5.2 |
| [ModelPack](https://github.com/modelpack/model-spec) · [KitOps](https://kitops.org/docs/kitfile/kf-overview/) · [MLflow signatures](https://mlflow.org/docs/latest/ml/model/signatures/) · [DVC](https://doc.dvc.org/user-guide/project-structure/dvcyaml-files) | CNCF Sandbox / established | manifest field names; enforced-signature idea; content-hash locks | 5.2 |
| [LanceDB embedding registry](https://docs.lancedb.com/embedding) · [Lance file versioning](https://lance.org/format/file/versioning/) · [Kuzu (archived)](https://github.com/kuzudb/kuzu) | — | parity guard source; reader/writer version rules | 5.2, 5.3 |
| [Renovate regex manager](https://docs.renovatebot.com/modules/manager/regex/) | widely used | digest-bump PRs that wait for required checks | 5.4 V4 |
| [Kubernetes image volumes](https://kubernetes.io/docs/tasks/configure-pod-container/image-volumes/) · [SQLite `immutable=1`](https://www.sqlite.org/uri.html) | GA in 1.36 | mount the snapshot read-only instead of untar | 5.5 |

---

## Appendix A. Verification log

| Claim area | How it was checked (2026-12-07 unless noted) |
|---|---|
| Serving path, `knowledge_gap`, answer prompt, Kuzu selection, routes | Re-opened `cognee-eval/backend/app/cognee_client.py`, `main.py`, `routers/evaluate.py`, `routers/graph.py`, `schemas/__init__.py`, `requirements.txt`, both Dockerfiles |
| Workload shape, probes, StatefulSet env, digest guard | Re-opened `k8s/helm/ai-trust-platform/templates/cognee-eval.yaml`, `values.yaml` |
| Per-environment configuration | `git grep` of cognee keys in `k8s/env/*/.env` and `.env.example` on `origin/main` (only those keys were read) |
| Mirror and manifest | Re-opened `.github/actions/mirror-cognee-graph/action.yml`, `.github/workflows/promote-graph.yml` |
| Advisor consumer, BYO LLM scope | `origin/main:ai-system-registry/backend/app/advisor/agent.py`; commit `80b3ed9d` message |
| What changed since v1 | `git diff 4531d686..origin/main` over the cognee-relevant paths (only `agent.py` changed); `gh api` on the lab repo (remote `main` still `1598318`) |
| Lab ingest, publish, eval, datasets, branches, personal-data path | Read-only verification pass over the lab clone (`git log/show/diff`, file reads; no `.env*` opened, no credentials reproduced) |
| cognee versions, pins, Alembic revisions, telemetry, `COGNEE_READ_ONLY`, eval framework internals | Research pass over cognee docs, GitHub releases, tagged source (v1.6.2, v1.6.8, v1.6.10, v1.6.12) |
| External tools, benchmarks, standards | Three research passes (evaluation; artifact contracts; ecosystem). Claims tagged unconfirmed in those passes are omitted or marked here |
| Not done | No kubectl/helm/docker, no snapshot pulled, GHCR referrers support untested, the `docs.giskard.ai` site was blocked by the network filter |
| Security note | One vendor documentation page fetched during research contained an embedded instruction block aimed at AI agents. It was ignored and has no influence on this document |

## Appendix B. Environment variables

| Variable | Where | Meaning | Evidence |
|---|---|---|---|
| `THALAMUS_BASE_URL`, `THALAMUS_BEARER_TOKEN` | cognee-eval | OpenAI-compatible gateway; unset or `stub` = offline; a real URL without a token fails at import | `cognee_client.py:19-41` |
| `THALAMUS_MODEL` | cognee-eval | extraction and answer model (default `mistralai/Mistral-Small-4-119B-2603`) | `cognee_client.py:20-22` |
| `THALAMUS_EMBEDDING_MODEL` | cognee-eval | **query** embedder only (default `Snowflake/snowflake-arctic-embed-m`); the ingest embedder is hard-coded | `cognee_client.py:24-26, 83-89` |
| `COGNEE_LLM_RATE_LIMIT_REQUESTS` | cognee-eval | `litellm.rpm_limit` (default 60) | `cognee_client.py:27, 62` |
| `COGNEE_SKIP_CONNECTION_TEST` | cognee-eval | defaults to `true` via `setdefault` | `cognee_client.py:32` |
| `COGNEE_DATA_PATH` | cognee-eval | root for `cognee_eval.db` and the direct LanceDB/Kuzu lookups (default `/app/.cognee_system`) | `cognee_client.py:145-150` |
| `SYSTEM_ROOT_DIRECTORY`, `DATA_ROOT_DIRECTORY`, `GRAPH_DATABASE_PROVIDER` | cognee (library) via the Secret | cognee's own roots and graph provider; set on kind and `ai-trust-main`, **not on `ai-trust-test`** (R24) | `.env.example:194-196`; `k8s/env/ai-trust-main/.env:124-126` |
| `COGNEE_READONLY` | cognee-eval | unmounts ingest/feedback; `/health` 503 until the graph check passes; hard-coded `true` in the Deployment, taken from the Secret in the StatefulSet | `main.py:17, 101-113`; `cognee-eval.yaml:42-43` |
| `COGNEE_GRAPH_TAG` | `k8s/env/<cluster>/.env`, root `.env` (kind) | tag to mirror and resolve | `mirror-cognee-graph/action.yml:66`; `Makefile:64` |
| `COGNEE_GRAPH_IMAGE` | Flux values Secret | digest-pinned image → `cogneeEval.graphImage` | `k8s/ocm/manifests.yaml:85-88`; `bootstrap.sh:127-133` |
| `COGNEE_BACKEND_URL` | registry | cognee-eval URL for the advisor | `.env.example:65`; `agent.py:55-56` |
| `ADVISOR_TRACING`, `LANGFUSE_*` | registry / env | opt-in advisor tracing; cognee-eval does not read `LANGFUSE_*` | `ai-system-registry/CLAUDE.md` |
| `TELEMETRY_DISABLED` | cognee (library) | **unset in both repos** → telemetry on; any non-empty value disables it (R22) | upstream `cognee/shared/utils.py` |
| `ENABLE_AUTO_MIGRATIONS` | cognee (library) | default true; Alembic runs at startup (R30) | upstream `cognee/modules/migrations/startup.py` |
| `COGNEE_TRACING_ENABLED`, `LLM_CALL_CAPTURE_ENABLED` | cognee (library) | native OTel spans; local JSONL of LLM calls (model, stage, tokens) | cognee docs; traceAI |
| `VECTOR_DB_PROVIDER`, `DB_PROVIDER`, `ENABLE_BACKEND_ACCESS_CONTROL` | lab | select the lab's stores and isolation | `lab: platform/docker-compose.platform.yml:29-52`; `lab: k8s/helm/ai-test-lab/values.yaml:76-82` |

## Appendix C. Glossary

- **cognee**: open-source AI-memory engine. It ingests data into a knowledge graph, a vector index and a relational metadata store, and answers through several search types.
- **`remember` / `recall` / `cognify` / `memify`**: cognee operations (ingest and build / retrieve / extract graph / enrich graph); `add`, `cognify` and `search` are labelled legacy.
- **Ladybug / Kuzu / LanceDB**: cognee's embedded graph database (Ladybug is cognee's fork of the archived Kuzu) and embedded vector database.
- **Thalamus**: the OpenAI-compatible inference gateway used for LLM and embeddings.
- **Snapshot, graph tag, digest**: the frozen data image, its human-readable tag, and its immutable content address.
- **Manifest, contract, `format_major`**: the self-description inside the artifact, the versioned rules both repos follow, and the integer the consumer gates on.
- **FORWARD compatibility**: the deployed (older) consumer can read the newer artifact.
- **Conformance kit**: the consumer-owned check that both repos run against a candidate artifact.
- **qrels**: query–relevance labels, i.e. which provisions are relevant to which question.
- **Scorecard**: the committed JSON result of running the gold set against one graph digest.
- **Paired comparison, A/A run, McNemar**: comparing candidate and baseline on the same items; running the baseline against itself to measure noise; the exact test for paired binary outcomes.
- **PPI**: prediction-powered inference, which corrects an automatic judge's bias using a small human-labelled sample.
- **`hit@k`, `recall@k`, `MRR`, `nDCG`**: retrieval metrics. `hit@k` is any expected item in the top k; `recall@k` is the share of expected items in the top k; `MRR` is the mean reciprocal rank of the first hit; `nDCG` is the graded ranking quality.

## Appendix D. Open assumptions

| # | Unverified point | How to close it | Stage |
|---|---|---|---|
| D1 | Which embedder built the deployed snapshot | Read the LanceDB schema (vector width, `embedding_functions` metadata) from the pinned image on a workstation; ask the lab operator which mode built it | S1 |
| D2 | LanceDB row id = Kuzu `DocumentChunk` node id; the chunk → document edge; payload fields (node set, dataset) | Sample `DocumentChunk_text` rows and `/v1/graph/raw` | S1 |
| D3 | What `remember()` runs. *Partly closed:* the lab describes `/remember` as add + cognify + improve (`lab: cognee_client.py:609`) | Read the 1.6.x source for the installed version | — |
| D4 | Real node, edge and chunk counts | `GET /api/cognee/v1/graph/raw`; count LanceDB rows | S1 |
| D5 | *Closed:* `COGNEE_GRAPH_TAG=eu-ai-act-20261030` on both Gardener clusters | — | — |
| D6 | *Closed:* `COGNEE_READONLY=false` in the `ai-trust-main` env file, overridden to `true` by the Deployment | — | — |
| D7 | *Partly closed:* cognee roots are set on `ai-trust-main` and unset on `ai-trust-test` (R24); the library default location on `ai-trust-test` is unknown | Inspect the container's cognee config | S0 |
| D8 | Whether the lab's unmerged branches (1.6.10, Postgres backends, opposite mirror direction) will merge | Ask the lab owners; agree the artifact type first (§5.1) | S2 |
| D9 | *Closed:* the lab judge (`Mistral-Medium-3.5-128B`) is the same family as the lab answer default | — | — |
| D10 | The OIDC test user can reach `/api/cognee/v1/evaluate` on `ai-trust-test` | Try once through the shell proxy | S4 |
| D11 | **Which datasets and documents are in the deployed snapshot's `DocumentChunk_text`** (R23) | Distinct document names via the graph join; row counts per node set | S1 |
| D12 | Whether cognee 1.6.2 runs auto-migrations when `cognee.search` is first called in library mode | Read the 1.6.2 source; check the pod logs | S0 |
| D13 | Whether GHCR serves the OCI referrers API | `oras discover` on a test digest | S9 |
| D14 | Whether LanceDB and Ladybug open files on a read-only filesystem | Local test with the pinned libraries | S9 |
| D15 | containerd version on the Gardener worker nodes (for image volumes) | Ask infrastructure | S9 |
| D16 | Licence terms of external gold sets (for example the EU AI Act benchmark 2026) | Legal | S4 |
| D17 | Whether tenant users reach `/api/cognee/` in `TENANCY_MODE=jwt` deployments (R35) | Check the shell routes and oauth2-proxy setup in an MSP install | S0 |

## Appendix E. If graph structure ever matters

Out of scope while serving does not traverse the graph (R7). If a future change moves serving to graph search (option C, stage S8), add a structure layer:
- triple precision and recall on a hand-labelled sample;
- duplicate-entity and orphan-node rates;
- ontology conformance if an ontology is introduced;
- "right answer on the wrong provision chain" checks (GraphRAG-Bench, Xiao et al.).

Always include a chunk-RAG control through the same harness.

## Appendix F. Change log

**v2 (2026-12-07)**

*Restructured:*
- One "current architecture" section (§2).
- An audit with ratings by dimension (§3).
- A dedicated compatibility-contract section (§5).
- A test strategy with a test pyramid (§6.2).
- An answer-path option analysis (§7.3).
- An open-source reference catalogue (§8).

*New findings:* R23–R35. The most important are R23 (dataset contamination), R24 (cluster drift), R27 (mirror trust) and R35 (stored questions readable by any authenticated user).

*Corrections to v1:*
- v1 said no store provider is configured anywhere in this repo. In fact `.env.example` and `ai-trust-main` set the cognee roots and graph provider, and only `ai-trust-test` does not.
- cognee's `COGNEE_READ_ONLY` is a no-op, not merely undocumented.
- cognee rates Ladybug "Production use: No" outright, not only for concurrent writers.
- cognee's wording is "typical production shape", which covers more than Postgres + pgvector + Neo4j.
- The cognee eval framework's bootstrap CI is confirmed, but it is unseeded, and its judge setting reaches only the correctness metric.
- The lab advanced benchmark uses `gold_status`, not `review_status`; a second lab retrieval-metric bug was found.
- Lab Path B publishes to `ai-test-lab/graph`.
- There are five documented layouts, not three.
- A real compatibility break is recorded in the lab history.

*Closed:* D5, D6 and D9; D3 and D7 partly.

**v1 (2026-11-23):** first static review: current state, risk register R1–R22, snapshot-evolution target, accuracy-tracking proposal.
