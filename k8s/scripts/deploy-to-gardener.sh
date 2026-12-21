#!/usr/bin/env bash
# Deploy an existing OCM version to a Gardener shoot namespace from a local
# workstation, bypassing the GitHub OIDC flow used by CI.
#
# Mirrors .github/actions/apply-to-cluster/action.yml exactly:
#   1. Source k8s/env/<cluster>/.env (with ${NAMESPACE} substituted)
#   2. Inject secrets from secrets.env at the repo root (same keys as GitHub secrets)
#   3. Write the merged result to .env for bootstrap.sh
#   4. Run bootstrap.sh
#   5. Create ghcr-credentials in ocm-system
#   6. Apply OCM component CRs
#   7. Wait for HelmRelease
#
# DOES NOT BUILD IMAGES. The OCM component version must already be published to
# GHCR — either from a prior CI run or via local `docker buildx bake` +
# `.github/actions/publish-ocm`.
#
# Usage:
#   # 1. Fill in secrets.env at the repo root (copy from secrets.env.example).
#   #    It holds only credentials — all other config comes from k8s/env/<cluster>/.env.
#   #
#   # 2. Obtain the shoot admin kubeconfig:
#   #      gardenctl target --garden <landscape> --project dev --shoot <cluster-name>
#   #      eval $(gardenctl kubectl-env bash)
#   #    or: export KUBECONFIG=/path/to/shoot-kubeconfig.yaml
#   #
#   # 3. Run:
#   bash k8s/scripts/deploy-to-gardener.sh \
#     --cluster=ai-trust-dev \
#     --namespace=<github-username> \
#     --ocm-version=<namespace>-<12-char-sha>
#
# --cluster:        matches a directory under k8s/env/ (required)
# --namespace:      Kubernetes namespace (required)
# --ocm-version:    bare version suffix without the "0.0.0-" prefix, e.g.
#                   "sebastianr-abc123def456" (required)
# --secrets-file:   path to credentials file (default: secrets.env at the repo root)
# --cognee-graph-image: digest-pinned cognee-graph ref (optional)
#
# Finding the OCM version of a prior CI run:
#   gh run list --workflow=pr-deployment-test.yml \
#     --repo AI-Trust-Services/ai-trust-platform --limit=5
#   gh run view <run-id> --repo AI-Trust-Services/ai-trust-platform --log \
#     | grep "component version\|0\.0\.0-"
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

CLUSTER=""
NAMESPACE=""
OCM_VERSION=""
SECRETS_FILE=""
COGNEE_GRAPH_IMAGE=""

for arg in "$@"; do
  case "$arg" in
    --cluster=*)             CLUSTER="${arg#--cluster=}" ;;
    --namespace=*)           NAMESPACE="${arg#--namespace=}" ;;
    --ocm-version=*)         OCM_VERSION="${arg#--ocm-version=}" ;;
    --secrets-file=*)        SECRETS_FILE="${arg#--secrets-file=}" ;;
    --cognee-graph-image=*)  COGNEE_GRAPH_IMAGE="${arg#--cognee-graph-image=}" ;;
    --help|-h)
      sed -n '/^# Usage/,/^[^#]/p' "$0" | grep '^#' | sed 's/^# \?//'; exit 0 ;;
    *) echo "error: unknown argument: $arg" >&2; exit 1 ;;
  esac
done

if [[ -z "$CLUSTER" || -z "$NAMESPACE" || -z "$OCM_VERSION" ]]; then
  echo "error: --cluster, --namespace, and --ocm-version are required" >&2
  echo "       Run with --help for usage." >&2
  exit 1
fi

SECRETS_FILE="${SECRETS_FILE:-$REPO_ROOT/secrets.env}"
SECRETS_FILE="${SECRETS_FILE/#\~/$HOME}"

if [[ ! -f "$SECRETS_FILE" ]]; then
  echo "error: secrets file not found: $SECRETS_FILE" >&2
  echo "       Copy secrets.env.example to secrets.env at the repo root and fill in credentials." >&2
  exit 1
fi

ENV_FILE="$REPO_ROOT/k8s/env/${CLUSTER}/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: $ENV_FILE not found" >&2
  exit 1
fi

# --- Step 1: build .env — mirrors "Load cluster env" + "Write .env" in action.yml ---
echo "==> [1/6] Building .env from cluster env + secrets (cluster=${CLUSTER} namespace=${NAMESPACE})"

# Substitute ${NAMESPACE} in URL vars (same as action.yml)
_env_tmp=$(mktemp)
NAMESPACE="$NAMESPACE" envsubst '${NAMESPACE}' < "$ENV_FILE" > "$_env_tmp"

# Load secrets file into shell variables
set -a
set +u
# shellcheck source=/dev/null
source "$SECRETS_FILE"
set -u
set +a

# Inject each secret key individually — mirrors the inject() calls in action.yml
inject() {
  local key="$1" val="$2"
  if grep -q "^${key}=" "$_env_tmp"; then
    sed -i.bak "s|^${key}=.*|${key}=${val}|" "$_env_tmp" && rm -f "${_env_tmp}.bak"
  else
    echo "${key}=${val}" >> "$_env_tmp"
  fi
}

inject APP_ADMIN_PASSWORD          "${APP_ADMIN_PASSWORD:-}"
inject CLICKHOUSE_PASSWORD         "${CLICKHOUSE_PASSWORD:-}"
inject KEYCLOAK_ADMIN_PASSWORD     "${KEYCLOAK_ADMIN_PASSWORD:-}"
inject KEYCLOAK_CLIENT_SECRET      "${KEYCLOAK_CLIENT_SECRET:-}"
inject OBJECT_STORE_ROOT_PASSWORD  "${OBJECT_STORE_ROOT_PASSWORD:-}"
inject OAUTH2_PROXY_COOKIE_SECRET  "${OAUTH2_PROXY_COOKIE_SECRET:-}"
inject POSTGRES_PASSWORD           "${POSTGRES_PASSWORD:-}"
inject RABBITMQ_PASSWORD           "${RABBITMQ_PASSWORD:-}"
inject SMTP_PASSWORD               "${SMTP_PASSWORD:-}"
inject USERS_BACKEND_CLIENT_SECRET "${USERS_BACKEND_CLIENT_SECRET:-}"
inject DEV_USER_PASSWORD           "${DEV_USER_PASSWORD:-}"
inject THALAMUS_BEARER_TOKEN       "${THALAMUS_BEARER_TOKEN:-}"
inject LANGFUSE_PUBLIC_KEY         "${LANGFUSE_PUBLIC_KEY:-}"
inject LANGFUSE_SECRET_KEY         "${LANGFUSE_SECRET_KEY:-}"
inject GHCR_PULL_TOKEN             "${GHCR_PULL_TOKEN:-}"

cp "$_env_tmp" "$REPO_ROOT/.env"
chmod 600 "$REPO_ROOT/.env"
rm -f "$_env_tmp"
echo "    .env written (cluster urls from k8s/env/${CLUSTER}/.env, credentials from ${SECRETS_FILE})"

GHCR_PULL_TOKEN=$(grep -E '^GHCR_PULL_TOKEN=' "$REPO_ROOT/.env" | cut -d= -f2- || true)

# --- Step 2: verify cluster connectivity ---
echo ""
echo "==> [2/6] Verifying cluster connectivity"
kubectl get namespace default > /dev/null
echo "    Connected: $(kubectl config current-context 2>/dev/null || echo '<context unknown>')"

# --- Step 3: bootstrap namespace/secrets/configmaps ---
echo ""
echo "==> [3/6] Bootstrapping namespace/secrets/configmaps"
export NAMESPACE
export IMAGE_TAG="$OCM_VERSION"
export COGNEE_GRAPH_IMAGE
[[ -n "$GHCR_PULL_TOKEN" ]] && export GHCR_PULL_TOKEN
bash "$REPO_ROOT/k8s/scripts/bootstrap.sh"

# --- Step 4: create ghcr-credentials in ocm-system ---
echo ""
echo "==> [4/6] Creating ghcr-credentials in ocm-system"
kubectl create namespace ocm-system --dry-run=client -o yaml | kubectl apply -f -
if [[ -n "$GHCR_PULL_TOKEN" ]]; then
  GHCR_OWNER="${GITHUB_REPOSITORY_OWNER:-ai-trust-services}"
  GHCR_OWNER="$(echo "$GHCR_OWNER" | tr '[:upper:]' '[:lower:]')"
  kubectl create secret docker-registry ghcr-credentials \
    --docker-server=ghcr.io \
    --docker-username="$GHCR_OWNER" \
    --docker-password="$GHCR_PULL_TOKEN" \
    -n ocm-system --dry-run=client -o yaml | kubectl apply -f -
  echo "    ghcr-credentials created in ocm-system"
else
  echo "    GHCR_PULL_TOKEN not set — skipping (packages must be public)"
fi

# --- Step 5: apply OCM component CRs ---
echo ""
echo "==> [5/6] Applying OCM component CRs (ComponentVersion, Resource, FluxDeployer)"
FULL_OCM_VERSION="0.0.0-${OCM_VERSION}"
OCM_VERSION="$FULL_OCM_VERSION" \
  envsubst '${OCM_VERSION} ${NAMESPACE}' < "$REPO_ROOT/k8s/ocm/manifests.yaml" | kubectl apply -f -
echo "    Pinned ComponentVersion to ${FULL_OCM_VERSION} in namespace ${NAMESPACE}"

# Remediate a stalled HelmRelease
HR=$(kubectl get helmrelease "ai-trust-${NAMESPACE}" -n ocm-system -o json 2>/dev/null || echo "")
if [[ -n "$HR" ]]; then
  STALLED=$(echo "$HR" | jq -r '.status.conditions[]? | select(.type=="Stalled") | .status' 2>/dev/null || echo "")
  if [[ "$STALLED" == "True" ]]; then
    kubectl annotate helmrelease "ai-trust-${NAMESPACE}" -n ocm-system \
      reconcile.fluxcd.io/requestedAt="$(date -u +%Y-%m-%dT%H:%M:%SZ)" --overwrite
    echo "    Annotated stalled HelmRelease to force reconcile"
  fi
fi

# --- Step 6: wait for HelmRelease ---
echo ""
echo "==> [6/6] Waiting for HelmRelease ai-trust-${NAMESPACE} to reach ${FULL_OCM_VERSION}"
RELEASE_NAME="ai-trust-${NAMESPACE}"
TIMEOUT=900
INTERVAL=60
ELAPSED=0

while true; do
  HR=$(kubectl get helmrelease "${RELEASE_NAME}" -n ocm-system -o json 2>/dev/null || echo "")
  if [[ -z "$HR" ]]; then
    echo "    [${ELAPSED}s] HelmRelease not yet created — waiting..."
  else
    READY=$(echo "$HR" | jq -r '.status.conditions[]? | select(.type=="Ready") | .status' 2>/dev/null || echo "")
    REASON=$(echo "$HR" | jq -r '.status.conditions[]? | select(.type=="Ready") | .reason' 2>/dev/null || echo "")
    MSG=$(echo "$HR" | jq -r '.status.conditions[]? | select(.type=="Ready") | .message' 2>/dev/null || echo "")
    LAST=$(echo "$HR" | jq -r '.status.lastAttemptedRevision // ""' 2>/dev/null || echo "")
    echo "    [${ELAPSED}s] Ready=${READY} reason=${REASON} lastAttempted=${LAST}"
    [[ -n "$MSG" ]] && echo "              message: ${MSG}"

    case "$REASON" in
      InstallFailed|UpgradeFailed|RollbackFailed|UninstallFailed|TestFailed)
        # Only fail if this error is for the revision we just deployed — a stale
        # failure from a previous deploy must not abort before Flux reconciles.
        if echo "$LAST" | grep -qF "${FULL_OCM_VERSION}"; then
          echo "error: HelmRelease failed with reason=${REASON}" >&2
          kubectl get helmrelease "${RELEASE_NAME}" -n ocm-system -o yaml >&2 || true
          exit 1
        fi ;;
    esac

    if [[ "$READY" == "True" ]] && echo "$LAST" | grep -qF "${FULL_OCM_VERSION}"; then
      echo ""
      echo "==> Deploy succeeded: ${RELEASE_NAME} is at ${LAST}"
      echo "    kubectl get pods -n ${NAMESPACE}"
      exit 0
    fi
  fi

  if (( ELAPSED >= TIMEOUT )); then
    echo "error: timed out after ${TIMEOUT}s waiting for HelmRelease to reach ${FULL_OCM_VERSION}" >&2
    kubectl get helmrelease "${RELEASE_NAME}" -n ocm-system -o yaml >&2 || true
    exit 1
  fi

  sleep "$INTERVAL"
  ELAPSED=$(( ELAPSED + INTERVAL ))
done
