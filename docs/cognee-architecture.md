# Cognee knowledge brain — architecture, audit and accuracy strategy

## Contents

1. [System overview](#1-system-overview)
2. [Current architecture (as built)](#2-current-architecture-as-built)
3. [Architecture audit](#3-architecture-audit)

---

## 1. System overview

### 1.1 What the brain is

Two repos, one brain. **`ai-test-lab`** ingests the EU AI Act (one document per article, annex and recital) into cognee and freezes the resulting store files as an OCI data image. **`ai-trust-platform`** mirrors that image, unpacks it into a stateless pod and serves it **read-only** through `cognee-eval-backend` (cognee 1.6.2 with embedded SQLite, LanceDB and Kuzu/Ladybug). Its only runtime consumer is the registry's **Compliance Advisor** (tool `search_eu_ai_act`).

Despite the "knowledge graph" name, a question is answered by **chunk retrieval plus one LLM call**. The graph is used only for a startup health check and for inspection routes.

- **cognee**: open-source AI-memory engine. It ingests data into a knowledge graph, a vector index and a relational metadata store, and answers through several search types.
- **Ladybug / Kuzu / LanceDB**: cognee's embedded graph database (Ladybug is cognee's fork of the archived Kuzu) and embedded vector database.

Cognee ref: https://docs.cognee.ai/

---

## 2. Current architecture (as built)

> **Key points.** The lab is the only writer; the platform is a read-only reader. The hand-off is an archive inside a busybox image, identified by a date tag and resolved to a digest at deploy time. Serving bypasses cognee's own retrieval and reads LanceDB directly. Nothing in the artifact describes how it was built.

### 2.1 System context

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

### 2.2 Build side (ai-test-lab)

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

### 2.3 Serving side (ai-trust-platform)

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

### 2.4 Runtime path: how a question is answered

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

### 2.5 Data stores and graph shape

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
- Graph contents (node, edge and chunk counts) have not been measured.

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

> **The graph's most valuable near-term role is provenance, not retrieval.** The viz groups show that `DocumentChunk` and `TextDocument` are graph nodes (`routers/graph.py:133-139`). In cognee's default model each chunk links to its document, and the lab names documents by file stem (e.g. `article-26`). If the LanceDB row id equals the chunk node id (unverified), every retrieved passage can be mapped to its provision **without any lab change**. That would unlock provision-level retrieval metrics and per-citation grounding.

---

## 3. Architecture audit

> **Key points.** The storage pattern is sound. The weaknesses are what surrounds it: **provenance, measurement, the compatibility contract and grounding scope**. Fix them in that order of leverage.

### 3.1 Findings by dimension

**A. Grounding and retrieval design**
- **The graph is not on the answer path.** Despite the "knowledge graph" name, the full answer pipeline (§2.4) never reads the Kuzu graph (entities, relations, `is_a` edges): one embedding call, a direct LanceDB top-k, and one chat completion answer every question. What is actually served is a plain dense-retrieval RAG pipeline, missing the usual retrieval-quality safeguards:
  - *Dense-only, no lexical or hybrid search* — LanceDB returns the 10 nearest vectors by embedding distance alone; there is no BM25/keyword stage to catch exact-term matches the embedding misses.
  - *No reranking* — the first 5 of those 10 rows are forwarded to the LLM in raw distance order, never re-scored by a precision-tuned reranker.
  - *No similarity floor* — there is no minimum similarity threshold, so even a poor nearest match is returned and used as if relevant. `knowledge_gap` is only set when zero rows come back (`evaluate.py:39`), never when the matches are weak.
  - *No dataset scope* — the search runs unfiltered over the whole shared `DocumentChunk_text` table (`cognee_client.py:165-183`), not restricted to the EU AI Act dataset; see the next finding for what else lives in that table.
- **Production answers may be grounded on unreviewed or non-binding text.** The shared `DocumentChunk_text` table is searched in full. The lab tars the whole writer volume, so the FAQ (non-binding), legacy datasets and `corrections` (unreviewed free text, written by any logged-in lab user through `POST /api/feedback`) may be served as "EU AI Act grounded answer" (`cognee_client.py:165-169`; `lab: graph_publish.py:240-246`; `lab: main.py:1196-1228`; `lab: cognee_client.py:607-632, 685-707`).
- The provision identity is lost after the first chunk of each article. Neither the answer model nor the citation filter can tell which provision a continuation chunk belongs to.
- Two LLM hops: the advisor's model paraphrases cognee-eval's model. That doubles latency and cost, compounds paraphrase errors, makes attribution hard to measure and keeps Act grounding run-level.
- Strengths: a strict grounding prompt with a refusal sentence, and server-side dropping of ungrounded Act citations.

**B. Accuracy measurement**
- **Nothing measures the brain.** The 339-scenario benchmark never touches cognee; the lab judge loop's retrieval metric is constant 0.0 and its advanced benchmark scores the wrong field; gold is 0 % verified.
- No measurement on the serving path, and no gate.
- The lab's metrics are broken and do not transfer to the platform path anyway.
- Gold labels are unverified, and there are no out-of-scope or false-premise items.
- The tests mock the real retrieval.

**D. Compatibility between the repos**
- **Compatibility is implicit and has already broken once.** Runtime 1.6.2 reads Ladybug 0.19.0 files; lab builders from 1.6.8 write Ladybug 0.22.3; six Alembic revisions separate 1.6.2 and 1.6.10; a lab commit records a seed that "crashes on every fresh deploy".
- Version skew between builder and runtime.
- Floating transitive store libraries on the runtime.
- A mirror that trusts existing tags and does not record digests.
- cognee code paths may try migrations against a snapshot from a newer cognee.
