# CI/CD Pipeline

## Clusters

| Cluster (`gardener_cluster`) | Purpose | Namespaces | Gardener landscape · project · shoot | App URL |
|---|---|---|---|---|
| `ai-trust-main` | production | `ai-trust` only | `cc-one` (OpenStack) · `ai-trust` · `ai-trust-main` | `https://ai-trust-main.ai-trust.shoot.gardener.cc-one.showroom.apeirora.eu` |
| `ai-trust-dev` | development | one per developer / PR author | IC · `dev` · `ai-trust` | `https://<ns>.ai-trust.dev.shoot.gardener.ic.showroom.apeirora.eu` |

The cluster name is the repo-side identifier (`k8s/env/<cluster>/`, workflow inputs). With
`gardenctl` and the Gardener dashboard use the Gardener names — `ai-trust-dev` is shoot `ai-trust` in
project `dev`.

---

## Deploy flow

| Path | Actor | Cluster auth | Use |
|---|---|---|---|
| **GitHub Actions** — `build-push-deploy.yml`, `pr-deployment-test.yml` | CI | [Structured Authentication](#github-actions--structured-authentication) — GitHub OIDC token → 1 h ServiceAccount token | every deploy |
| **Local machine** — `k8s/scripts/deploy-to-gardener.sh` | Gardener admin | personal shoot admin kubeconfig | [fallback](#local-machine--gardener-admin-fallback) when GitHub auth fails |

Every deploy is **namespace-scoped**: one run deploys exactly one namespace, and the cluster keeps one
independent OCM + Flux CR set per namespace. In the diagram below, **`NS`** is that namespace —
`ai-trust` on `ai-trust-main`, the developer/PR-author name on `ai-trust-dev`.

```mermaid
flowchart LR
    subgraph github["🐙 GitHub"]
        direction TB

        subgraph ghcr["📦 GHCR — ghcr.io/AI-Trust-Services"]
            direction TB
            image_artifacts["Image artifacts<br/>name:NS-sha"]
            chart_artifact["Chart artifact<br/>charts/ai-trust-<br/>platform:0.0.0-NS-sha"]
            component_artifact["OCM component descriptor<br/>0.0.0-NS-sha"]
        end

        subgraph actions["⚙️ GitHub Actions — build-push-deploy.yml"]
            direction LR
            resolve_ns["Resolve namespace NS<br/>ai-trust-main → ai-trust<br/>else namespace input<br/>or github.actor"]
            build_images["Build Docker images<br/>~22 services"]
            build_chart["Build Helm chart<br/>helm package"]
            build_component["Build OCM component<br/>0.0.0-NS-sha<br/>refs chart + images"]
            deploy["Deploy step<br/>bootstrap.sh +<br/>kubectl apply OCM CRs<br/>NAMESPACE substituted"]
            resolve_ns --> build_images --> build_chart --> build_component --> deploy
        end

        build_images -. push .-> image_artifacts
        build_chart -. push .-> chart_artifact
        build_component -. push .-> component_artifact
    end

    subgraph local["💻 Local machine — fallback"]
        direction TB
        admin_deploy["Gardener admin<br/>deploy-to-gardener.sh<br/>existing OCM version<br/>bootstrap.sh +<br/>kubectl apply OCM CRs"]
    end

    subgraph cluster["🟪 Gardener Shoot Cluster"]
        direction LR

        subgraph ocm["OCM — resolves pinned component · namespace ocm-system"]
            direction LR
            component_version["ComponentVersion<br/>ai-trust-platform-NS<br/>semver: 0.0.0-NS-sha"]
            resource["Resource<br/>ai-trust-platform-chart-NS"]
            component_version --> resource
        end

        subgraph flux["Flux — reconciles desired state · namespace ocm-system"]
            direction LR
            flux_deployer["FluxDeployer<br/>ai-trust-NS"]
            helm_release["HelmRelease ai-trust-NS<br/>targetNamespace: NS<br/>valuesFrom:<br/>ai-trust-flux-values-NS"]
            flux_deployer --> helm_release
        end

        subgraph helm["Helm — renders + applies chart"]
            direction TB
            workloads["helm upgrade --install<br/>ai-trust-NS in namespace NS<br/><br/>Pods: registry, compliance,<br/>monitoring, alerts, dta,<br/>overview, users, audit,<br/>admin, shell, …"]
        end

        resource --> flux_deployer
        helm_release -->|helm-controller| workloads
    end

    deploy -->|"GitHub OIDC → SA token<br/>new component version<br/>triggers upgrade"| component_version
    admin_deploy -.->|"personal admin kubeconfig<br/>pins component version"| component_version
    component_artifact -. pulled by .-> component_version
    image_artifacts -. pulled by .-> workloads
    chart_artifact -. resolved by .-> resource

    classDef node fill:#f0edff,stroke:#8f8f99,stroke-width:1px,color:#202124
    classDef fallback fill:#fdf3ef,stroke:#8f8f99,stroke-width:1px,stroke-dasharray:4 3,color:#202124
    class resolve_ns,build_images,build_chart,build_component,deploy,image_artifacts,chart_artifact,component_artifact,component_version,resource,flux_deployer,helm_release,workloads node
    class admin_deploy fallback
    style github fill:#fffde7,stroke:#c9c5ae,stroke-width:1px,color:#202124
    style local fill:#fffde7,stroke:#c9c5ae,stroke-width:1px,stroke-dasharray:4 3,color:#202124
    style cluster fill:#fffde7,stroke:#c9c5ae,stroke-width:1px,color:#202124
    style actions fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style ghcr fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style ocm fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style flux fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style helm fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    linkStyle default stroke:#777982,stroke-width:1px
```

**Flow:** **GitHub Actions** resolves the target namespace first, then builds the Docker images, the
Helm chart, and the OCM component — every artifact tagged `NS-<sha>` and pushed to **GHCR**. The
deploy step (`.github/actions/apply-to-cluster`) authenticates via Structured Authentication, runs
`bootstrap.sh` (namespace, secrets, ConfigMaps) and applies the OCM CRs to the **Gardener cluster**
with `${NAMESPACE}` and `${OCM_VERSION}` substituted, where a new component version triggers the chain
**OCM → Flux → Helm**: OCM resolves the pinned component, Flux creates/reconciles the `HelmRelease`
`ai-trust-NS` (it lives in `ocm-system`, with `targetNamespace: NS`), and Helm runs
`helm upgrade --install ai-trust-NS -n NS` to roll the pods. The deploy step then force-reconciles a
`Stalled` HelmRelease and polls it every 60 s for up to 15 min, failing fast on
`InstallFailed`/`UpgradeFailed`. The **local fallback** enters at the same point with an
already-published version — it builds nothing.

**How `NS` is resolved** (`prepare` job in `build-push-deploy.yml`, or `compute-vars` for the
`garden-deploy` label path, then `apply-to-cluster`):

| Target | Namespace |
|---|---|
| `ai-trust-main` | always `ai-trust` — the platform's long-running namespace, never derived |
| `garden-deploy` label on a PR | the PR author's GitHub username, lowercased |
| any other cluster | the `namespace` workflow input, else `github.actor` lowercased |
| fallback in `apply-to-cluster` | `K8S_NAMESPACE` from `k8s/env/<cluster>/.env`, else `ai-trust` |

### One cluster, many namespaces

A single shoot cluster runs **one** OCM controller and **one** Flux, both of which manage an
independent block of objects per namespace, so several deployments coexist on the same cluster
without touching each other. The two clusters use that capability very differently.

**`ai-trust-main` — production.** The namespace is always `ai-trust`, never derived from the actor.
Every push to `main` deploys automatically; images, chart and OCM version are prefixed
`ai-trust-main-<sha>` (not the namespace name).

```mermaid
flowchart TB
    subgraph gha["⚙️ GitHub Actions — build-push-deploy.yml"]
        t_main["push to main<br/>cluster: ai-trust-main<br/>tag prefix: ai-trust-main-&lt;sha&gt;"]
    end

    subgraph cluster["🟪 Gardener shoot: ai-trust-main — production"]
        subgraph ocmsys["namespace: ocm-system — OCM + Flux"]
            crs_main["ComponentVersion ai-trust-platform-ai-trust<br/>Resource ai-trust-platform-chart-ai-trust<br/>FluxDeployer + HelmRelease ai-trust-ai-trust<br/>Secret ai-trust-flux-values-ai-trust"]
        end

        subgraph nss["Workload namespace — fixed, never derived"]
            ns_main["namespace: ai-trust<br/>release ai-trust-ai-trust<br/>pods · PVCs · secret ai-trust-env<br/>host: shoot-domain"]
        end

        crs_main -->|helm-controller| ns_main
    end

    t_main --> crs_main

    classDef nsMain fill:#e7effc,stroke:#8f8f99,stroke-width:1px,color:#202124
    class t_main,crs_main,ns_main nsMain
    style gha fill:#fffde7,stroke:#c9c5ae,stroke-width:1px,color:#202124
    style cluster fill:#fffde7,stroke:#c9c5ae,stroke-width:2px,color:#202124
    style ocmsys fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style nss fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    linkStyle default stroke:#777982,stroke-width:1px
```

**`ai-trust-dev` — development.** One namespace per developer, named after the lowercased GitHub
actor (or the explicit `namespace` workflow input). Deploys are on demand: adding the `garden-deploy`
label to a PR builds that PR's branch and rolls it into the author's own namespace
(`.github/workflows/pr-deployment-test.yml` pins `gardener_cluster: ai-trust-dev`). Several
developers therefore hold independent full-stack environments on the same shoot at the same time.

```mermaid
flowchart TB
    subgraph gha["⚙️ GitHub Actions — one run per developer"]
        t_alice["garden-deploy label on PR 101<br/>namespace: alice"]
        t_bob["garden-deploy label on PR 102<br/>namespace: bob"]
    end

    subgraph cluster["🟪 Gardener shoot: ai-trust-dev — development"]
        subgraph ocmsys["namespace: ocm-system — shared OCM controller + Flux, one CR set per namespace"]
            crs_alice["ComponentVersion ai-trust-platform-alice<br/>Resource ai-trust-platform-chart-alice<br/>FluxDeployer + HelmRelease ai-trust-alice<br/>Secret ai-trust-flux-values-alice"]
            crs_bob["ComponentVersion ai-trust-platform-bob<br/>Resource ai-trust-platform-chart-bob<br/>FluxDeployer + HelmRelease ai-trust-bob<br/>Secret ai-trust-flux-values-bob"]
        end

        subgraph nsAlice["namespace: alice — own pods, DB, storage, URL"]
            ns_alice["release ai-trust-alice<br/>pods · PVCs · secret ai-trust-env<br/>host: alice.shoot-domain"]
        end

        subgraph nsBob["namespace: bob — own pods, DB, storage, URL"]
            ns_bob["release ai-trust-bob<br/>pods · PVCs · secret ai-trust-env<br/>host: bob.shoot-domain"]
        end

        crs_alice -->|helm-controller| ns_alice
        crs_bob -->|helm-controller| ns_bob
    end

    t_alice --> crs_alice
    t_bob --> crs_bob

    classDef nsAlice fill:#e6f5ea,stroke:#8f8f99,stroke-width:1px,color:#202124
    classDef nsBob fill:#fdeae2,stroke:#8f8f99,stroke-width:1px,color:#202124
    class t_alice,crs_alice,ns_alice nsAlice
    class t_bob,crs_bob,ns_bob nsBob
    style gha fill:#fffde7,stroke:#c9c5ae,stroke-width:1px,color:#202124
    style cluster fill:#fffde7,stroke:#c9c5ae,stroke-width:2px,color:#202124
    style ocmsys fill:#fffef2,stroke:#d8d3b8,stroke-width:1px,color:#202124
    style nsAlice fill:#f2fbf5,stroke:#bfe3c9,stroke-width:1px,color:#202124
    style nsBob fill:#fdf3ef,stroke:#eecdbf,stroke-width:1px,color:#202124
    linkStyle default stroke:#777982,stroke-width:1px
```

| Scope | Objects |
|---|---|
| **Per namespace** | ComponentVersion `ai-trust-platform-<ns>`, Resource `ai-trust-platform-chart-<ns>`, FluxDeployer + HelmRelease `ai-trust-<ns>`, Secret `ai-trust-flux-values-<ns>` (all in `ocm-system`) · namespace `<ns>` with all pods, PVCs, Ingress, `ai-trust-env` secret, `ghcr-pull-secret` · TLS cert `<ns>/ai-trust-tls` + DNS name · image/chart/OCM version prefix `<ns>-<sha>` |
| **Shared per cluster** | OCM controller, Flux controllers, Traefik ingress controller and its LB Service (each namespace's hostnames are *merged* into the `dns.gardener.cloud/dnsnames` annotation, not overwritten), the `ocm-system` namespace, `ghcr-credentials` secret |

Hostnames follow the namespace: the `ai-trust` namespace uses the bare shoot domain, every other
namespace gets `<ns>.<shoot-domain>`, `keycloak.<ns>.<shoot-domain>`, `minio.<ns>.<shoot-domain>`
(`k8s/env/<cluster>/.env` templates these with `${NAMESPACE}`). Because image tags and OCM versions
are prefixed per namespace, concurrent deployments can never resolve each other's artifacts.

A namespace must be provisioned once before its first deploy (cert, DNS, namespace-scoped CI RBAC):

```bash
bash k8s/gardener_init/shoot-cluster-init.sh ai-trust-dev --namespace=<github-username>
```

Without it the deploy fails — the CI identity holds no rights in an unprovisioned namespace.

---

## Trigger rules

`<sha>` is the 12-character short SHA; `<ns>` the resolved namespace.

| Event | Namespace | Images built | OCM published | Deploys to |
|---|---|---|---|---|
| Push to `main` | `ai-trust` | ✓ `ai-trust-main-<sha>` | ✓ `0.0.0-ai-trust-main-<sha>` | `ai-trust-main` / `ai-trust` (automatic) |
| `garden-deploy` label on a PR | `<pr-author>` | ✓ `<pr-author>-<sha>` | ✓ `0.0.0-<pr-author>-<sha>` | `ai-trust-dev` / `<pr-author>` |
| `garden-reinstall` label on a PR | `<pr-author>` | ✓ `<pr-author>-<sha>` | ✓ `0.0.0-<pr-author>-<sha>` | `ai-trust-dev` / `<pr-author>` — after a forced namespace wipe |
| `workflow_dispatch` → `ai-trust-dev` | input, else `github.actor` | ✓ `<ns>-<sha>` | ✓ `0.0.0-<ns>-<sha>` | `ai-trust-dev` / `<ns>` |
| `workflow_dispatch` → `ai-trust-main` | `ai-trust` (forced) | ✓ `ai-trust-main-<sha>` | ✓ `0.0.0-ai-trust-main-<sha>` | `ai-trust-main` / `ai-trust` |
| Local `deploy-to-gardener.sh` (Gardener admin) | `--namespace` | — reuses an existing tag | — reuses an existing version | `--cluster` / `--namespace` |

The tag prefix for `ai-trust-main` is the **cluster** name, not its namespace (`ai-trust-main-<sha>`,
not `ai-trust-<sha>`) — otherwise it would collide with an `ai-trust` namespace on another cluster.

---

## PR deployment test — `garden-deploy` label

`.github/workflows/pr-deployment-test.yml` builds a PR branch and deploys it to the PR author's
namespace on `ai-trust-dev`, so several PRs can be validated on the cluster concurrently. Adding the
`garden-deploy` label triggers it (`on: pull_request [labeled]`).

The entire pipeline runs as **one job** (`namespace-deployment-test`) whose steps chain the composite
actions `compute-vars` → `build-images` → `package-chart` → `publish-ocm` → `apply-to-cluster`. That
single job's success/failure **is** the PR check — there is no separate `deploy-test` commit status.

1. **authorize** — only an org member (repo `admin`/`write`/`maintain`) may trigger it; anyone else
   gets a rejection comment and the step exits non-zero (failing the job/check).
2. **build** — `compute-vars` resolves the namespace (PR author, lowercased) and the `<ns>-<sha>`
   tag; `build-images` checks out the PR head SHA and builds every image in parallel with
   `docker buildx bake` (`docker-bake.hcl`).
3. **publish + deploy** — `package-chart` and `publish-ocm` push the chart and OCM component, then
   `apply-to-cluster` deploys into the author's namespace — a full build + OCM publish + namespaced
   deploy, all inline (no `workflow_call` into `build-push-deploy.yml`).
4. **report** — success/failure PR comments (and app-URL comments on linked issues) via `if: success()`
   / `if: failure()` steps that never mask the job's own conclusion.

### `garden-reinstall` — deploy from a clean namespace

The `garden-reinstall` label runs the **same workflow and the same job** as `garden-deploy` (the job
`if:` accepts either label; a job-level `REINSTALL` flag gates two extra steps). Use it when an in-place
upgrade is not enough — stale PVC data (postgres, clickhouse, minio, document-indexing, cognee-eval
StatefulSets keep their PVCs across `helm uninstall`), leftover pods/jobs, or a wedged HelmRelease.
Like `garden-deploy` the label stays on the PR; remove and re-add it to run again.

The wipe overlaps the image build instead of adding to it:

1. **Start (right after `compute-vars`)** — composite action `reinstall-cleanup-start` authenticates to
   the shoot cluster early (same pattern as `integration-tests.yml`) and launches
   `k8s/scripts/uninstall-namespace.sh <ns>` **detached** (`setsid nohup`), writing a log, PID and
   exit-code file under `$RUNNER_TEMP`. It uses its own copy of the kubeconfig, because
   `apply-to-cluster` re-authenticates later and rewrites the workspace one.
2. **Build / package / publish** run as usual while the cleanup works.
3. **Wait (right before `Deploy to cluster`)** — the step *Wait for namespace cleanup* blocks until the
   exit-code file appears (timeout 15 min), prints the cleanup log, and **fails the job** if the cleanup
   failed, timed out, or its process died. The deploy therefore never starts on a half-cleaned namespace.
   The existing failure steps resolve the seeded commit statuses to `error` as for any failed deploy.

`uninstall-namespace.sh` order (all deletes `--ignore-not-found`, idempotent):

| # | Action | Why |
|---|---|---|
| 1 | delete FluxDeployer `ai-trust-<ns>` (`ocm-system`) | first — otherwise it recreates the HelmRelease |
| 2 | delete HelmRelease `ai-trust-<ns>`, wait ≤120 s | Flux runs `helm uninstall`; if it hangs, **finalizers are stripped** |
| 3 | delete StatefulSets, Deployments, Jobs (`--all`) in `<ns>` | controllers go before pods, so pods are not respawned |
| 4 | delete ReplicaSets, Pods `--all --force --grace-period=0` | |
| 5 | delete PVCs `--all --force --grace-period=0` | after pods, so PVC protection can release |
| 6 | verify pods/StatefulSets/PVCs are gone | PVCs still `Terminating` after ≤120 s get their finalizers stripped; exit non-zero if anything remains |

**Deliberately kept:** the namespace itself, all Secrets/ConfigMaps (incl. the TLS cert secret), the
Gardener `Certificate`, the Traefik ServersTransport, the RBAC Roles (all provisioned once by
`shoot-cluster-init.sh`, not recreatable by CI), and the OCM `Resource`/`ComponentVersion` (re-applied
by `apply-to-cluster`). Guards: the script refuses an invalid name and the protected namespaces
(`default`, `kube-*`, `ocm-system`, `flux-system`, `ai-trust`, `traefik`); a namespace that does not exist
yet is a no-op (first deploy).

**RBAC prerequisite.** The CI service account cannot delete Pods/StatefulSets/ReplicaSets with the base
`rbac.yaml`. `k8s/gardener_init/rbac-reinstall.yaml` grants exactly that per namespace, and
`shoot-cluster-init.sh` applies it **only for the `ai-trust-dev` cluster** (`ai-trust-main` keeps its
least-privilege RBAC). Namespaces initialised before this feature need a **one-time re-run**:
```bash
bash k8s/gardener_init/shoot-cluster-init.sh ai-trust-dev --namespace=<github-username>
```
Otherwise the cleanup's `kubectl auth can-i` preflight fails the job immediately with that exact hint.

---

## Authentication

### GitHub Actions — Structured Authentication

CI stores no kubeconfig and no cluster credential. Each shoot's kube-apiserver trusts GitHub's OIDC
issuer through
[Structured Authentication](https://gardener.cloud/docs/guides/applications/app-ci-cd/#configure-structured-authentication-in-the-garden-cluster)
— the pattern Gardener documents for application CI/CD. The GitHub identity is used for exactly one
call, minting the `ocm-system/github-actions` ServiceAccount token; every later step runs as that
ServiceAccount.

```mermaid
sequenceDiagram
    autonumber
    participant GHA as GitHub Actions job
    participant GH as GitHub OIDC issuer
    participant API as Shoot kube-apiserver
    GHA->>GH: request ID token (aud = GARDENER_OIDC_AUDIENCE)
    GH-->>GHA: signed JWT (short-lived)
    GHA->>API: TokenRequest for SA ocm-system/github-actions (bearer = JWT)
    Note over API: Structured Authentication (garden-side ConfigMap)<br/>checks issuer, audience, org ID, repo ID, lifetime ≤ 2h<br/>→ User "github.com:<org-id>:<repo-id>"
    Note over API: RBAC (k8s/gardener_init/rbac.yaml, shoot-side)<br/>allows serviceaccounts/token create
    API-->>GHA: ServiceAccount token (1h)
    GHA->>API: bootstrap.sh, OCM CRs, helm — all as the ServiceAccount
```

- **Garden side** (Gardener project `admin`): ConfigMap `ai-trust-platform-github-actions-auth`
  (`k8s/gardener_init/structured-auth-configmap.yaml`) in the project namespace — `garden-dev` for
  `ai-trust-dev` — referenced by the Shoot's `spec.kubernetes.kubeAPIServer.structuredAuthentication`.
- **Shoot side** (team, shoot admin): RBAC for the GitHub identity and the ServiceAccount, per
  namespace, applied by `shoot-cluster-init.sh`.

> **`ai-trust-dev` today:** the ConfigMap applied by the landscape admin carries an extra
> `claimValidationRule` admitting only `build-push-deploy.yml` on `push` / `workflow_dispatch`. The
> `garden-deploy` / `garden-reinstall` labels and `integration-tests.yml` are rejected there until it is
> removed — use [`workflow_dispatch`](#manual-deploy-commands) or the local fallback below.

### Local machine — Gardener admin (fallback)

If GitHub cannot authenticate to a shoot, a Gardener admin upgrades the namespace from their own
machine with `k8s/scripts/deploy-to-gardener.sh`. This is the safe fallback: it assumes an admin
actor and uses that person's **personal shoot kubeconfig**, so no credential is created, shared or
stored in GitHub, and every call is attributable to the admin's own identity. It deploys an OCM
version CI has **already published** and runs the same steps as `apply-to-cluster` — it builds nothing.

```bash
gardenctl target --garden <landscape> --project dev --shoot ai-trust    # ai-trust-dev
eval "$(gardenctl kubectl-env bash)"
cp secrets.env.example secrets.env && chmod 600 secrets.env   # once — same keys as the GitHub secrets

bash k8s/scripts/deploy-to-gardener.sh --cluster=ai-trust-dev \
  --namespace=<github-username> --ocm-version=<tag-prefix>-<sha12>   # without "0.0.0-"
```

It overwrites the repo-root `.env` — back up your kind `.env` first. Full runbook →
[k8s/README.md](../k8s/README.md#deploy-to-gardener-from-a-local-machine-shoot-admin-kubeconfig).

---

## Two secrets, two namespaces

Flux resolves `valuesFrom` secrets relative to the HelmRelease's own namespace (`ocm-system`). Flux v2
has no cross-namespace `valuesFrom` support, so two secrets are maintained **per namespace**:

| Secret | Namespace | Contents | Used by |
|---|---|---|---|
| `ai-trust-env` | `<ns>` | Full credential set from `.env` + computed URLs | Helm chart pods via `envFrom` |
| `ai-trust-flux-values-<ns>` | `ocm-system` | `APP_PUBLIC_URL`, `KEYCLOAK_PUBLIC_URL`, `INGRESS_*`, `IMAGE_TAG` | FluxDeployer `valuesFrom` → HelmRelease |

Only the `ocm-system` copy carries the `-<ns>` suffix: all HelmReleases share that one namespace,
while each `ai-trust-env` is already isolated by its own namespace. Both are (re)created by
`k8s/scripts/bootstrap.sh` on every deploy from one `.env`: `k8s/env/<cluster>/.env` plus credentials
— GitHub Actions secrets in CI, `secrets.env` (same keys, gitignored) for a local deploy.

---

## Manual deploy commands

```bash
# Deploy main to ai-trust-main / namespace ai-trust (same as push to main)
gh workflow run build-push-deploy.yml --repo AI-Trust-Services/ai-trust-platform --ref main

# Deploy a feature branch to your own namespace on ai-trust-dev
gh workflow run build-push-deploy.yml --repo AI-Trust-Services/ai-trust-platform \
  --ref <branch> -f branch=<branch> -f gardener_cluster=ai-trust-dev -f namespace=<github-username>

# Same, letting the namespace default to the triggering user (github.actor, lowercased)
gh workflow run build-push-deploy.yml --repo AI-Trust-Services/ai-trust-platform \
  --ref <branch> -f branch=<branch> -f gardener_cluster=ai-trust-dev

# Deploy a feature branch to ai-trust-main (namespace is always ai-trust there)
gh workflow run build-push-deploy.yml --repo AI-Trust-Services/ai-trust-platform \
  --ref <branch> -f branch=<branch> -f gardener_cluster=ai-trust-main
```

---

## Manual version changes

`ComponentVersion.spec.version.semver` is set to an exact version string at apply time — the OCM
controller never auto-upgrades. Every CR is namespace-suffixed, so patch the one belonging to the
namespace you want to move:

```bash
# Pin to a different OCM component version
kubectl patch componentversion ai-trust-platform-<ns> -n ocm-system \
  --type=merge \
  -p '{"spec":{"version":{"semver":"0.0.0-<ns>-abc123def456"}}}'

# Update just the image tag (Flux picks it up within 1m)
kubectl patch secret ai-trust-flux-values-<ns> -n ocm-system \
  --type=merge \
  -p '{"stringData":{"IMAGE_TAG":"<ns>-abc123def456"}}'
```

---

## Checking deploy status

`<ns>` is `ai-trust` on `ai-trust-main`, the developer/PR-author name on `ai-trust-dev`.

```bash
# Every namespaced deployment on the cluster at a glance
kubectl get componentversion,resource,fluxdeployer -n ocm-system
kubectl get helmrelease -n ocm-system -o wide

# Which OCM component version is reconciled for one namespace
kubectl get componentversion ai-trust-platform-<ns> -n ocm-system \
  -o jsonpath='{.spec.version.semver}{"  reconciled="}{.status.reconciledVersion}{"\n"}'

# HelmRelease status
kubectl get helmrelease ai-trust-<ns> -n ocm-system -o wide

# Pod image tags
kubectl get pods -n <ns> \
  -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.containers[0].image}{"\n"}{end}'

# OCM controller events
kubectl describe componentversion ai-trust-platform-<ns> -n ocm-system | tail -20
```

> **Note:** the `Applied version:` column in `kubectl get componentversion` is blank due to a known display bug in ocm-controller v0.33. The correct value is in `.status.reconciledVersion`.
