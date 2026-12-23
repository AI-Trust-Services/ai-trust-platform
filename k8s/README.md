# Local Kubernetes (kind) deployment

Run the whole platform locally on a single-node [kind](https://kind.sigs.k8s.io/) cluster.

> Deploying to a real **Gardener shoot** (single-tenant, public HTTPS host via the cluster
> gateway) instead of kind? See [SHOOT-INSTALL.md](SHOOT-INSTALL.md).

Both paths use the exact same host ports (see the "Service URLs" table in
`CLAUDE.md`). **Exception:** the SeaweedFS S3 gateway is
mapped to host port **19000** (kind NodePort 30900, via a separate `seaweedfs-s3-nodeport` Service
because the operator exposes no nodePort field) — port 9000 is commonly held by
corporate VPN/proxy agents (e.g. Zscaler) on managed laptops. The S3 gateway has no console;
reach it from the host at `http://localhost:19000`. On Gardener, the master (9333) and filer (8888)
expose web UIs via `kubectl port-forward` — see [infra/seaweedfs/README.md](../infra/seaweedfs/README.md).

## Prerequisites

- `kind`, `kubectl`, `docker`
- `helm` — not installed by default; e.g. `choco install kubernetes-helm` on Windows
- A `.env` at the repo root (copy `.env.example` if you don't have one). If you don't
  have one, `make up` creates it from `.env.example` for you during the `configure` step.

## Single-tenant vs multi-tenant (you choose at install time)

This platform runs in one of two tenancy modes, selected by the `TENANCY_MODE` env var
(a single codebase — no separate build):

| Mode | `TENANCY_MODE` | What it means | Use it for |
|---|---|---|---|
| **Single-tenant** (default) | `single` | One organization. One Keycloak realm, one shared Postgres schema, no per-tenant isolation. | This kind install, any standalone single-org deployment. |
| **Multi-tenant** | `jwt` | Tenant resolved from a `tenant_id` OIDC claim; data isolated per tenant (schema-per-tenant Postgres + role, per-tenant Keycloak realm, per-tenant ClickHouse DB / SeaweedFS bucket). Requires `TENANCY_JWKS_ISSUER_BASE`. | SaaS / MSP deployments. Normally installed via the MSP operator bundle, **not** this kind path. |

**`make up` PROMPTS you to pick one** (the `configure` step) and writes `TENANCY_MODE`
into `.env` before anything is deployed. To skip the prompt (CI / scripted installs),
set it explicitly: `TENANCY_MODE=single make up`. To change it later:
`make configure` then `make bootstrap upgrade`.

> The plain kind install targets **single-tenant**. Multi-tenant (`jwt`) additionally
> needs a per-tenant Keycloak realm and `TENANCY_JWKS_ISSUER_BASE` set, which the MSP
> operator provisions — selecting `jwt` here without that wiring will not give you a
> working multi-tenant cluster on its own.

## Quick start

```bash
cp .env.example .env
make up
# PROMPT tenancy mode → kind create cluster → bootstrap → build/load images → helm install
```

Then open http://localhost:8080 and log in via Keycloak.

`make up` runs these steps individually, in order:

1. `make configure` - **prompts** for the tenancy mode (single vs multi-tenant), creating
   `.env` from `.env.example` on first run and writing your choice to `TENANCY_MODE`. Skip
   with `TENANCY_MODE=<single|jwt> make up`.
2. `make cluster` - `kind create cluster --config k8s/kind-config.yaml` (single node; `extraPortMappings`
   map host ports straight onto NodePort Services — no ingress controller needed, since oauth2-proxy is already the single routing gateway internally).
3. `make bootstrap` - runs `k8s/scripts/bootstrap.sh`, which creates (idempotently) the `ai-trust`
   namespace, a `Secret` called `ai-trust-env` from `.env` (plus a couple of computed connection
   strings, e.g. `DATABASE_URL`), `ConfigMap`s from the existing `infra/postgres/init.sh` and
   `otel-pipeline/**/config` files, and the small RBAC role used by the "wait for job" pattern below.
4. `make build` - runs `k8s/scripts/build-and-load-images.sh`, which `docker build`s all ~22
   locally-built images and `kind load docker-image`s them into the cluster — no registry involved.
5. `make install` - `helm install ai-trust k8s/helm/ai-trust-platform -n ai-trust -f k8s/helm/ai-trust-platform/values-kind.yaml`.
   The `values-kind.yaml` overlay switches all infra services from `ClusterIP` (the chart default,
   safe for any real cluster) to `NodePort` so that `kind-config.yaml` `extraPortMappings` can bind
   them to localhost. **Never apply `values-kind.yaml` on a real cluster** — it exposes postgres,
   rabbitmq, clickhouse, the SeaweedFS S3 gateway, and the OTel collector on every node's IP.

Watch it come up with `make status` or `kubectl get pods -n ai-trust -w`. One-shot Jobs
(`db-migrate`, `clickhouse-migrate`, `seaweedfs-bucket-init`, `keycloak-provision`, `openfga-migrate`,
`openfga-provision`) should reach `Completed`; everything else should reach `Running`.

## Day-to-day

- Rebuilt an image after a code change? `make build && make upgrade` — rebuilds all images and redeploys via Helm in one step. No need to recreate the cluster.
- Changed only Helm chart / config (no code change)? `make upgrade` alone — skips the image build.
- Changed something a one-shot **Job** runs (e.g. added a migration)? `make build && make upgrade`. Each upgrade renders the Jobs under a new per-revision name (`<base>-r<N>`), so Helm creates fresh Jobs and prunes the previous revision's automatically — no manual cleanup, no Job immutability error (see [Per-revision Job names](#per-revision-job-names-one-shot-jobs)).
- `make down` tears down the Helm release and deletes the whole kind cluster (PVC-backed data goes with it).

## How dependency ordering works

The Kubernetes equivalent of `depends_on: condition:` is implemented with initContainers:

- Deployments that need another **service** to be reachable first get a small `busybox`
  initContainer that polls it (TCP or HTTP) until it responds.
- Deployments/Jobs that need a one-shot **Job** to have finished first get a `rancher/kubectl`
  initContainer running `kubectl wait --for=condition=complete job/<name>`, using the `job-waiter`
  ServiceAccount created by `bootstrap.sh`.

Both patterns are defined once in `k8s/helm/ai-trust-platform/templates/_helpers.tpl` and reused throughout.

## Deploying to a real cluster (Gardener) via OCM + Flux + GitHub Actions

The platform is packaged as an **OCM (Open Component Model) component** and deployed to Gardener shoot clusters via **Flux HelmRelease** — driven entirely by two GitHub Actions workflows.

### How it works end-to-end

```
build-push-deploy.yml
  ├─ prepare job: resolve namespace (ai-trust-prod → "ai-trust-platform"; else namespace input or github.actor)
  └─ main-deployment job (single check run on the commit):
       ├─ build & push ~22 Docker images  →  ghcr.io/ai-trust-services/ai-trust-platform/<name>:<prefix>-<sha>
       ├─ build & push Helm chart OCI     →  ghcr.io/ai-trust-services/charts/ai-trust-platform:0.0.0-<prefix>-<sha>
       ├─ publish OCM component           →  ghcr.io/ai-trust-services/ocm  (references images + chart by digest)
       └─ apply-to-cluster composite action:
            ├─ creates namespace/secrets/RBAC via bootstrap.sh
            └─ applies k8s/ocm/ CRs (ComponentVersion, Resource, FluxDeployer), named
               `ai-trust-platform-<namespace>` / `ai-trust-platform-chart-<namespace>` / `ai-trust-<namespace>`,
               substituting the exact built version into ComponentVersion.spec.version.semver

<prefix> = "ai-trust-prod" when cluster is ai-trust-prod, else the namespace name.

On the cluster (OCM controller + Flux), all scoped to one namespace:
  ComponentVersion  →  resolves the exact pinned OCM component version
  Resource          →  exposes the ai-trust-platform-chart resource
  FluxDeployer      →  creates/updates a HelmRelease (release name ai-trust-<namespace>) in ocm-system
  Flux helm-controller  →  helm upgrade --install ai-trust-<namespace> in <namespace>
```

Deployments are **namespace-scoped**, so a single cluster can host several concurrent
deployments side by side. Two namespace conventions are in use today:
- `ai-trust-prod` always deploys to namespace **`ai-trust-platform`** — the platform's existing,
  long-running namespace, kept as the default so this cluster is never re-provisioned
  from scratch.
- `ai-trust-dev` hosts one namespace per developer/PR, derived from the PR author or
  `github.actor` (see **PR deployment test** below) — multiple people can test
  concurrently on the same cluster without colliding.

### Workflows

- **`build-push-deploy.yml`** — runs on every push to `main` or manually via `workflow_dispatch`
  (inputs: `branch`, `gardener_cluster` [`ai-trust-prod` | `ai-trust-dev`], `namespace`). Produces a
  **single `main-deployment` check run** on the commit. Namespace is resolved in a `prepare` job:
  `ai-trust-prod` always resolves to `ai-trust-platform`; any other cluster uses the explicit `namespace` input,
  falling back to `github.actor` (lowercase). Images are tagged `<prefix>-<short-sha>` where the prefix
  is `ai-trust-prod` for the production cluster and the namespace name otherwise — isolated per
  namespace so concurrent deployments never collide. OCM component version: `0.0.0-<prefix>-<sha>`.
  The deployment step is the `.github/actions/apply-to-cluster` composite action (shared with the PR
  deploy path).

**Two secrets, two namespaces:** bootstrap.sh creates two distinct secrets per cluster+namespace:
- `ai-trust-env` in `<namespace>` — the full credential set from `.env` (plus computed connection
  strings). Used by Helm chart pods via `envFrom`.
- `ai-trust-flux-values-<namespace>` in `ocm-system` — only the 6 non-sensitive URL/hostname/tag values
  (`APP_PUBLIC_URL`, `KEYCLOAK_PUBLIC_URL`, `INGRESS_*`, `IMAGE_TAG`). Used by the FluxDeployer's
  `valuesFrom`.

  The split is necessary because Flux's `HelmRelease` object is created in `ocm-system` (same
  namespace as the FluxDeployer), and Flux resolves `valuesFrom` secrets relative to the
  HelmRelease's own namespace. Flux v2 `ValuesReference` has no `namespace` override field, so
  there is no way to reference a secret in `<namespace>` from a `valuesFrom` entry — the secret
  must live in `ocm-system`. Credentials stay only in `ai-trust-env` to avoid storing them in
  the FluxDeployer's namespace unnecessarily.

### PR deployment test

Adding the **`garden-deploy` label** to a PR (`.github/workflows/pr-deployment-test.yml`) deploys the
PR branch to a namespace derived from the PR author, on `ai-trust-dev` — so several PRs or developers
can test concurrently without colliding. The namespace must be initialized once before first use:
```bash
bash k8s/gardener_init/shoot-cluster-init.sh ai-trust-dev --namespace=<github-username>
```
The workflow runs the whole build→package→publish→deploy pipeline as steps in a **single job**
(`namespace-deployment-test`) using composite actions (`compute-vars`, `build-images`, `package-chart`,
`publish-ocm`, `apply-to-cluster`) — the same composite actions used by `build-push-deploy.yml`. Images are built in
parallel via `docker buildx bake` (`docker-bake.hcl`) — shared with `build-push-deploy.yml`,
so a new image only needs one `target` + `group "default"` entry in `docker-bake.hcl` (see [CLAUDE.md](../CLAUDE.md)
"Adding a new service"). It reports progress via PR comments; the single job's pass/fail **is** the PR check
(`namespace-deployment-test`) — there is no separate `deploy-test` commit status.

Adding **`garden-reinstall`** instead runs the same workflow but first force-wipes the author's namespace
(FluxDeployer, HelmRelease, StatefulSets/Deployments/Jobs, ReplicaSets/Pods/PVCs — `--force --grace-period=0`,
finalizers stripped as a last resort) in the background while images build; the deploy waits for it. The
namespace, TLS cert and RBAC are kept. It needs the extra RBAC from `gardener_init/rbac-reinstall.yaml`
(applied by `shoot-cluster-init.sh` for `ai-trust-dev` only) — re-run the init command above once for
namespaces created earlier. Details → [docs/ci-cd.md](../docs/ci-cd.md#garden-reinstall--deploy-from-a-clean-namespace).

### Integration tests

`tests/integration/` runs cross-service API tests against a **live cluster** via `kubectl port-forward`. The `Integration Tests` workflow (`.github/workflows/integration-tests.yml`) triggers automatically after a successful `PR Deployment Test` or `Deployment Workflow`, and on demand via **Run workflow** — it is a separate workflow and does not affect deployment status. It reports its result as an `integration-tests` commit status on the deployed commit.

**Run locally** after `make up`:

```bash
make test-int    # kind cluster, namespace ai-trust
```

The make targets here are kind-only — the namespace is fixed to `ai-trust`. Targeting a remote Gardener
namespace, the per-test configuration env vars, and the full suite breakdown are documented in
[tests/integration/README.md](../tests/integration/README.md).

### OCM component structure

The component descriptor lives at `ghcr.io/ai-trust-services/ocm` and contains **references** (not
copies) to the images and chart already pushed by the build step. Nothing is duplicated in the
registry. The component constructor is `.ocm/component-constructor.yaml`.

`k8s/ocm/manifests.yaml` pins `ComponentVersion.spec.version.semver` via a `${OCM_VERSION}`
placeholder, and names every CR (ComponentVersion, Resource, FluxDeployer, HelmRelease) via
`${NAMESPACE}` — the `apply-to-cluster` composite action substitutes both at deploy time. To apply it by hand,
supply both yourself (a bare `kubectl apply -f k8s/ocm/` would apply the literal placeholders and
fail):
```bash
OCM_VERSION=0.0.0-<namespace>-<sha> NAMESPACE=<namespace> \
  envsubst '${OCM_VERSION} ${NAMESPACE}' < k8s/ocm/manifests.yaml | kubectl apply -f -
```

To inspect published versions:
```bash
ocm get componentversions ghcr.io/ai-trust-services/ocm//github.com/ai-trust-services/ai-trust-platform
ocm get resources ghcr.io/ai-trust-services/ocm//github.com/ai-trust-services/ai-trust-platform:0.0.0-<namespace>-<sha>
```

### Checking OCM/Flux deploy status on a cluster

Substitute `<namespace>` below (`ai-trust` on `ai-trust-prod`, or the developer/PR namespace on
`ai-trust-dev`):

```bash
# Which version is reconciled
kubectl get componentversion ai-trust-platform-<namespace> -n ocm-system \
  -o jsonpath='{.status.reconciledVersion}{"\n"}'

# HelmRelease status (shows chart version + success/failure message)
kubectl get helmrelease ai-trust-<namespace> -n ocm-system -o wide

# Pod image tags (verify the correct SHA is running)
kubectl get pods -n <namespace> \
  -o jsonpath='{range .items[*]}{.metadata.name}{"\t"}{.spec.containers[0].image}{"\n"}{end}'

# Events from the OCM controller
kubectl describe componentversion ai-trust-platform-<namespace> -n ocm-system | tail -20
```

Note: the `Applied version:` column in `kubectl get componentversion` output is blank due to a
known display bug in ocm-controller v0.33. The correct value is in `.status.reconciledVersion`.

### Version isolation between namespaces and clusters

| Scenario | OCM version published | Deploys to |
|---|---|---|
| Push to `main` | `0.0.0-ai-trust-prod-<sha>` | `ai-trust-prod`, namespace `ai-trust` |
| `garden-deploy` label on a PR | `0.0.0-<pr-author>-<sha>` | `ai-trust-dev`, namespace `<pr-author>` |
| `workflow_dispatch` → `ai-trust-dev` | `0.0.0-<namespace>-<sha>` | `ai-trust-dev`, namespace input or `github.actor` |
| `workflow_dispatch` → `ai-trust-prod` | `0.0.0-ai-trust-prod-<sha>` | `ai-trust-prod`, namespace `ai-trust` |

Per-namespace SHA prefixes ensure versions never collide, even across concurrent namespaces on the
same cluster. `--overwrite` in the publish step is safe because re-running the same workflow on the
same commit is the only case that hits the same version string.

### Per-revision Job names (one-shot Jobs)

All init/migration Jobs (`db-migrate`, `clickhouse-migrate`, `seaweedfs-bucket-init`, `keycloak-ssl-patch`,
`keycloak-provision`, `openfga-migrate`, `openfga-provision`) are **plain Helm resources** whose
`metadata.name` carries a per-release-revision suffix — `<base>-r<.Release.Revision>` — via the
`ai-trust.jobName` helper in `_helpers.tpl`.

Kubernetes Jobs are immutable (`spec.template: field is immutable`): on `helm upgrade`, patching an
existing completed Job of the same name fails. Because every upgrade bumps `.Release.Revision`, each
deploy renders a **new** Job name, so the upgrade is a *create*, not a *patch* — the immutability
error can't occur. Helm prunes the previous revision's Job automatically (it's absent from the new
manifest), so there is no `ttlSecondsAfterFinished` time-race and no CI-side `kubectl delete`. Flux's
helm-controller inherits this same behaviour, so OCM/Flux version bumps upgrade cleanly regardless of
how frequently they fire.

On a **fresh install** the Jobs apply in the same pass as the infra Deployments; each Job's own
`waitForTcp`/`waitForHttp` initContainer blocks until its backing service (postgres, clickhouse,
seaweedfs-s3, keycloak…) is reachable — there are no pre-install hooks to deadlock on. Ordering between
Jobs still uses the `waitForJob` initContainer, which resolves the **same** per-revision name through
`ai-trust.jobName`, so the wait target always matches the current revision's Job
(`keycloak-ssl-patch` → `keycloak-provision`, `openfga-migrate` → `openfga` → `openfga-provision`).

> Migrating an **already-deployed** cluster from the old hook-based scheme: the old Jobs were Helm
> hook resources not tracked in the release manifest, so the first upgrade to this scheme won't prune
> them. Delete them once manually (they're completed one-shots, safe to remove):
> `kubectl delete job -n ai-trust db-migrate clickhouse-migrate keycloak-ssl-patch keycloak-provision openfga-migrate openfga-provision`.
> Fresh clusters and kind are unaffected.

### Cluster authentication — Structured Authentication + GitHub OIDC

GitHub's OIDC token is exchanged directly for cluster access via the shoot's kube-apiserver — no
kubeconfig stored as a secret, nothing long-lived to rotate.

**Prerequisite (one-time, per shoot, applied by the Gardener project admin):** a ConfigMap named
`ai-trust-platform-github-actions-auth` must exist in `garden-dev` on the garden cluster, and the
shoot must reference it via `spec.kubernetes.kubeAPIServer.structuredAuthentication.configMapName`.
This is a garden-cluster-level operation that requires project admin access — the team runs only
Step 2 (shoot init) below.

**Verify StructuredAuthentication is applied** (garden-cluster kubeconfig required):

```bash
# Check the ConfigMap exists
kubectl get configmap ai-trust-platform-github-actions-auth -n garden-dev

# Confirm the shoot references it
kubectl get shoot <cluster-name> -n garden-dev \
  -o jsonpath='{.spec.kubernetes.kubeAPIServer.structuredAuthentication.configMapName}'
# Expected output: ai-trust-platform-github-actions-auth

# Check shoot reconciliation completed successfully after the patch
kubectl get shoot <cluster-name> -n garden-dev \
  -o jsonpath='{.status.lastOperation.state}'
# Expected output: Succeeded
```

Once StructuredAuthentication is confirmed, run shoot init (shoot admin kubeconfig required):

```bash
export KUBECONFIG=/path/to/kubeconfig-<shoot>.yaml
bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name> [--namespace=<namespace>]
# Hostnames read from k8s/gardener_init/env/<cluster-name>/.env
# --namespace defaults to "ai-trust-platform"; pass it to additionally provision a
# developer/PR namespace on a shared cluster (e.g. ai-trust-dev --namespace=alice)
```

`shoot-cluster-init.sh` runs the same 6 steps for every namespace (nothing is special-cased) and
installs:
- **Traefik** ingress controller (if not present)
- A per-namespace Gardener-managed TLS certificate (DNS-01, Let's Encrypt, stored in
  `<namespace>/ai-trust-tls`) and Traefik `ServersTransport` for LLM-backed routes
- DNS: merges this namespace's hostnames into the Traefik LB Service's
  `dns.gardener.cloud/dnsnames` annotation (rather than overwriting it), so multiple namespaces
  sharing one cluster keep resolving
- **OCM controller** via `ocm controller install`
- **Flux** via `flux install` (source-controller + helm-controller)
- **SeaweedFS operator** (`seaweedfs-operator` Helm chart, pinned in the script, namespace `seaweedfs-system`,
  `rbac.clusterWide=true`) — CRDs + controller, **once per cluster**; skipped when already at the pinned
  version. Each namespace's chart release then only creates its own namespaced `Seaweed` CR. Requires `helm`
  on the machine running the script.
- RBAC for the GitHub Actions OIDC identity, scoped to this namespace + `ocm-system`

> **Do not install cert-manager manually.** Gardener provisions and manages it automatically in a
> dedicated `cert-manager` namespace. If you see cert-manager pods CrashLooping in the `default`
> namespace, those are stale orphans from a previous install — delete them with:
> `kubectl delete deployment,service,serviceaccount -n default -l app.kubernetes.io/instance=cert-manager`

Required GitHub secrets in the `gardener` environment:

| Secret | Purpose |
|---|---|
| `GHCR_PULL_TOKEN` | (optional) PAT with `read:packages` — only needed if packages are private |

All other config lives in `k8s/env/<cluster>/.env` (committed). No per-cluster GitHub secrets needed.

### Initializing a fresh namespace

A namespace (the long-running `ai-trust-platform`, or a per-developer/PR namespace on `ai-trust-dev`) is
initialized **once** before its first deploy:

```bash
export KUBECONFIG=/path/to/kubeconfig-<shoot>.yaml
bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name> [--namespace=<namespace>]
```

What that gives the namespace, and what is deliberately **not** done by the init script:

| Done by `shoot-cluster-init.sh` (once per namespace) | Done at deploy time (every run) |
|---|---|
| Namespace, TLS cert (incl. the `seaweedfs.<namespace>.<domain>` host for presigned download URLs), Traefik DNS annotation, namespace-scoped CI RBAC | `bootstrap.sh` (via `apply-to-cluster`): `ai-trust-env`, plus the SeaweedFS Secrets `seaweedfs-filer-config` (filer metadata → this namespace's Postgres, db `seaweedfs_filer`) and `seaweedfs-s3-config` (shared root identity) |
| SeaweedFS operator — **cluster-wide, installed on the first run for the cluster, a no-op afterwards** | Helm release: the namespaced `Seaweed` CR, `seaweedfs-bucket-init` Job (creates the `clickhouse` bucket) |

Per-namespace object storage is fully isolated: its own master/volume/filer/S3 pods and PVC
(`mount0-seaweedfs-volume-0`), with filer metadata in the namespace's own Postgres. Application buckets
(`evidence-files`, `branding-assets`, `registration-docs`, `indexing-docs`, `tenant-*`) are created on demand
by each backend's `ensure_bucket()`.

Prerequisites / gotchas:
- The `gardener` GitHub environment needs the secret **`OBJECT_STORE_ROOT_PASSWORD`** (renamed from
  `MINIO_ROOT_PASSWORD`).
- `SEAWEEDFS_HOST` (renamed from `MINIO_HOST`) in `k8s/gardener_init/env/<cluster>/.env` — for non-default
  namespaces it is derived as `seaweedfs.<namespace>.<base-host>`.
- Migrating a namespace that previously ran MinIO is a **fresh start**: object data is not migrated, the old
  `minio-data` PVC is orphaned (delete it), and an existing ClickHouse PVC must be wiped because table
  metadata references the renamed `seaweedfs` S3 disk.
- Verify after the first deploy: `kubectl get seaweed,pods,pvc -n <namespace>` (expect
  `seaweedfs-master-0`, `-volume-0`, `-filer-0`, `-s3-…`), the `seaweedfs-bucket-init` Job `Complete`.
- `garden-reinstall` does not delete the `Seaweed` CR directly (the Helm uninstall does); if a wipe leaves
  SeaweedFS pods respawning, delete the CR (`kubectl delete seaweed seaweedfs -n <namespace>`) with a
  kubeconfig that has that right.

### Adding a new cluster

1. Ask the Gardener project admin to apply StructuredAuthentication for the new shoot (see "Cluster authentication" above — one-time garden-cluster-level step)
2. Copy `k8s/gardener_init/env/example/.env` → `k8s/gardener_init/env/<cluster-name>/.env` and fill in hostnames
3. Run `bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name>` (installs OCM controller, Flux, the SeaweedFS operator, Traefik, DNS, TLS cert, RBAC for the default `ai-trust` namespace; pass `--namespace=<name>` for additional namespaces)
4. Create `k8s/env/<cluster-name>/.env` (copy from `k8s/env/ai-trust-dev/.env`, fill in Gardener connection vars and hostnames)
5. Add `<cluster-name>` to the `options` list in the `build-push-deploy.yml` `workflow_dispatch` input for `gardener_cluster`, and add the matching `k8s/env/<cluster-name>/.env` entry for `integration-tests.yml`
6. Trigger `build-push-deploy.yml` with `gardener_cluster=<cluster-name>`

### Deploy to Gardener from a local machine (shoot admin kubeconfig)

Use this when you need to deploy without triggering a CI workflow — for example, to bootstrap a fresh cluster before StructuredAuthentication is configured, or to redeploy a specific OCM version ad-hoc.

**What it does:** mirrors `.github/actions/apply-to-cluster/action.yml` exactly — bootstrap → OCM apply → HelmRelease wait — but authenticates using an existing shoot kubeconfig instead of the GitHub OIDC token exchange. All cluster config (URLs, hostnames, feature flags) comes from `k8s/env/<cluster>/.env`. Credentials come from `secrets.env` at the repo root (gitignored).

**Prerequisites:**
- `kubectl`, `jq`, `envsubst` on your PATH
- Shoot admin kubeconfig (via `gardenctl` or downloaded from the Gardener dashboard)
- An existing OCM version tag: find one from a prior CI run with `gh run list --workflow=pr-deployment-test.yml --limit=5`, then check the "Build and push OCM component" step for the version string (format: `<namespace>-<12-char-sha>`)
- `secrets.env` at the repo root filled in with credentials (copy from `secrets.env.example`)

**Steps:**

```bash
# 1. Fill in credentials (one-time)
cp secrets.env.example secrets.env
chmod 600 secrets.env
# Edit secrets.env — same values as the GitHub Actions secrets

# 2. Authenticate to the shoot
gardenctl target --garden <landscape> --project dev --shoot <cluster-name>
eval $(gardenctl kubectl-env bash)
# or: export KUBECONFIG=/path/to/shoot-kubeconfig.yaml

# 3. Find an already-published OCM version
gh run list --workflow=pr-deployment-test.yml \
  --repo AI-Trust-Services/ai-trust-platform --limit=5
gh run view <run-id> --repo AI-Trust-Services/ai-trust-platform --log \
  | grep "component version\|0\.0\.0-"
# Version format: <namespace>-<sha12>  (e.g. sebastianr-abc123def456)

# 4. Deploy
bash k8s/scripts/deploy-to-gardener.sh \
  --cluster=ai-trust-dev \
  --namespace=<github-username> \
  --ocm-version=<namespace>-<sha12>

# 5. Verify
kubectl get pods -n <github-username>
```

Pass `--secrets-file=<path>` to use a credentials file at a different location.

## Scaling

### Storage infrastructure

#### SeaweedFS

All four components ship with `replicas: 1` — matching the former single-PVC MinIO setup. Scale by editing `seaweedfs.*` in `values.yaml`; the operator reconciles without manual restarts.

| Component | Scale for | Notes |
|---|---|---|
| `master` | Upload availability | Use **3** (odd number, Raft quorum). With 1 replica every pod restart freezes volume growth until `volume.growth.resume` runs. With 3, leader election takes seconds and growth never freezes. |
| `volume` | Storage capacity / read throughput | Add replicas for more capacity. Enable volume-level replication (`replication` field on the CR) only if Ceph storage-class replication is insufficient — on Gardener, Ceph already replicates PVCs. |
| `filer` | Write throughput | Stateless (metadata in Postgres). Any number of replicas. |
| `s3` | S3 gateway throughput | Stateless. Any number of replicas. |

**Master HA is the highest-value change** for production: it eliminates the volume-growth-freeze on redeploy that currently requires the `seaweedfs-bucket-init` Job workaround.

#### PostgreSQL

_TBD_

#### ClickHouse

_TBD_

## Known limitations / gaps (local kind scope)

- Single-node only for kind: `postgres-data`, `clickhouse-data`, and the SeaweedFS volume server's `mount0-seaweedfs-volume-0`
  are `ReadWriteOnce` PVCs on kind's default local-path-provisioner — fine on a single schedulable
  node (kind's default), but won't work if you add worker nodes to `kind-config.yaml`.
  On Gardener (multi-node), all three are managed as **StatefulSet `volumeClaimTemplates`** so the
  CSI driver handles detach/reattach when a pod reschedules to a different node.
- No resource `requests`/`limits`.
- No HTTPS / `cookie-secure=true` — same as a local-dev oauth2-proxy config.
- ReadWriteOnce access mode can not scale the deployment that mounts such volume. Apply ReadWriteMany for scalable application.
- No horizontal pod autoscalers.
