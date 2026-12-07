# Kubernetes scalability model (issue #246)

> **Status: proposal, not implemented.** Planning artefact for
> [#246 Enable Kubernetes high availability and scalability](https://github.com/AI-Trust-Services/ai-trust-platform/issues/246).
> Describes the *target* model; the current chart state is listed where it differs.
> Open decisions are marked **[OPEN]**.

## Executive summary

The platform scales in **two separate tiers**, each with its own mechanism:

| Tier | What it contains | How it scales | Who manages it |
|---|---|---|---|
| **App tier** | Stateless HTTP services (backends, MFE frontends, shell, oauth2-proxy, OpenFGA, Keycloak) and queue-safe workers | **Deployment + HorizontalPodAutoscaler (HPA)** adds/removes identical pods; PodDisruptionBudget + topology spread keep them on different nodes | Kubernetes (HPA controller + metrics-server), configured by our Helm chart |
| **Data tier** | PostgreSQL, ClickHouse, object storage (MinIO today) | **Replication**, not more pods on a shared volume — one primary + replicas, each with its own `ReadWriteOnce` volume | A **Kubernetes operator per store**, installed **once per cluster**; each namespace only declares a custom resource (CR) |

Key consequences:

- The issue text "replace StatefulSets with Deployments / RWO with RWX" applies **only to the app tier**.
  Databases keep per-replica `ReadWriteOnce` volumes; sharing one RWX volume between database
  processes corrupts data.
- Operators are **cluster-scoped**, so the "multiple app instances per cluster" requirement
  (`ai-trust` + developer/PR namespaces on one shoot) is served by one operator install and
  N lightweight CRs — not N hand-written StatefulSets.
- Several app-tier workloads are **not yet safe to scale** (in-process background jobs, Keycloak dev
  mode, workers without row claiming) — see [§6 Blockers](#6-blockers-found-in-the-code).

---

## 1. Cluster topology — operators once, namespaces many

Cluster-wide components are installed by `k8s/gardener_init/shoot-cluster-init.sh` (kind: `make up`).
Each namespace is one Flux `HelmRelease` of our chart, which renders the app tier **and** the data-tier CRs.

```mermaid
flowchart TB
    subgraph cluster["Gardener shoot (e.g. ai-trust-test)"]
        direction TB
        subgraph platform["Cluster-wide — installed once by shoot-cluster-init.sh"]
            direction LR
            traefik["Traefik<br/>Ingress controller"]
            flux["Flux + OCM controller"]
            ms["metrics-server<br/>(feeds HPA)"]
            cnpg["CloudNativePG<br/>operator"]
            chop["ClickHouse<br/>operator"]
            s3op["Object-store<br/>operator / service<br/>[OPEN]"]
        end

        subgraph nsMain["namespace: ai-trust"]
            appA["App tier<br/>Deployments + HPA"]
            crA["Data CRs<br/>Cluster · CHI · Bucket"]
        end
        subgraph nsDev["namespace: &lt;github-user&gt;"]
            appB["App tier<br/>Deployments + HPA"]
            crB["Data CRs<br/>Cluster · CHI · Bucket"]
        end
        subgraph nsPr["namespace: &lt;pr-author&gt;"]
            appC["App tier<br/>Deployments + HPA"]
            crC["Data CRs<br/>Cluster · CHI · Bucket"]
        end
    end

    flux -- "HelmRelease per namespace" --> nsMain & nsDev & nsPr
    cnpg -. reconciles .-> crA & crB & crC
    chop -. reconciles .-> crA & crB & crC
    s3op -. reconciles .-> crA & crB & crC
    traefik --> appA & appB & appC
```

| Layer | Today | Target |
|---|---|---|
| Postgres | `templates/postgres.yaml` StatefulSet per namespace | CNPG `Cluster` CR per namespace (databases `ai_trust`, `keycloak`, `openfga`) |
| ClickHouse | `templates/clickhouse.yaml` StatefulSet per namespace | `ClickHouseInstallation` (+ `ClickHouseKeeperInstallation` when replicated) per namespace |
| Object storage | `templates/minio.yaml` StatefulSet per namespace — **MinIO CE is archived, see [§5.3](#53-object-storage)** | **[OPEN]** per-namespace bucket + access key on a cluster-wide S3 service, or provider S3 |
| CI RBAC | `k8s/gardener_init/rbac.yaml` | must also grant `create/patch` on the operator CRDs in the namespace |

---

## 2. App tier — request path

All traffic enters via Traefik and oauth2-proxy. Every hop below is a `ClusterIP` Service in front of a
Deployment; any pod of a Deployment can serve any request.

```mermaid
flowchart LR
    user(["Browser"]) --> ing["Traefik Ingress"]
    ing --> o2p["oauth2-proxy<br/>Deployment ×N<br/>(cookie session — stateless)"]
    o2p --> shell["shell nginx<br/>Deployment ×N"]
    shell --> fe["MFE frontends<br/>Deployment ×N each"]
    shell --> be["Backends (FastAPI)<br/>registry · compliance · overview ·<br/>users · audit · admin · indexing<br/>Deployment ×N each"]
    be --> fga["OpenFGA<br/>Deployment ×N"]
    be --> emb["embedding-service<br/>Deployment ×N"]
    o2p -.-> kc["Keycloak<br/>Deployment ×N<br/>(needs prod cache mode)"]
    be ==> data[("Data tier<br/>Postgres · ClickHouse · S3")]
```

## 3. App tier — autoscaling control loop

```mermaid
flowchart LR
    ms["metrics-server"] -- "CPU / memory per pod" --> hpa["HorizontalPodAutoscaler<br/>min / max replicas<br/>target utilisation"]
    hpa -- "scale replicas" --> dep["Deployment"]
    dep --> rs["ReplicaSet"]
    rs --> p1["pod · node A"]
    rs --> p2["pod · node B"]
    rs --> p3["pod · node C"]
    pdb["PodDisruptionBudget<br/>minAvailable: 1"] -. "protects during drain/upgrade" .-> rs
    tsc["topologySpreadConstraints<br/>maxSkew 1 per node / zone"] -. "placement" .-> rs
    probes["readiness + liveness probes"] -. "traffic gating / restart" .-> p1 & p2 & p3
```

Requirements per scalable Deployment (all currently **missing** from the chart):

| Item | Why |
|---|---|
| `resources.requests` (cpu, memory) | HPA utilisation is computed *relative to requests*; without them HPA cannot scale. Also #246 "resource limits". |
| `resources.limits.memory` | Bounds a leaking pod; CPU limit optional (throttling). |
| `HorizontalPodAutoscaler` (`autoscaling/v2`) | CPU target as baseline; custom metrics later if needed. |
| `PodDisruptionBudget` | Only rendered when `minReplicas > 1`, otherwise it blocks node drains. |
| `topologySpreadConstraints` | Replicas land on different nodes (#246 acceptance criterion). |
| Readiness probe on every container | oauth2-proxy and shell have readiness but **no liveness** today. |
| `terminationGracePeriodSeconds` + `preStop` | Scale-down must not cut in-flight requests / LLM calls. |

Optional later: **KEDA** to scale `document-indexing-worker` on Postgres queue depth
(`document_versions.status = 'pending'`) instead of CPU.

---

## 4. Workload classification

| Workload | Today | Target kind | Tier | Scaling | Notes / blocker |
|---|---|---|---|---|---|
| MFE frontends (nginx static) | Deployment ×1 | Deployment | App | HPA | Safe |
| shell (nginx) | Deployment ×1 | Deployment | App | HPA | Add liveness probe |
| oauth2-proxy | Deployment ×1 | Deployment | App | HPA | Cookie session store → stateless; same cookie secret on all pods. Add liveness. |
| overview / compliance / users / audit / admin backends | Deployment ×1 | Deployment | App | HPA | Mind Postgres connection budget ([§5.1](#51-postgresql--cloudnativepg)) |
| ai-system-registry backend | Deployment ×1 | Deployment | App | HPA **after fix** | In-process `BackgroundTasks` for LLM prefill — see [§6](#6-blockers-found-in-the-code) |
| document-indexing backend | Deployment ×1 | Deployment | App | HPA | Safe |
| document-indexing-worker | Deployment ×1 | Deployment | App | HPA / KEDA | Claims jobs with `FOR UPDATE SKIP LOCKED` → safe to run N |
| embedding-service | **StatefulSet** + RWO `hf-cache` | **Deployment** | App | HPA (CPU) | State is only a model cache → bake model into image or `emptyDir`; no RWX needed |
| OpenFGA | Deployment ×1 | Deployment | App | HPA | Stateless (Postgres datastore) |
| Keycloak | Deployment ×1, `start-dev` | Deployment | App | Fixed 2–3 | Needs production mode + clustered cache — see [§6](#6-blockers-found-in-the-code) |
| audit-flush-worker | Deployment ×1 | Deployment | App | **Fixed 1** | Select → insert → delete, no row claiming; 2 replicas double-flush |
| policy-checker-worker `[MVP-off]` | Deployment ×1 | Deployment | App | **Fixed 1** | No locking; duplicate alert events |
| otel-collector / rmq-bridge / consumer `[MVP-off]` | Deployment ×1 | Deployment | App | HPA | Out of MVP scope |
| cognee-eval-backend | StatefulSet + RWO | StatefulSet (keep) | App, single-writer | **Fixed 1** | SQLite + local graph; RWX + N writers would corrupt it |
| PostgreSQL | StatefulSet + RWO | CNPG `Cluster` | Data | Operator replicas | [§5.1](#51-postgresql--cloudnativepg) |
| ClickHouse | StatefulSet + RWO | `ClickHouseInstallation` | Data | Operator replicas | [§5.2](#52-clickhouse--clickhouse-operator) |
| MinIO | StatefulSet + RWO | **[OPEN]** | Data | Operator / external | [§5.3](#53-object-storage) |
| Jobs (migrate, provision, init) | Job | Job | — | — | Unchanged; `minio-init` needs replacing with the object store |

---

## 5. Data tier — scaled by operators

### 5.1 PostgreSQL — CloudNativePG

```mermaid
flowchart LR
    app["App pods"] --> pool["Pooler (PgBouncer)<br/>Deployment ×2"]
    pool --> rw["Service *-rw"]
    app -. "read-only queries (optional)" .-> ro["Service *-ro"]
    rw --> pri[("primary<br/>PVC RWO")]
    ro --> r1[("replica 1<br/>PVC RWO")]
    ro --> r2[("replica 2<br/>PVC RWO")]
    pri -- "streaming replication" --> r1 & r2
    op["CNPG operator"] -. "failover: promote replica,<br/>repoint *-rw" .-> pri
    pri -- "WAL archive + base backups" --> bk[("Object storage<br/>backup bucket")]
```

- One `Cluster` per namespace, holding the `ai_trust`, `keycloak` and `openfga` databases (today all three
  share the single `postgres` StatefulSet).
- Apps connect to the stable `-rw` Service name — failover is transparent apart from a reconnect
  (`pool_pre_ping` is already on in `libs/persistence/database.py`).
- **Connection budget:** each backend pod opens up to 5 + 10 connections. `max pods × 15` across all
  backends must stay below `max_connections` → add a CNPG `Pooler` once HPA maximums grow.
- **pgvector** is required (`values.yaml` uses `pgvector/pgvector:pg16`) → use a CNPG image that bundles it
  (verify) or build one.
- **Migration:** `pg_dump`/`pg_restore` or CNPG `bootstrap.initdb.import` from the old StatefulSet.

### 5.2 ClickHouse — ClickHouse operator

```mermaid
flowchart LR
    w["audit backend +<br/>audit-flush-worker"] --> svc["Service<br/>clickhouse"]
    svc --> c1[("replica 1<br/>PVC RWO")]
    svc --> c2[("replica 2<br/>PVC RWO")]
    c1 <-->|ReplicatedMergeTree| c2
    c1 & c2 --- keeper["ClickHouse Keeper ×3<br/>(coordination)"]
    c1 & c2 -- "cold tier > 7 days" --> s3[("Object storage<br/>clickhouse bucket")]
    op["ClickHouse operator<br/>(Altinity — mature;<br/>official — since 2026-01)"] -. reconciles .-> c1 & c2 & keeper
```

- **Code change required before replicas > 1:** tables use `MergeTree` / `ReplacingMergeTree`
  (`libs/clickhouse/migrations/0001–0003`, `migrate.py`). Replication needs `Replicated*MergeTree`
  engines, `ON CLUSTER` DDL and Keeper — plain engines on 2 replicas silently diverge.
- **Cold-tier coupling:** `storage.xml` sets `send_metadata=false`, so the map of cold parts lives only on the
  ClickHouse PVC. Backups must cover PVC and bucket consistently.
- Lower urgency than Postgres: audit writes are buffered in Postgres first, so a short ClickHouse
  outage delays the archive rather than losing events.

### 5.3 Object storage

```mermaid
flowchart LR
    apps["compliance · registry ·<br/>indexing · admin"] -- "S3 API" --> s3svc["S3 endpoint"]
    ch["ClickHouse cold tier"] -- "S3 API" --> s3svc
    browser(["Browser"]) -- "presigned GET only" --> ing["Ingress<br/>(GET/HEAD + signature)"] --> s3svc
    s3svc --> store[("Replicated object store<br/>[OPEN]")]
```

- **MinIO Community Edition is archived** (maintenance mode Dec 2025, repo read-only 2026), ships no images
  or security fixes, and the pinned `RELEASE.2025-09-07` is reported affected by several 2026 CVEs.
  Today the full S3 API is exposed via `ingress.minioHost`. Tracked as a separate urgent item.
- The app uses only plain S3 (put/get/delete/list/copy, presigned GET) → any S3-compatible store works.
- Candidates: **SeaweedFS** (Apache-2.0, preferred), Garage (AGPLv3), Silo fork (AGPLv3, short-term bridge),
  provider object storage for `ai-trust-main`. Licence suitability → Legal / OSPO.

---

## 6. Blockers found in the code

App-tier workloads that must be fixed before `replicas > 1` / HPA is enabled for them:

| # | Blocker | Where | Fix direction |
|---|---|---|---|
| 1 | No `resources` on any workload | all templates | Add requests/limits per workload in `values.yaml` |
| 2 | LLM prefill/classification run as in-process FastAPI `BackgroundTasks`; a pod killed by scale-down or rollout loses the run and leaves `llm_status = "pending"` | `ai-system-registry/backend/app/routers/assessment.py` (`background_tasks.add_task`, e.g. L750), `intake.py`, `workflow.py` | Move to a DB-queued worker with `SKIP LOCKED` (pattern of `document-indexing-worker`), or add lease + stale-run recovery |
| 3 | Keycloak runs `start-dev` → local in-memory cache, not clusterable | `templates/keycloak.yaml` (`args: ["start-dev", …]`) | `start` (production) + `KC_CACHE=ispn`, `KC_CACHE_STACK=kubernetes` + headless Service |
| 4 | audit-flush-worker has no row claiming | `audit-flush-worker/` (select → insert → `delete`) | Keep at 1, or claim with `SKIP LOCKED` |
| 5 | ClickHouse tables not replicated engines | `libs/clickhouse/migrations/` | `Replicated*MergeTree` + Keeper before CH replicas > 1 |
| 6 | embedding-service is a StatefulSet for a cache | `templates/document-indexing.yaml` | Deployment; model in image or `emptyDir` |
| 7 | oauth2-proxy, shell lack liveness probes | `templates/oauth2-proxy.yaml`, `shell.yaml` | Add liveness |

---

## 7. Environment profiles

| Setting | kind (local) | `ai-trust-test` dev/PR namespace | `ai-trust-main` / `ai-trust` |
|---|---|---|---|
| App replicas | 1, HPA off | HPA min 1 / max 2 | HPA min 2 / max N, PDB on |
| Topology spread | — | per node (best effort) | per node / zone (enforced) |
| Postgres (CNPG instances) | 1 | 1 | 3 (primary + 2 replicas) |
| ClickHouse | 1 replica, no Keeper | 1 replica | 2 replicas + Keeper ×3 |
| Object storage | single in-chart pod | **[OPEN]** shared service, own bucket/key | **[OPEN]** shared service or provider S3 |
| Service type | NodePort (kept, per #246) | ClusterIP + Ingress | ClusterIP + Ingress |
| Backups | none | none / short retention | CNPG WAL archive + CH backup |

All values are set through `values-*.yaml` / `k8s/env/<cluster>/.env` → Flux values, so the same chart
serves all three.

---

## 8. Open decisions

| # | Decision | Recommendation (not yet agreed) |
|---|---|---|
| D1 | Data-tier HA mechanism | **Agreed direction: operators** (CNPG first, ClickHouse operator second) |
| D2 | Object store topology | Cluster-wide S3 service with per-namespace bucket + access key; provider S3 on main if available |
| D3 | MinIO exposure / CVEs | Separate urgent issue: restrict ingress, swap to maintained build, replace `mc` |
| D4 | ClickHouse operator choice | Altinity (maturity) unless the official operator reaches Day-2 parity |
| D5 | Registry background jobs | DB-queued worker (needed before registry HPA) |
| D6 | Autoscaling metric | CPU via HPA first; KEDA for indexing-worker queue later |

## References

- CloudNativePG — <https://cloudnative-pg.io/documentation/current/>
- Altinity ClickHouse operator — <https://github.com/altinity/clickhouse-operator>
- ClickHouse official operator — <https://clickhouse.com/docs/products/kubernetes-operator/overview>
- Kubernetes HPA — <https://kubernetes.io/docs/tasks/run-application/horizontal-pod-autoscale/>
- Keycloak caching / clustering — <https://www.keycloak.org/server/caching>
- MinIO CE status — <https://www.infoq.com/news/2025/12/minio-s3-api-alternatives>
