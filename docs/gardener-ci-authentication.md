# CI → Gardener shoot authentication: Structured Authentication and secure alternatives

| | |
|---|---|
| **Issue** | [#555 — Structure Authentication Alternatives](https://github.com/AI-Trust-Services/ai-trust-platform/issues/555) |
| **Status** | Draft for review — no code or cluster changes made |
| **Date** | 2026-12-10 |
| **Scope** | GitHub Actions → Gardener shoot access for `build-push-deploy`, `pr-deployment-test`, `integration-tests` |

> AI-assisted draft. All external facts link to official sources in [References](#references); links were
> checked on 2026-12-10. Statements marked **Analysis** are our inference, not documented vendor fact.
> Validate before sharing outside the team.

---

## 1. Executive summary

- **Structured Authentication cannot be configured with shoot-admin access alone.** The configuration is
  a field on the `Shoot` object in the garden cluster, and its ConfigMap must live in the garden project
  namespace [R2]. Nothing inside the shoot can change how the shoot's kube-apiserver authenticates.
- **Recommendation: keep Structured Authentication and close the gap procedurally.** A Gardener project
  member with the `admin` role [R3] performs the garden-side step: one ConfigMap per project, plus one
  `Shoot` field per shoot. The team keeps doing everything inside the shoot, as it does today.
- **Why this is the right trade-off:** the gap only appears when a shoot is created or recreated.
  **Analysis:** creating or recreating a shoot already needs project `admin` rights [R3]. So the person
  who can close the gap is necessarily involved whenever the gap appears. The ask is "add one field to
  the Shoot you are creating", not a standing access grant.
- **No credential is stored in GitHub, and no new component or endpoint is added.** The security
  properties of today's setup are preserved, and can optionally be tightened for production
  (§5.5).
- **Secure fallbacks if the garden-side step is refused** (§6): Pinniped Concierge (impersonation proxy,
  needs a trial run on Gardener first) or self-hosted GitHub runners in the shoot (ARC). Options that
  store long-lived credentials in GitHub, or depend on alpha/archived components, are excluded (§7).

---

## 2. Current state

### 2.1 Authentication chain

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

The GitHub identity is used for **exactly one API call**: minting the `github-actions` ServiceAccount
token through `gardener/cc-utils/.github/actions/kubernetes-auth` [R10]. Every later step runs as that
ServiceAccount, whose permissions are defined shoot-side in `k8s/gardener_init/rbac.yaml`.

### 2.2 Consumers of the chain

| Call site | Used by | Target shoot |
|---|---|---|
| `.github/actions/apply-to-cluster` | `build-push-deploy.yml` (push to `main`, `workflow_dispatch`) | `ai-trust-main` (job runs in GitHub Environment `main`) or `ai-trust-test` |
| `.github/actions/apply-to-cluster` | `pr-deployment-test.yml` (`garden-deploy` label) | `ai-trust-test` |
| `.github/actions/reinstall-cleanup-start` | `pr-deployment-test.yml` (`garden-reinstall` label) | `ai-trust-test` |
| `.github/workflows/integration-tests.yml` | `workflow_run` after a deployment; `workflow_dispatch` | `ai-trust-main` or `ai-trust-test` (no GitHub Environment) |

### 2.3 Who does what today

| Step | Where | Required access | Script |
|---|---|---|---|
| Create the ConfigMap with the `AuthenticationConfiguration` | Garden cluster, namespace `garden-<project>` | Gardener project `admin` | `k8s/gardener_init/garden-cluster-init.sh` |
| Set `spec.kubernetes.kubeAPIServer.structuredAuthentication.configMapName` on the Shoot | Garden cluster | Gardener project `admin` | same |
| Install OCM/Flux/Traefik/TLS, apply RBAC for the GitHub identity and SA | Shoot | Shoot cluster-admin | `k8s/gardener_init/shoot-cluster-init.sh` |

### 2.4 The gap (issue #555)

On the IC / PlatformMesh landscape the team holds shoot-admin access for project `dev` but no project
`admin` role. The first step above fails (`configmaps is forbidden … in the namespace "garden-dev"`).
The existing `ai-trust` shoot on IC already has Structured Authentication configured. The gap
only appears when a shoot is **added or recreated**.

---

## 3. Benefits of Structured Authentication

| Property | What it gives us | Source |
|---|---|---|
| **No stored credential** | GitHub holds no kubeconfig, token or key. There is nothing to leak from repository/environment secrets, nothing to rotate, nothing to expire unnoticed. | [R1] |
| **Short-lived, per-job tokens** | The GitHub ID token is minted per job and is short-lived (the documented sample token is valid for 5 minutes). A CEL rule also rejects any token whose total lifetime exceeds 2 h. The SA token it is exchanged for expires after 1 h. | [R8], [R5] |
| **Claim-based scoping with CEL** | `claimValidationRules` pin the GitHub org and repository by **immutable numeric IDs** (`repository_owner_id`, `repository_id`), so a renamed or re-created repository cannot impersonate ours. Rules can be extended to `environment`, `ref` or `job_workflow_ref`. | [R5], [R8] |
| **Native kube-apiserver feature** | No extra component in the shoot, no extra public endpoint, no impersonation privileges. KEP-3331 is stable since Kubernetes 1.34; Gardener supports it for shoots ≥ 1.30. | [R6], [R2] |
| **Richer than legacy `--oidc-*` flags** | Multiple JWT issuers per cluster, CEL claim mappings and validation, multiple audiences. Gardener's own docs recommend it over the `shoot-oidc-service` extension when these are needed. | [R5], [R11] |
| **Attributable identity** | API server audit entries carry the mapped username `github.com:<org-id>:<repo-id>`, which identifies this repository unambiguously. | [R5] |
| **Revocation without garden access** | The trust is only useful together with shoot-side RBAC. A shoot admin can cut CI off by deleting the RoleBindings in `rbac.yaml`. Deleting and recreating the `github-actions` SA invalidates already-issued SA tokens, because bound tokens are tied to the object they were issued for. | [R7] |
| **Officially documented Gardener pattern** | It is the approach Gardener documents for application CI/CD, so it stays in line with the landscape's supported features. | [R1] |

**Trade-offs** (documented):
- Setup and changes need the Gardener project `admin` role [R3].
- Changes to the ConfigMap take effect only on the **next Shoot reconcile**, which is not triggered automatically [R2].

---

## 4. Can it be done with shoot-admin access only?

**No.** Each potential route was checked:

| Route | Outcome | Source |
|---|---|---|
| Structured Authentication | The ConfigMap must be in the **project namespace** of the garden cluster, and is referenced from the Shoot spec. Both need garden access. | [R2] |
| kube-apiserver settings from inside the shoot | No shoot-side mechanism exists. The control plane runs in the seed and is configured only through the Shoot spec. | [R2] |
| `shoot-oidc-service` extension (`OpenIDConnect` resources inside the shoot) | Once enabled, it is configured from inside the shoot. Enabling it needs a `spec.extensions` entry on the Shoot (garden access) or operator-level `autoEnable`, and *"in most of the Gardener setups … [it] is not enabled globally"*. The underlying authenticator is marked alpha / not for production. | [R11], [R13], [R12] |

The narrowest built-in Gardener role that can perform the garden-side steps is project **`admin`**
(`owner` includes it; `viewer`, `uam` and `serviceaccountmanager` cannot) [R3]. **Analysis:** a
narrower custom role via the `extension:<name>` mechanism is possible in principle [R4]. It would have
to be created by the landscape operators, and is not documented for this use case.

---

## 5. Recommended approach — the project `admin` performs the garden-side step

### 5.1 Responsibility split

| Who | What | How often |
|---|---|---|
| **Gardener project `admin`** (project `dev`) | Apply/maintain the ConfigMap in `garden-dev`; set `structuredAuthentication.configMapName` on each new or recreated Shoot; trigger a reconcile after ConfigMap changes | Once per project; once per shoot creation; rarely for ConfigMap changes |
| **Team (shoot admin)** | `shoot-cluster-init.sh` (RBAC, OCM, Flux, Traefik, TLS), `k8s/env/<cluster>/.env` connection vars, workflow inputs | Per shoot / per namespace, as today |

### 5.2 What the project `admin` does

1. **Check whether the ConfigMap already exists.** The existing IC shoot already has Structured
   Authentication, so a ConfigMap is likely already in `garden-dev`. If so, step 2 is not needed and new
   shoots only need the single field in step 3.
   ```bash
   kubectl get shoot ai-trust -n garden-dev \
     -o jsonpath='{.spec.kubernetes.kubeAPIServer.structuredAuthentication.configMapName}'
   kubectl get configmap -n garden-dev <name-from-above> -o yaml
   ```
2. **Apply the ConfigMap** (only if missing or outdated). Content as in
   `k8s/gardener_init/structured-auth-configmap.yaml`, applied to the project namespace:
   ```bash
   kubectl apply -n garden-dev -f k8s/gardener_init/structured-auth-configmap.yaml
   ```
3. **Reference it from the Shoot.** Preferably include it in the Shoot manifest when creating the shoot:
   ```yaml
   spec:
     kubernetes:
       kubeAPIServer:
         structuredAuthentication:
           configMapName: ai-trust-platform-github-actions-auth
   ```
   or patch an existing Shoot (this triggers a reconcile):
   ```bash
   kubectl patch shoot <shoot> -n garden-dev --type=merge \
     -p '{"spec":{"kubernetes":{"kubeAPIServer":{"structuredAuthentication":{"configMapName":"ai-trust-platform-github-actions-auth"}}}}}'
   ```
4. **After a ConfigMap-only change, trigger a reconcile.** Gardener does not reconcile on ConfigMap
   changes [R2]:
   ```bash
   kubectl annotate shoot <shoot> -n garden-dev gardener.cloud/operation=reconcile
   ```
5. Wait for `.status.lastOperation.state == Succeeded`.

Prerequisite: shoot Kubernetes version ≥ 1.30 [R2].

### 5.3 What the team does (unchanged)

- Run `k8s/gardener_init/shoot-cluster-init.sh <cluster> [--namespace=…]` with the shoot kubeconfig. This
  applies the RBAC for the GitHub identity and the `github-actions` SA.
- Fill `GARDENER_SHOOT_API_SERVER`, `GARDENER_CA_DISCOVERY_URL` and `GARDENER_OIDC_AUDIENCE` in
  `k8s/env/<cluster>/.env`, and add the cluster to the workflow inputs (see `k8s/README.md`, "Adding a new
  cluster").

### 5.4 Repository pre-work, so the handover runs cleanly

| # | Change | Why |
|---|---|---|
| P1 | Remove the hard-coded `metadata.namespace: garden-ai-trust` from `structured-auth-configmap.yaml`; apply with `-n "$GARDENER_NAMESPACE"` in `garden-cluster-init.sh` | The script derives the namespace from `GARDENER_PROJECT`, but the manifest hard-codes another one. On IC (project `dev`) the two disagree. |
| P2 | Make `GARDENER_PROJECT` mandatory (drop the `ai-trust` default) and fail fast if `garden-$GARDENER_PROJECT` is not reachable | Prevents patching or waiting on a Shoot in the wrong namespace |
| P3 | Add a "print only" mode to `garden-cluster-init.sh` that outputs the exact YAML and commands from §5.2 | A project `admin` from another team can review exactly what will be applied before running it |
| P4 | Fix the script comments that name non-existent `garden-garden-cluster-init.sh` / `shoot-garden-cluster-init.sh` | Avoid confusion during handover |
| P5 | Update `k8s/README.md` → "Cluster authentication" and "Adding a new cluster": state that the garden step is executed by the project `admin`, and correct the Environment name (`gardener` → `main`) | Documentation matches reality |

### 5.5 Optional hardening for production (decide during review)

Today's username mapping is **scoped to the repository, not the branch**. Any workflow run in the
repository, on any branch, can mint the SA token for any shoot whose RBAC trusts it, including
`ai-trust-main`. GitHub Environment `main` currently protects only the environment's secrets, not
this token exchange.

Since the project `admin` is being asked to touch the ConfigMap anyway, production can be tightened
without changing the username, so `rbac.yaml` stays as is:

- Use **two ConfigMaps**: the existing one for test shoots, and a production one referenced only by the
  `ai-trust-main` shoot, with one additional rule:
  ```yaml
  claimValidationRules:
    # … existing org / repo / lifetime rules …
    - expression: 'has(claims.environment) && claims.environment == "main"'
      message: "only jobs running in GitHub Environment 'main' may authenticate to production"
  ```
- The `environment` claim is present only when the job declares an `environment:` [R8]. GitHub
  Environment **deployment-branch policies** are available for private repositories on Team and
  Enterprise plans [R9], so access is then limited to the branches allowed for `main`.
- Consequence: `integration-tests.yml` must declare `environment: main` for runs against
  `ai-trust-main`. `build-push-deploy.yml` already does.

### 5.6 Operating model

| Event | Action | Owner |
|---|---|---|
| New or recreated shoot | §5.2 step 3 (one field), then §5.3 | Project `admin`, then team |
| Audience / repo / rule change | Update the ConfigMap, then reconcile (§5.2 steps 2, 4) | Project `admin` |
| Suspected compromise | Delete the CI RoleBindings in the shoot; delete and recreate the `github-actions` SA to invalidate issued tokens [R7] | Team (no garden access needed) |
| Upstream API version | The repo uses `apiserver.config.k8s.io/v1beta1`; plan the move to the stable API once all shoots run ≥ 1.34 [R6] | Team, via the project `admin` |

---

## 6. Secure fallbacks (only if the garden-side step is refused)

Both options need shoot-admin access only and store no Kubernetes credential in GitHub. Both keep the
downstream pipeline unchanged: only the "obtain a `github-actions` SA token" step changes in the three
call sites listed in §2.2.

### 6.1 Pinniped Concierge — impersonation proxy (closest like-for-like replacement)

- **How it works:**
  - The shoot admin installs Concierge and configures a `JWTAuthenticator` that trusts the GitHub issuer, with claim validation rules [R16].
  - Concierge's **impersonation proxy** authenticates requests itself, so the kube-apiserver needs no configuration. It is documented for clusters whose control plane is not visible to the cluster [R15]. The TokenCredentialRequest strategy does not apply there.
  - CI uses `pinniped get kubeconfig --static-token-env …` with the GitHub ID token [R17].
  - It then mints the `github-actions` SA token as today and talks to the real kube-apiserver with it.
- **Security properties:**
  - Same "no stored secret" property as Structured Authentication.
  - Concierge issues client certificates valid for about 5 minutes [R18].
- **New risks:**
  - An additional externally reachable endpoint: the default proxy setup uses a `LoadBalancer` Service [R15].
  - A component holding **impersonation rights** — a compromise is close to cluster-admin.
- **Before production:** no Gardener-specific documentation exists, so a time-boxed trial run on
  `ai-trust-test` is required.

### 6.2 Self-hosted runners in the shoot (ARC)

- **How it works:**
  - The deploy jobs run on ephemeral runner pods inside the shoot, using the in-cluster `github-actions` SA via `serviceAccountName`.
  - Image builds stay on GitHub-hosted runners.
  - Runners register with GitHub using a **GitHub App** (or PAT) whose credential is stored in the shoot, not in GitHub [R21].
- **Security properties:** no Kubernetes credential leaves the cluster.
- **New risks:**
  - Workflow code executes inside the target cluster. Per GitHub, *"any user capable of invoking workflows has access to this environment"* [R19].
  - Mitigations:
    - private repository only;
    - a runner group restricted to this repository and to selected workflows [R20];
    - ephemeral runners;
    - a dedicated namespace with NetworkPolicies.
- **Prerequisites:**
  - A GitHub org admin creates the GitHub App.
  - Check which GitHub plan the "selected workflows" restriction requires [R20].

---

## 7. Considered and excluded

| Option | Reason for exclusion | Source |
|---|---|---|
| ServiceAccount token stored as a GitHub (Environment) secret | Long-lived bearer credential in GitHub. Its maximum lifetime depends on landscape configuration (`maxTokenExpiration`, when set, must be 30–90 days). Legacy Secret-based tokens never expire. The rejected baseline. | [R14], [R7] |
| `shoot-oidc-service` extension | Needs garden access or operator auto-enable, so it does not solve the gap; the underlying authenticator is alpha / not for production | [R11], [R12] |
| Garden ServiceAccount + `AdminKubeconfigRequest` | Puts a garden credential that can mint **cluster-admin** kubeconfigs into GitHub; strictly worse than the stored SA token | [R25] |
| Pull-based delivery via the existing OCM controller | `ocm-controller` is being rewritten in a new repository. It also doesn't cover per-PR namespaces, `bootstrap.sh` secrets or the port-forward in `integration-tests` | [R23] |
| jetstack `kube-oidc-proxy` | Archived (May 2024) | [R22] |
| Self-built token-exchange service | Our own code in the authentication path; Pinniped (§6.1) covers the same function with a maintained project | — |
| Teleport Machine ID / Tailscale operator | Third-party control plane under commercial licensing — would require Procurement / Legal review | — |

---

## 8. Open questions for review

1. Does the existing `ai-trust` shoot on IC reference a ConfigMap in `garden-dev`? If yes, new shoots
   need only the single Shoot field from §5.2 step 3.
2. How are shoots created on IC / PlatformMesh: a direct Shoot manifest, or a self-service request? Can
   `structuredAuthentication.configMapName` be part of that request?
3. Who holds project `admin` on `dev`, and what turnaround applies to a one-time request?
4. Should the production hardening (§5.5) be part of the same request?
5. Which GitHub plan does the organisation use? This affects Environment protection features (§5.5) and
   runner-group restrictions (§6.2).

---

## References

All official vendor or upstream project sources.

**Gardener**
- [R1] Gardener — Application CI/CD with GitHub Actions: *Configure structured authentication in the garden cluster* — https://gardener.cloud/docs/guides/applications/app-ci-cd/#configure-structured-authentication-in-the-garden-cluster
- [R2] Gardener — Accessing Shoot Clusters (structured authentication: ConfigMap in project namespace, applied on next reconcile, Kubernetes ≥ 1.30) — https://gardener.cloud/docs/gardener/shoot/shoot_access/
- [R3] Gardener — Projects (member roles `owner`, `admin`, `serviceaccountmanager`, `uam`, `viewer`) — https://gardener.cloud/docs/gardener/project/projects/
- [R4] Gardener — Extending Project Roles (`extension:<name>`) — https://gardener.cloud/docs/gardener/extensions/project-roles/
- [R10] gardener/cc-utils — `kubernetes-auth` GitHub Action — https://github.com/gardener/cc-utils/tree/master/.github/actions/kubernetes-auth
- [R11] Gardener — shoot-oidc-service extension, `OpenIDConnect` resources — https://gardener.cloud/docs/extensions/others/gardener-extension-shoot-oidc-service/openidconnects/
- [R12] gardener/oidc-webhook-authenticator (maturity notice) — https://github.com/gardener/oidc-webhook-authenticator
- [R13] Gardener blog — Enhanced extension management: `autoEnable` and `clusterCompatibility` (2025-06-18) — https://gardener.cloud/blog/2025/06-18-enhanced-extension-management-introducing-autoenable-and-clustercompatibility
- [R14] gardener/gardener — Shoot API types (`serviceAccountConfig.maxTokenExpiration` must be within [30d, 90d]) — https://github.com/gardener/gardener/blob/master/pkg/apis/core/v1beta1/types_shoot.go
- [R25] Gardener — Authentication API reference (`AdminKubeconfigRequest`) — https://gardener.cloud/docs/gardener/api-reference/authentication/

**Kubernetes**
- [R5] Kubernetes — Authenticating: structured authentication configuration — https://kubernetes.io/docs/reference/access-authn-authz/authentication/
- [R6] KEP-3331 Structured Authentication Configuration (alpha 1.29, beta 1.30, stable 1.34) — https://github.com/kubernetes/enhancements/tree/master/keps/sig-auth/3331-structured-authentication-configuration
- [R7] Kubernetes — Managing Service Accounts (bound tokens, legacy token Secrets, cleanup) — https://kubernetes.io/docs/reference/access-authn-authz/service-accounts-admin/

**GitHub**
- [R8] GitHub — OpenID Connect reference (claims, `sub` format) — https://docs.github.com/en/actions/reference/security/oidc
- [R9] GitHub — Deployments and environments (environment secrets, deployment-branch policies, plan availability) — https://docs.github.com/en/actions/reference/workflows-and-actions/deployments-and-environments
- [R19] GitHub — Secure use reference (self-hosted runners) — https://docs.github.com/en/actions/reference/security/secure-use
- [R20] GitHub — Managing access to self-hosted runners using groups — https://docs.github.com/enterprise-cloud@latest/actions/hosting-your-own-runners/managing-self-hosted-runners/managing-access-to-self-hosted-runners-using-groups
- [R21] GitHub — Actions Runner Controller: authenticating to the GitHub API — https://docs.github.com/en/actions/tutorials/use-actions-runner-controller/authenticate-to-the-api

**Pinniped**
- [R15] Pinniped — Supported cluster types (impersonation proxy) — https://pinniped.dev/docs/reference/supported-clusters/
- [R16] Pinniped — Configure the Concierge to validate JWT tokens — https://pinniped.dev/docs/howto/concierge/configure-concierge-jwt/
- [R17] Pinniped — CLI reference — https://pinniped.dev/docs/reference/cli/
- [R18] Pinniped — Tokens and credentials — https://pinniped.dev/docs/reference/tokens-and-credentials/

**Other projects**
- [R22] jetstack/kube-oidc-proxy (archived) — https://github.com/jetstack/kube-oidc-proxy
- [R23] open-component-model/ocm-controller (rewrite notice in README) — https://github.com/open-component-model/ocm-controller
