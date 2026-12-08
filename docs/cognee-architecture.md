# Cognee knowledge brain — architecture, audit and accuracy strategy

## Contents

1. [System overview](#1-system-overview)
2. [Current architecture (as built)](#2-current-architecture-as-built)
3. [Architecture audit](#3-architecture-audit)
4. [Good practice from cognee and its ecosystem](#4-good-practice-from-cognee-and-its-ecosystem)
5. [Accuracy: how to evaluate and test the brain](#5-accuracy-how-to-evaluate-and-test-the-brain)
6. [Open-source reference catalogue](#6-open-source-reference-catalogue)

---

## 1. System overview

### 1.1 What the brain is

Two repos, one brain. **`ai-test-lab`** ingests the EU AI Act (one document per article, annex and recital) into cognee and freezes the resulting store files as an OCI data image. **`ai-trust-platform`** mirrors that image, unpacks it into a stateless pod and serves it **read-only** through `cognee-eval-backend` (cognee 1.6.2 with embedded SQLite, LanceDB and Kuzu/Ladybug). Its only runtime consumer is the registry's **Compliance Advisor** (tool `search_eu_ai_act`).

Despite the "knowledge graph" name, a question is answered by **chunk retrieval plus one LLM call**. The graph is used only for a startup health check and for inspection routes.

- **cognee**: open-source AI-memory engine. It ingests data into a knowledge graph, a vector index and a relational metadata store, and answers through several search types.
- **Ladybug / Kuzu / LanceDB**: cognee's embedded graph database (Ladybug is cognee's fork of the archived Kuzu) and embedded vector database.

---

## 2. Current architecture (as built)

> **Key points.** The lab is the only writer; the platform is a read-only reader. The hand-off is an archive inside a busybox image, identified by a date tag and resolved to a digest at deploy time. Serving bypasses cognee's own retrieval and reads LanceDB directly. Nothing in the artifact describes how it was built.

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

- Single runtime consumer: the advisor's `search_eu_ai_act` tool (`ai-system-registry/backend/app/advisor/agent.py:8-9, 55-56, 294-300, 385-418` on `origin/main`). The AI test bed's "cognee" source is a Postgres JSONB stub that does not call cognee-eval (`ai-test-bed/CLAUDE.md`).
- Browser and API access go through the shell nginx: `/api/cognee/` → `cognee-eval-backend:8014`, resolved per request, `proxy_read_timeout 600s` (`shell/nginx.conf:213-228`).

### 2.3 Build side (ai-test-lab)

**How the corpus becomes cognee data**
- **One provision = one document**: an article, annex, recital or GPAI section (`lab: rag-service/app/ingest/ingest_from_files.py:386-548`).
- Documents go in batches of 5 per multipart `POST /api/v1/remember`, with `datasetName`, `node_set` (folder path or `eu-ai-act-{kind}s`) and `external_metadata` (`:586-608, 706`). The lab describes `/remember` as add + cognify + improve (`lab: rag-service/app/cognee_client.py:609`).
- **The provision label appears once, at the top of each document** ("Art. 26 — verbatim text:", `ingest_from_files.py:95-104`). The CELEX reference exists only in `external_metadata` (`:242`).
  - The lab itself notes that only the first chunk keeps such a header (`lab: rag-service/app/ingest/faq_ingest.py:80-84`). It stamps every FAQ paragraph as a workaround; legal documents are not stamped.
- Neither repo passes chunker settings, a `graph_model`, an ontology or custom prompts, so cognee defaults apply.
- `scripts/import_data.sh:20-33` ingests `ai_act_v3` (legal text, about 60 min) and then `ai_act_faq`.
  - The Kubernetes import path runs a different ingester whose default dataset is `ai_act`, even though its label says "ai_act_v3" (`lab: k8s-import-data.sh:132-133`; `lab: ingest_articles.py:51`).

**Lab run modes — they differ from each other and from the platform**

| Mode | cognee | Relational / vector / graph | Access control | Ingest LLM | Embedder (dim) | Evidence |
|---|---|---|---|---|---|---|
| Docker Compose | 1.6.6 | Postgres / pgvector / Postgres (`postgres_demo` adapter) | on | `Mistral-Small-4-119B-2603` | `nomic-embed-text-v1.5` (768) | `lab: platform/docker-compose.platform.yml:19, 29-67` |
| Helm on `main` | 1.6.5 | SQLite / LanceDB / Kuzu | off | none in values (unknown) | fastembed `bge-small-en-v1.5` (384 natively; no dimension set) | `lab: k8s/helm/ai-test-lab/values.yaml:58, 76-86`; `cognee-deployment.yaml:104-108` |

**Datasets**

| What | Value | Evidence |
|---|---|---|
| Lab legal and FAQ | `ai_act_v3` (319 legal documents), `ai_act_faq` (60 Q/A, **non-binding**), legacy `ai_act`, `ai_act_v2`, `eu_ai_act` | `lab: rag-service/app/config.py:18-61` |
| Lab runtime datasets | `corrections`, `approved_corrections`, `prod_corrections`, `eval_judge_feedback` | `lab: config.py:33, 44, 48, 53` |
| Corpus version | `02024R1689-20260727` with an Official Journal SHA-256 (deterministic SQLite layer with `provision_id`s such as `article_26_5`, no cognee calls) | `lab: rag-service/app/legal/corpus_parser.py:42-49` |
| Platform dataset | `eu_ai_act_v1`, used only by the platform's own build/test mode | `cognee-eval/backend/app/cognee_client.py:17, 297-308` |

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
| Resulting workload | Blank tag → StatefulSet **with** `COGNEE_READONLY=true` → empty graph, `/health` 503, ingest unmounted: neither serving nor writable | read-only Deployment | read-only Deployment |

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

- **`recall()` bypasses cognee.** It embeds the query through Thalamus, opens `<COGNEE_DATA_PATH>/system/databases/cognee.lancedb` and searches table `DocumentChunk_text` (`cognee_client.py:126-184`). The docstring gives the reason: cognee's own recall needs the per-dataset registry, which the promoted snapshot predates (`:129-134`).
- **No dataset or node-set filter, and no similarity threshold** (`cognee_client.py:165-183`). Every chunk in the snapshot is eligible, whatever dataset it came from.
- **10 rows are retrieved; the first 5 are used and stored.** The system prompt is "Answer ONLY using the provided passages", with a fixed refusal sentence when nothing is relevant. No temperature is set (`cognee_client.py:255-294`; `routers/evaluate.py:38-52`).
- **`knowledge_gap = len(passages) == 0`** (`evaluate.py:39`), so a refusal does not set it.
- **The advisor** applies a 20 s timeout (`agent.py:74`) and sets `act_grounded` whenever the reply is non-gap and non-empty (`:406-411`). It keeps Act citations only if that run-level flag is set (`:518-530`), because "Cognee's output has no per-reference anchor" (`:164-168`).
- The advisor's own LLM is resolved **per turn**, and since #442 may be a tenant-configured provider (`agent.py:176-193`). The #442 commit states "cognee-eval stays on the default", so the inner answer always comes from Thalamus.
- The evidence payload is `{text, node_id (LanceDB row id), score (_distance)}`, with no provision identifier.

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

- The Kuzu file is chosen by **largest size** among `*/*.pkl`, `*/*.lbug` and a legacy flat file (`routers/graph.py:20-35`; `cognee_client.py:203-212`). `cognee-eval/CLAUDE.md` says "most recently written".
- `/graph/raw` and `/graph/viz` load **all** nodes and edges per request (`routers/graph.py:64-144`). `/graph/stats` returns an LLM summary, not counts (`cognee_client.py:228-238`).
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

> **The graph's most valuable near-term role is provenance, not retrieval.** The viz groups show that `DocumentChunk` and `TextDocument` are graph nodes (`routers/graph.py:133-139`). In cognee's default model each chunk links to its document, and the lab names documents by file stem (e.g. `article-26`). If the LanceDB row id equals the chunk node id (Appendix D2), every retrieved passage can be mapped to its provision **without any lab change**. That would unlock provision-level retrieval metrics and per-citation grounding.

### 2.9 Observability, tests and accuracy measurement today

- **No Langfuse or OTel in cognee-eval.** It writes JSON request logs with `duration_ms` and a correlation id (`main.py:60-91`), captures no tokens or cost, and ignores the `LANGFUSE_*` variables it receives.
- **Advisor tracing is opt-in** (`ADVISOR_TRACING`) and records a span for the tool call; there are no scores.
- **19 e2e tests mock every `cognee_client` function** (`cognee-eval/backend/tests/e2e/conftest.py`). The real `recall()`, `answer_question()`, `consistency_check()`, `/v1/graph/*` and read-only startup never run in CI.
- `docs/tests.md:244-246` still says AI output evaluation is "To be refined".

| Mechanism | Measures | Touches the serving path? | Gate | Results kept | Known defects |
|---|---|---|---|---|---|
| 339-scenario benchmark (`tests/langfuse_benchmark/benchmark.py`) | risk-tier accuracy and per-tier P/R/F1 | **No**: `/classify/evaluate` gets name and purpose only | no | Langfuse | cannot detect any cognee regression |
| Lab judge loop, 40 questions (17 dev / 23 held-out; 15 marked `gold_reviewed`) | LLM-judge dimensions, accept rate, citation validity | No: the lab stack answers with up to 12 passages and a different prompt and retrieval API | no | JSONL in `/tmp/eval_runs`, which is ephemeral (`lab: judge_loop.py:904-908`) | the judge sees the answer's own passages and is the same model family as the answer model |
| Lab `retrieval_recall` | intended: share of expected provisions retrieved | — | no | — | **Bug 1:** it reads `pe.get("provisions")`, but the loop emits `named_provisions`/`normalized`, so the score is always 0.0. Even fixed, it scores provisions *named in the question* (`lab: eval_metrics.py:161-177`; `judge_loop.py:587-593`) |
| Lab advanced benchmark (100 held-out, 327 propositions) | answer modes, propositions, required articles | No | `gate_required` is echoed, never enforced | — | **Bug 2:** `expected_articles` is built from `allowed_instruments` ("Regulation (EU) 2024/1689"), so `required_articles` is never used (`lab: main.py:1828-1831`). `gold_status` is 97 `DRAFT` and 3 `PENDING_SOURCE_BOUNDARY_REVIEW` |
| Lab revised candidates | 25 items with mandatory/conditional provisions and forbidden claims | — | — | — | all `review_status: pending` |
| `cognee-eval` `evaluations` table | nothing; it is a Q&A log | Yes | no | ephemeral SQLite in read-only mode | no graph tag, model or latency |

- No lab workflow runs pytest or evals; lab CI only builds and deploys.

---

## 3. Architecture audit

> **Key points.** The storage pattern is sound. The weaknesses are what surrounds it: **provenance, measurement, the compatibility contract and grounding scope**. Fix them in that order of leverage.

### 3.1 Audit verdict

| # | Dimension | Rating | Headline |
|---|---|---|---|
| A | Grounding and retrieval design | **Amber** | Plain top-10 vector search over *every* chunk in the snapshot, with no dataset scope and no similarity floor; two LLM hops per Act question; the "knowledge gap" flag almost never fires |
| B | Accuracy measurement | **Red** | Nothing measures retrieval or grounding on the serving path; both lab retrieval metrics are broken; 0 gold items are human-verified |
| C | Build reproducibility and provenance | **Red** | Operator-run builds; three embedders and five documented archive layouts in play; nothing inside the image says how it was built |
| D | Compatibility between the repos | **Red** | The contract is implicit; builder and runtime pin different store-library versions; an incompatible seed has already broken a lab deployment |
| E | Serving operations | **Amber** | Fail-closed startup and digest pinning are good; but liveness shares the readiness check, resources are unset, transitive store libraries float, and the candidate-test cluster is configured differently from production |
| F | Security, privacy and governance | **Amber** | No per-route authorization (stored questions readable by any authenticated user); cognee telemetry on; possible personal data in snapshots; the Act tool bypasses a tenant's own LLM-provider choice |

**What is already right (analysis).**
- The immutable, digest-pinned, read-only snapshot is the one-writer / many-readers pattern cognee itself documents.
- Serving fails closed when the graph is empty or unreadable.
- Graph-mutating routes are not mounted in read-only mode.
- The advisor degrades gracefully when cognee-eval is unavailable.
- Serving by chunk retrieval instead of cognee's graph completion is consistent with three independent studies in which cognee's graph modes scored below plain RAG.

### 3.2 Key findings

1. **The graph is not on the answer path.** One embedding call, a direct LanceDB top-k and one chat completion answer every question.
2. **Production answers may be grounded on unreviewed or non-binding text.** Retrieval searches the whole shared chunk table; the lab's Publish snapshots the whole writer volume with no dataset filter; that volume holds the non-binding FAQ, legacy datasets and a `corrections` dataset filled from free text by any logged-in lab user.
3. **Nothing measures the brain.** The 339-scenario benchmark never touches cognee; the lab judge loop's retrieval metric is constant 0.0 and its advanced benchmark scores the wrong field; gold is 0 % verified.
4. **Compatibility is implicit and has already broken once.** Runtime 1.6.2 reads Ladybug 0.19.0 files; lab builders from 1.6.8 write Ladybug 0.22.3; six Alembic revisions separate 1.6.2 and 1.6.10; a lab commit records a seed that "crashes on every fresh deploy".
5. **Embedder parity is an unverified contract.** The platform queries with `snowflake-arctic-embed-m` (768); the lab builds with nomic (Compose), bge-small (Helm) or snowflake (template), depending on how it is run.
6. **Answers cannot be traced to a build.** Images carry no manifest; evaluations carry no graph tag; the mirror trusts any tag already in the platform package; the resolved digest is never committed.
7. **The cluster that would test candidates is not configured like production.** `ai-trust-main` sets cognee's system roots and graph provider; `ai-trust-test` does not.
8. **Governance flags.** Consult the Data Privacy Officer about feedback text in published datasets, telemetry, Act queries going to Thalamus despite a tenant's own provider, and stored questions readable across tenants.

### 3.3 Method and criteria

- **Sources of criteria:**
  1. cognee's own documented guidance;
  2. RAG and legal-QA evaluation practice;
  3. the four areas of Google's *ML Test Score* rubric (Breck et al., IEEE BigData 2017; not re-read for this review): data, model, infrastructure, monitoring;
  4. supply-chain and data-contract practice.
- **Ratings:**
  - **Red** = no control, or a known defect on the critical path.
  - **Amber** = a control exists but is incomplete or unverified.
  - **Green** = aligned with guidance.
- **Limits:** static review only; runtime-behaviour analysis has not been independently verified against a live system unless noted otherwise.

### 3.4 Findings by dimension

**A. Grounding and retrieval design — Amber**
- Retrieval is dense-only top-10 over every chunk, with no lexical or hybrid search, no reranking, no similarity floor and no dataset scope.
- **Retrieval is not dataset-scoped.** The shared `DocumentChunk_text` table is searched in full. The lab tars the whole writer volume, so the FAQ (non-binding), legacy datasets and `corrections` (unreviewed free text, written by any logged-in lab user through `POST /api/feedback`) may be served as "EU AI Act grounded answer" (`cognee_client.py:165-169`; `lab: graph_publish.py:240-246`; `lab: main.py:1196-1228`; `lab: cognee_client.py:607-632, 685-707`).
- The provision identity is lost after the first chunk of each article. Neither the answer model nor the citation filter can tell which provision a continuation chunk belongs to.
- Two LLM hops: the advisor's model paraphrases cognee-eval's model. That doubles latency and cost, compounds paraphrase errors, makes attribution hard to measure and keeps Act grounding run-level.
- Strengths: a strict grounding prompt with a refusal sentence, and server-side dropping of ungrounded Act citations.

**B. Accuracy measurement — Red**
- No measurement on the serving path, and no gate.
- The lab's metrics are broken and do not transfer to the platform path anyway.
- Gold labels are unverified, and there are no out-of-scope or false-premise items.
- The tests mock the real retrieval.

**C. Build reproducibility and provenance — Red**
- Builds are manual and operator-specific: three embedders, five archive layouts, mutable seed tags and no manifest.
- Manifest fields are ambiguous even where a manifest exists.

**D. Compatibility between the repos — Red**
- Version skew between builder and runtime.
- Floating transitive store libraries on the runtime.
- A mirror that trusts existing tags and does not record digests.
- cognee code paths may try migrations against a snapshot from a newer cognee.
- An incompatible artifact has already broken a lab deployment.

**E. Serving operations — Amber**
- Fail-closed startup is good, but liveness shares the readiness check, so a bad snapshot produces a restart loop rather than a stable NotReady. The kind default is neither serving nor writable.
- No resources and runs as root.
- Candidate-test cluster configured differently from production.
- Docs drift.

**F. Security, privacy and governance — Amber**
- No per-route authorization. Stored advisor questions can be listed by any authenticated user, and across tenants in `jwt` mode.
- Inspection routes are unbounded and load an unpinned CDN script.
- Telemetry on; credentials in lab docs.
- Personal data may reach snapshots.
- The Act tool ignores a tenant's own provider choice.

---

## 4. Good practice from cognee and its ecosystem

> **Key points.** cognee documents the snapshot-reader pattern used here, so keep it. Its eval framework is a good design reference but has no regression gate. Few credible third-party projects run cognee in production. The most transferable lessons are **refuse mismatched embedders** and **pin, then contract-test**. Independent studies put cognee's graph completion below plain RAG, which supports chunk retrieval as the measured baseline.

### 4.1 cognee's own guidance versus this setup (analysis)

| Practice (cognee docs, read 2026-12-07) | This setup | Verdict | Ref |
|---|---|---|---|
| One writer runs `remember()` and publishes a snapshot; many read-only readers pull it at startup; benchmark snapshot size because it drives cold start ([deployment options](https://docs.cognee.ai/how-to-guides/cognee-sdk/deployment/deployment-options.md)) | Lab writer, platform read-only Deployment | **Aligned** (no cold-start benchmark) | — |
| Embedded Ladybug is rated "Production use: No": one writer, one machine, no replication, "not suitable for concurrent use" ([graph stores](https://docs.cognee.ai/setup-configuration/graph-stores)) | Read-only reader; the writer is offline | **Acceptable** under snapshots | — |
| "Typical production shape": Postgres/RDS; pgvector, Qdrant, Pinecone or Chroma; Neo4j or the FalkorDB adapter | Not used | Not needed for a read-only static corpus | — |
| The `postgres_demo` graph adapter is "Demo in core" | Lab Compose and the lab Helm branch use a Postgres graph | **Misaligned** for lab builds | — |
| Pin cognee per environment, run migrations before deploying the writer, test restore on every release | Four versions in play, no restore test | **Misaligned** | — |
| Rebuild collections when the embedding dimension, distance metric or metadata schema changes; set `EMBEDDING_DIMENSIONS` explicitly (a mismatch is fatal in the embedding worker since 1.6.8) | Three embedders; lab Helm sets no dimension | **Misaligned** | — |
| `TELEMETRY_DISABLED`: any non-empty value disables telemetry (code-confirmed, also dlt telemetry since 1.6.8) | Unset | **Open** | — |
| `COGNEE_READ_ONLY` appears only in a docs YAML example; no code reads it | The platform uses its own `COGNEE_READONLY` | **Do not rely on it** | — |
| Native tracing (`COGNEE_TRACING_ENABLED`) and `LLM_CALL_CAPTURE_ENABLED` (model, stage, tokens, timing as JSONL) | None | **Candidate**: record build cost in the manifest; trace the writer | — |
| Edge evidence / `include_references=True` (document title and URL since 1.6.8); `/api/v1/provenance` | Bypassed by direct LanceDB recall | Not currently used | — |
| Eval framework: retrieval-context metrics separate from answer metrics; a score and a reason per item | None | **Borrow the design**, not the tooling | 5, 4.3 |

### 4.3 How others use cognee — and what transfers

[GitHub dependents](https://github.com/topoteretes/cognee/network/dependents) lists about 193 repositories, but only a handful of third-party ones are popular. Most integrations are maintained by the cognee team.

| Project | Signal | Pattern | Lesson for us | Ref |
|---|---|---|---|---|
| [superlinked/sie `sie_cognee`](https://github.com/superlinked/sie/blob/main/integrations/sie_cognee/README.md) | ~3.6k★, active | Pins cognee 1.6.7; `SearchType.CHUNKS` **only** (rejects graph completion); SQLite + LanceDB + Ladybug; **refuses to reuse an index with a different embedding model/dimension pair** | The closest analogue to our serving path. Copy the refusal as our parity guard | — |
| [cognee-mcp](https://github.com/topoteretes/cognee/tree/main/cognee-mcp) | in core repo | `remember`/`recall`/`forget`; direct, API and cloud modes; client/server test suite covering recall | Test recall end to end against a real store, not mocks | T2 |
| [cognee-integrations](https://github.com/topoteretes/cognee-integrations) | ~113★ | LangGraph, CrewAI, Google ADK, Strands, n8n, Dify ("tested with cognee 1.6.1"), Mastra and others; "CI currently only runs import smoke tests" | Integrations are not a quality signal; we must test our own path | — |
| [cognee-community](https://github.com/topoteretes/cognee-community) | ~113★ | Graph and vector adapters (Qdrant, Milvus, Memgraph, FalkorDB, …) "outside core's release testing" | Prefer core-tested adapters if we ever graduate | — |
| [LlamaIndex `llama-index-graph-rag-cognee`](https://github.com/run-llama/llama_index) | inside a ~53k★ repo | add → cognify → search; uses `INSIGHTS`, which no longer exists in `SearchType` | Integration drift is real: **pin, then contract-test** | — |
| [future-agi/traceAI `traceai-cognee`](https://github.com/future-agi/traceAI) | ~270★ | Exports cognee's native OTel spans (`COGNEE_TRACING_ENABLED=true`) | An option for tracing the writer and cognee-library paths | — |
| [NousResearch/hermes-agent cognee plugin](https://github.com/NousResearch/hermes-agent/blob/main/plugin-catalog/cognee.yaml) | large repo; community-tier plugin | Pins cognee 1.6.6; states "cognee sends anonymous telemetry unless TELEMETRY_DISABLED=1" | Disclose and disable telemetry | — |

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

### 4.4 Independent evidence on cognee retrieval quality (analysis)

| Study | Setting | Result | Caveat |
|---|---|---|---|
| [Wolff & Bennati, arXiv 2601.07978](https://arxiv.org/abs/2601.07978) (COMPSAC 2026) | LoCoMo, cognee on Qdrant + Neo4j | cognee 55.3 % ± 3.6 vs 77–81 % for mem0, plain RAG and full context; the gap is attributed to "retrieval incompleteness" | turn-by-turn ingestion may disadvantage cognee; version not stated |
| [Owolabi, SocialMemBench, arXiv 2605.17789](https://arxiv.org/abs/2605.17789) (EACL 2027) | social memory | Mem0, LangMem, Graphiti and cognee all 0.12–0.18 vs 0.35 for uncompressed retrieval | different domain |
| [Sheverev et al., arXiv 2607.16848](https://arxiv.org/abs/2607.16848) | cognee `GRAPH_COMPLETION` | Simple RAG beats cognee by +1.97 (95 % CI +1.29 to +2.65) | the authors propose a competing system |

None of these studies uses legal text, and none is decisive for this corpus. Together they argue that **chunk retrieval should remain the measured baseline**, and that any graph-based mode must **win a paired A/B through our own harness** before it reaches production (stage S8). No independent comparison of cognee with LightRAG, HippoRAG or Microsoft GraphRAG was found.

---

## 5. Accuracy: how to evaluate and test the brain

> **Key points.** Measure **what users hit**: the platform's serving path, per graph digest. Score retrieval deterministically wherever possible (provision ids recovered through the graph, ranx), judge answers with a calibrated model from a different family, compare candidates *paired* against the deployed baseline, and keep humans (Legal/Compliance) as the only source of legal truth.

### 5.1 What accuracy means here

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

### 5.2 Test strategy: a test pyramid for the brain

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
| T2 Component | the real `recall()` (embedding replaced by stored vectors), `consistency_check()`, `/v1/graph/*`, read-only startup; **replaces mocked tests with real stores** | a mini snapshot of about 10 provisions, built once by a script with the pinned cognee | no | yes | every PR (existing e2e gate) | pytest with real `lancedb` and `ladybug` |
| T3 Conformance | the candidate meets the contract | candidate image | no | yes | lab publish; platform graph-bump PR | conformance kit |
| T4 Retrieval | the right provisions are retrieved | gold questions + qrels; **query vectors cached per embedder** in the repo | no (vectors cached) | yes for a fixed embedder | graph-bump PR; nightly | [ranx](https://github.com/AmenRa/ranx) |
| T5 Answer | grounded, correct, abstains correctly | gold set via `/v1/evaluate` | answer + judge | no, so repeat runs | `cognee-score` label; graph-bump PR | Langfuse experiments + custom evaluators |
| T6 Advisor E2E | Act citations survive the advisor's second hop and filter | a subset | yes | no | before release | pattern of `tests/langfuse_benchmark/` |
| T7 Monitoring | no drift in production | golden subset + span attributes | yes | — | nightly / continuous | scheduled workflow + Langfuse |

**Cached query vectors (opinion)** make T4 free and offline: CI needs no Thalamus credentials, and the result is exactly reproducible. Re-embedding one canary question nightly and comparing it with its cached vector (cosine below 0.999 → alert) also detects a **silent embedder change behind the gateway**.

### 5.4 Gold set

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

**Rules (opinion)**
- **At least 15 % out-of-scope, near-miss and false-premise items.** Without them neither abstention nor `knowledge_gap` can be evaluated; Magesh et al. used 22 false-premise queries out of 202.
- **A hidden half** (`visibility: hidden`) that graph builders never see, following the Austrian regulator's chatbot evaluation ([RTR](https://www.rtr.at/rtr/service/ki-servicestelle/chat/technical-documentation.en.html)).
- **Held-out items are never used for tuning** (thresholds, prompts, `top_k`, chunking).
- **Cluster labels** (article family) on every item, so standard errors can be clustered ([Miller 2024](https://arxiv.org/abs/2411.00640)). **Query-type tags** (local, multi-hop, global) are reported separately ([BenchmarkQED](https://github.com/microsoft/benchmark-qed)).
- Bump `gold_version` on any edit and re-baseline; refresh when `corpus_version` changes.
- **Verification** (`DRAFT → IN_REVIEW → HUMAN_VERIFIED`) is done by Legal or Compliance and recorded with role and date.
- **Resolution (analysis):** a proportion near 0.8 has a 95 % half-width of about ±7.8 pp at N = 100, ±6.6 pp at N = 140 and ±3.9 pp at N = 400. With about 165 seed items, absolute numbers detect only coarse changes; paired comparison on the same items is tighter, and that is what the relative gate uses.

### 5.5 LLM judge: design and calibration

- **A different model family** from the answer model (self-preference bias: [Panickssery et al.](https://arxiv.org/abs/2404.13076)). It must be available through Thalamus; choosing it is an open decision.
- **Reference-guided and pointwise:** judge against the gold propositions with a **binary verdict per criterion**, as in the EU AI Act benchmark 2026 (3 runs at low temperature; a human agreed with 50 of 50 sampled verdicts). Reference guidance sharply reduces grading failures ([Zheng et al.](https://arxiv.org/abs/2306.05685)).
- **Never give the judge more context than the answer model.** For faithfulness, give exactly the 5 passages it received.
- **Avoid pairwise win rates.** Two identical systems scored 90 % vs 10 % under the usual pairwise protocol ([Zeng et al.](https://arxiv.org/abs/2506.06331)). If pairwise judging is unavoidable, score both orders and allow ties.
- **Calibration:** collect at least 50, ideally several hundred, Legal-verified verdicts. Report the agreement (Cohen's κ) and correct the judge's bias with prediction-powered inference, as in [ARES](https://github.com/stanford-futuredata/ARES). Until then judge metrics are **advisory**.
- **Pin and record** the judge model id, prompt SHA-256 and number of repeats in every scorecard.

### 5.8 Where things live and which tools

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

- **Pattern to copy:** `tests/langfuse_benchmark/benchmark.py` is a `click` CLI. It logs in over OIDC, drives the deployed namespace with `httpx`, creates a Langfuse dataset and calls `run_experiment`; `langfuse-benchmark.yml` is label-triggered and posts a PR comment.
- **Minimal tool stack (opinion):**
  - **Langfuse** (already in use) with [`langfuse/experiment-action`](https://github.com/langfuse/experiment-action): dataset-version pinning, a `RegressionError` gate, PR comments, and the [approved-baseline pattern](https://langfuse.com/docs/evaluation/experiments/experiments-ci-cd). Check compatibility with the self-hosted Langfuse instance first.
  - **ranx** for retrieval metrics and paired tests.
  - **RAGAS** metrics, or small custom evaluators implementing RAGChecker's claim definitions over our propositions.
  - A thin **stats module** (scipy/statsmodels) for McNemar, the seeded bootstrap, clustered standard errors and the A/A floor.
  - **Avoid** SaaS-bound baselines (DeepEval with Confident AI) and source-available licences (Arize Phoenix, Elastic License 2.0) unless Legal clears them.
- Langfuse naming (opinion): dataset `cognee-gold-v<N>`, experiment `cognee-<graph-tag>-<timestamp>`, one score per item per metric, and `LANGFUSE_TRACING_ENVIRONMENT` = the namespace.

---

## 6. Open-source reference catalogue

Maturity signals were read on 2026-12-07. Star counts are approximate snapshots. Licence notes are factual and not legal advice; confirm them with Legal before reuse.

### 6.1 cognee ecosystem

| Project | Signal | Use here | Ref |
|---|---|---|---|
| [cognee](https://github.com/topoteretes/cognee) ([docs](https://docs.cognee.ai)) | v1.6.12, 2026-12-04 | upstream; snapshot-reader pattern; release notes | 4.1, 4.2 |
| cognee eval framework / [`evals/`](https://github.com/topoteretes/cognee/blob/main/evals/README.md) | in core | stage design, score + reason per item; avoid its unseeded CI and silent drops | 4.3, 6 |
| [superlinked/sie `sie_cognee`](https://github.com/superlinked/sie/blob/main/integrations/sie_cognee/README.md) | ~3.6k★ | CHUNKS-only retrieval; refuse mismatched embedder → parity guard | 4.3, H9 |
| [cognee-mcp](https://github.com/topoteretes/cognee/tree/main/cognee-mcp) | in core | real-store recall tests | 4.3 |
| [cognee-integrations](https://github.com/topoteretes/cognee-integrations) · [cognee-community](https://github.com/topoteretes/cognee-community) | ~113★ each | integration and adapter landscape; outside core release testing | 4.3, 7.5 |
| [traceAI `traceai-cognee`](https://github.com/future-agi/traceAI) | ~270★ | cognee native OTel spans | 4.3 |

### 6.2 RAG and LLM evaluation frameworks

| Project | Licence · signal | Borrow for us | Ref |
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

### 6.4 Legal and EU AI Act benchmarks and projects

| Project | Signal | Borrow for us |
|---|---|---|
| [EU AI Act benchmark 2026](https://github.com/regenold-GmbH/eu-ai-act-benchmark-2026) ([paper](https://arxiv.org/abs/2611.04546)) | Apache-2.0 code and annotations · new, 0★ | Article/Annex reference normaliser (loose and strict); binary per-criterion judge × 3; possible external held-out set (licence check first) |
| [LegalBench-RAG](https://github.com/ZeroEntropy-AI/legalbenchrag) ([paper](https://arxiv.org/abs/2408.10343)) | MIT | **character-span ground truth**, chunking-independent retrieval scoring |
| [Magesh et al., legal research tool hallucinations](https://arxiv.org/abs/2405.20362) | Stanford RegLab; J. Empirical Legal Studies 2025 | correctness × groundedness labels; report *misgrounded* and *incomplete* separately; false-premise items |
| [Legal RAG Bench](https://arxiv.org/abs/2603.01710) | CC BY 4.0 | "retrieval sets the ceiling"; attribute each error to retrieval or generation; build × LLM factorial design |
| [RTR `aia-rag`](https://github.com/rtr-ai/aia-rag) ([method](https://www.rtr.at/rtr/service/ki-servicestelle/chat/technical-documentation.en.html)) | Austrian regulator · Apache-2.0 | hidden half of the question pool; four-class contradiction scheme |
| [LegalBench](https://github.com/HazyResearch/legalbench) · [LexGLUE](https://github.com/coastalcph/lex-glue) · [CUAD](https://arxiv.org/abs/2103.06268) | established | low direct relevance (classification and contract tasks) |

### 6.5 GraphRAG systems and their evaluation

| Project | Signal | Borrow for us |
|---|---|---|
| [Microsoft GraphRAG](https://github.com/microsoft/graphrag) + [BenchmarkQED](https://github.com/microsoft/benchmark-qed) | MIT · ~37k★ (maintenance mode) | local, multi-hop and global query tags reported separately; assertion-based scoring |
| [GraphRAG-Bench (Xiang et al.)](https://github.com/GraphRAG-Bench/GraphRAG-Benchmark) ([paper](https://arxiv.org/abs/2506.05690)) | MIT | GraphRAG "frequently underperforms vanilla RAG", so keep a chunk-RAG control in every scorecard |
| [GraphRAG-Bench (Xiao et al.)](https://github.com/jeremycp3/GraphRAG-Bench) | research | flag answers that are right but rest on the wrong provision chain |
| [LightRAG](https://github.com/HKUDS/LightRAG) · [HippoRAG](https://github.com/OSU-NLP-Group/HippoRAG) | MIT · ~41k★ / ~4.2k★ | separate retrieval and QA evaluation scripts; beware pairwise win rates |
| [Zeng et al., unbiased GraphRAG evaluation](https://arxiv.org/abs/2506.06331) | research | order-swapped judging, length alignment, repeated trials |

### 6.6 Statistics and judge reliability

| Source | Borrow for us |
|---|---|
| [Miller, "Adding Error Bars to Evals" (2024)](https://arxiv.org/abs/2411.00640) | clustered standard errors, paired differences, power analysis |
| [Zheng et al., "Judging LLM-as-a-Judge" (NeurIPS 2023 D&B)](https://arxiv.org/abs/2306.05685) | position, verbosity and self-enhancement bias; reference-guided judging |
| [Panickssery et al. (2024)](https://arxiv.org/abs/2404.13076) | self-preference, so use a judge from a different family |
| [Dietterich (1998)](https://mlanthology.org/neco/1998/dietterich1998neco-approximate/) · [Dror et al. (ACL 2018)](https://aclanthology.org/P18-1128/) | McNemar for single-run comparisons; choosing significance tests |
| [SQuAD 2.0](https://arxiv.org/abs/1806.03822) · [Kamath et al. (ACL 2020)](https://aclanthology.org/2020.acl-main.503/) · [Geifman & El-Yaniv](https://arxiv.org/abs/1705.08500) · [Wen et al. (TACL 2025)](https://aclanthology.org/2025.tacl-1.26/) · [AbstentionBench](https://github.com/facebookresearch/AbstentionBench) | unanswerable items, coverage-risk trade-off, abstention metrics |
