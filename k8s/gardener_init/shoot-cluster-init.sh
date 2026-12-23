#!/usr/bin/env bash
# One-time (idempotent) setup on the SHOOT cluster for a namespace.
#
# Usage:
#   # Authenticate to the shoot first (gardenctl recommended):
#   gardenctl target --garden <landscape> --project <project> --shoot <cluster-name>
#   eval $(gardenctl kubectl-env bash)
#   bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name> [--namespace=<namespace>]
#
#   # Or with an explicit kubeconfig:
#   export KUBECONFIG=/path/to/shoot-kubeconfig.yaml
#   bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name> [--namespace=<namespace>]
#
# --namespace (default: ai-trust-platform):
#   "ai-trust-platform" is the platform's existing, long-running namespace (currently
#   deployed on ai-trust-prod) — the default when no --namespace flag is given.
#   All 6 steps run identically for every namespace, ai-trust-platform included — nothing
#   is special-cased. Pass --namespace=<name> to additionally provision a
#   developer/PR namespace on a shared cluster (e.g. ai-trust-dev), derived
#   from the PR author, so it can coexist with others:
#     bash k8s/gardener_init/shoot-cluster-init.sh ai-trust-dev --namespace=alice
#   Steps are idempotent — safe to re-run for a namespace that's already set up.
#
# Hostnames are read from k8s/gardener_init/env/<cluster-name>/.env. For any
# namespace other than ai-trust-platform, the app/keycloak/seaweedfs hostnames are instead
# derived as subdomains of the shoot domain: <namespace>.<shoot-domain>,
# keycloak.<namespace>.<shoot-domain>, seaweedfs.<namespace>.<shoot-domain>.
# Copy k8s/gardener_init/env/example/.env to env/<cluster-name>/.env and fill in before running.
#
# What it does (all runs, same for every namespace):
#   1. Installs Traefik ingress controller via Helm (skipped if already present).
#   2. Requests a per-namespace TLS certificate via Gardener cert-service (DNS-01).
#      Also creates the per-namespace Traefik ServersTransport for LLM timeout.
#   3. Annotates the Traefik LB Service for Gardener-managed DNS, merging this
#      namespace's hostnames into any already registered by other namespaces.
#   4. Installs OCM controller + Flux (skipped if already at pinned versions).
#   5. Installs the cluster-wide SeaweedFS operator (CRDs + controller, skipped if already
#      at the pinned chart version). Each namespace's Helm release then only creates its
#      own namespaced `Seaweed` CR - full per-namespace object-store isolation.
#   6. Applies rbac.yaml — grants the GitHub Actions OIDC identity the permissions
#      needed by bootstrap-gardener.yml (target namespace + ocm-system namespace).
#
# Prerequisite: StructuredAuthentication must already be applied to the garden cluster
# by the Gardener project admin (one-time, ConfigMap lives on the garden cluster).
# See k8s/README.md "Cluster authentication" for details.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CLUSTER_NAME="${1:-}"
NAMESPACE="ai-trust-platform"

# Parse optional --namespace=<value> argument
for arg in "${@:2}"; do
  case "$arg" in
    --namespace=*) NAMESPACE="${arg#--namespace=}" ;;
    *) echo "warning: unknown argument: $arg" >&2 ;;
  esac
done

if [[ -z "$CLUSTER_NAME" ]]; then
  echo "usage: export KUBECONFIG=/path/to/shoot-kubeconfig.yaml && bash k8s/gardener_init/shoot-cluster-init.sh <cluster-name> [--namespace=<namespace>]" >&2
  exit 1
fi

ENV_FILE="$SCRIPT_DIR/env/${CLUSTER_NAME}/.env"
if [[ ! -f "$ENV_FILE" ]]; then
  echo "error: env file not found: $ENV_FILE" >&2
  echo "       Copy k8s/gardener_init/env/example/.env to env/${CLUSTER_NAME}/.env and fill in the hostnames." >&2
  exit 1
fi

# shellcheck source=/dev/null
source "$ENV_FILE"

APP_HOST="${APP_HOST:-}"
KEYCLOAK_HOST="${KEYCLOAK_HOST:-}"
SEAWEEDFS_HOST="${SEAWEEDFS_HOST:-}"

if [[ -z "$APP_HOST" || -z "$KEYCLOAK_HOST" ]]; then
  echo "error: APP_HOST and KEYCLOAK_HOST must be set in $ENV_FILE" >&2
  exit 1
fi

# Derive the shoot base domain from the app host (everything after the first label)
SHOOT_DOMAIN="${APP_HOST#*.}"

# ai-trust-platform's hostnames come straight from the cluster's .env file (the platform's
# canonical, already-registered domain). Any other namespace gets its own
# subdomain derived from the shoot domain so it doesn't collide with ai-trust-platform or
# with other namespaces on the same cluster.
if [[ "$NAMESPACE" != "ai-trust-platform" ]]; then
  BASE_HOST="$APP_HOST"
  APP_HOST="${NAMESPACE}.${BASE_HOST}"
  KEYCLOAK_HOST="keycloak.${NAMESPACE}.${BASE_HOST}"
  SEAWEEDFS_HOST="seaweedfs.${NAMESPACE}.${BASE_HOST}"
fi

echo "KUBECONFIG: ${KUBECONFIG:-<not set>}"
echo "Cluster:    $CLUSTER_NAME"
echo "Namespace:  $NAMESPACE"
echo "Domain:     $SHOOT_DOMAIN"
echo ""

echo "==> [1/6] Installing Traefik ingress controller (default namespace)"
if kubectl get deployment traefik -n default &>/dev/null; then
  echo "    Traefik deployment already exists — skipping install."
else
  helm repo add traefik https://traefik.github.io/charts --force-update
  helm upgrade --install traefik traefik/traefik \
    --namespace default \
    --set ingressClass.enabled=true \
    --set ingressClass.isDefaultClass=true \
    --set "ports.web.port=8000" \
    --set "ports.web.exposedPort=80" \
    --set "ports.websecure.port=8443" \
    --set "ports.websecure.exposedPort=443"
  echo "    Traefik installed (LB IP will be pending until OpenStack provisions it)"
fi
echo ""

echo "==> [2/6] Requesting TLS certificate via Gardener cert-service (DNS-01, no port 80 needed)"
# Ensure the target namespace exists.
kubectl create namespace "${NAMESPACE}" --dry-run=client -o yaml | kubectl apply -f -
# cert.gardener.cloud Certificate CRD — Gardener cert-service issues a Let's Encrypt cert
# via DNS-01 and writes it into the ai-trust-tls Secret (the same name the Helm Ingress uses).
# NOTE: no spec.commonName — the X.509 CN is capped at 64 bytes and the Gardener domain is
# longer. List all SANs in dnsNames only (Let's Encrypt ignores CN; uses SAN-only certs).
kubectl apply -f - <<EOF
apiVersion: cert.gardener.cloud/v1alpha1
kind: Certificate
metadata:
  name: ai-trust-tls
  namespace: ${NAMESPACE}
spec:
  dnsNames:
    - "${APP_HOST}"
    - "${KEYCLOAK_HOST}"
$([ -n "${SEAWEEDFS_HOST}" ] && echo "    - \"${SEAWEEDFS_HOST}\"")
  secretRef:
    name: ai-trust-tls
    namespace: ${NAMESPACE}
EOF
echo "    Certificate requested — Gardener cert-service will issue via DNS-01 (takes ~1-2 min)"
echo "    Monitor: kubectl get certificate.cert.gardener.cloud ai-trust-tls -n ${NAMESPACE} -w"

# Traefik ServersTransport that raises the forwarding timeout for LLM-backed routes.
# Must live in the app namespace and be named <namespace>-llm-timeout because the
# oauth2-proxy Service annotation references it as:
#   traefik.ingress.kubernetes.io/service.serverstransport: <Release.Namespace>-llm-timeout@kubernetescrd
# Created here (not in the Helm chart) so the object always predates any Helm deploy —
# if the chart applied the annotation and the object in the same pass, Traefik could
# reconcile the Service first, fail to resolve the reference, and return 404s site-wide.
kubectl apply -f - <<EOF
apiVersion: traefik.io/v1alpha1
kind: ServersTransport
metadata:
  name: llm-timeout
  namespace: ${NAMESPACE}
spec:
  forwardingTimeouts:
    responseHeaderTimeout: 300s
    readIdleTimeout: 300s
EOF
echo "    Created ServersTransport/${NAMESPACE}-llm-timeout (300s forwarding timeout for LLM routes)"
echo ""

echo "==> [3/6] Annotating Traefik LB Service for Gardener-managed DNS"
echo "    Waiting for Traefik deployment to be available..."
kubectl wait --for=condition=available deployment/traefik -n default --timeout=120s || true

NEW_DNSNAMES="${APP_HOST},${KEYCLOAK_HOST}"
if [[ -n "$SEAWEEDFS_HOST" ]]; then
  NEW_DNSNAMES="${NEW_DNSNAMES},${SEAWEEDFS_HOST}"
fi

# Merge this namespace's hostnames into whatever is already annotated instead of
# overwriting, so multiple namespaces sharing this Traefik LB Service (e.g. the
# ai-trust namespace plus several developer namespaces on ai-trust-dev) keep
# resolving after shoot-cluster-init.sh is (re-)run for any one of them.
EXISTING_DNSNAMES=$(kubectl get svc traefik -n default \
  -o jsonpath='{.metadata.annotations.dns\.gardener\.cloud/dnsnames}' 2>/dev/null || true)
ALL_DNSNAMES=$(printf '%s\n%s' "$EXISTING_DNSNAMES" "$NEW_DNSNAMES" \
  | tr ',' '\n' | sed '/^$/d' | awk '!seen[$0]++' | paste -sd, -)

kubectl annotate svc traefik -n default --overwrite \
  dns.gardener.cloud/class=garden \
  "dns.gardener.cloud/dnsnames=${ALL_DNSNAMES}" \
  dns.gardener.cloud/ttl="120"
echo "    Annotated Traefik LB Service: ${ALL_DNSNAMES}"

echo ""
echo "==> [4/6] Installing OCM controller and Flux"
# Pinned versions — update together after testing on a non-prod cluster.
# OCM controller (github.com/open-component-model/ocm-controller) and
# OCM CLI (github.com/open-component-model/ocm) are versioned independently.
OCM_CONTROLLER_VERSION="v0.33.0"
# OCM CLI version — keep in sync with publish-ocm/action.yml and build-push-deploy.yml
OCM_CLI_VERSION="v0.50.0"
FLUX_VERSION="v2.9.5"

_install_ocm_cli() {
  echo "    Installing OCM CLI ${OCM_CLI_VERSION}..."
  curl -sSfL \
    "https://github.com/open-component-model/ocm/releases/download/${OCM_CLI_VERSION}/ocm-${OCM_CLI_VERSION#v}-linux-amd64.tar.gz" \
    | sudo tar -xz -C /usr/local/bin ocm
}

if kubectl get deployment ocm-controller -n ocm-system &>/dev/null; then
  RUNNING=$(kubectl get deployment ocm-controller -n ocm-system \
    -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null \
    | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+' || true)
  if [[ "$RUNNING" == "$OCM_CONTROLLER_VERSION" ]]; then
    echo "    OCM controller ${OCM_CONTROLLER_VERSION} already installed — skipping."
  else
    echo "    OCM controller running ${RUNNING:-unknown}, want ${OCM_CONTROLLER_VERSION} — reinstalling."
    command -v ocm &>/dev/null || _install_ocm_cli
    ocm controller install --version "${OCM_CONTROLLER_VERSION}"
    echo "    OCM controller reinstalled at ${OCM_CONTROLLER_VERSION}."
  fi
else
  command -v ocm &>/dev/null || _install_ocm_cli
  ocm controller install --version "${OCM_CONTROLLER_VERSION}"
  echo "    OCM controller ${OCM_CONTROLLER_VERSION} installed."
fi

if kubectl get deployment source-controller -n flux-system &>/dev/null; then
  RUNNING=$(kubectl get deployment source-controller -n flux-system \
    -o jsonpath='{.spec.template.spec.containers[0].image}' 2>/dev/null \
    | grep -oE 'v[0-9]+\.[0-9]+\.[0-9]+' || true)
  if [[ "$RUNNING" == "${FLUX_VERSION#v}"* ]] || kubectl get ns flux-system -o jsonpath='{.metadata.labels.app\.kubernetes\.io/version}' 2>/dev/null | grep -q "${FLUX_VERSION#v}"; then
    echo "    Flux ${FLUX_VERSION} already installed — skipping."
  else
    echo "    Flux running ${RUNNING:-unknown}, want ${FLUX_VERSION} — reinstalling."
    if ! command -v flux &>/dev/null; then
      echo "    Installing Flux CLI ${FLUX_VERSION}..."
      curl -s https://fluxcd.io/install.sh | sudo FLUX_VERSION="${FLUX_VERSION}" bash
    fi
    flux install --version="${FLUX_VERSION}"
    echo "    Flux reinstalled at ${FLUX_VERSION}."
  fi
else
  if ! command -v flux &>/dev/null; then
    echo "    Installing Flux CLI ${FLUX_VERSION}..."
    curl -s https://fluxcd.io/install.sh | sudo FLUX_VERSION="${FLUX_VERSION}" bash
  fi
  flux install --version="${FLUX_VERSION}"
  echo "    Flux ${FLUX_VERSION} installed."
fi

echo ""
echo "==> [5/6] Installing SeaweedFS operator (cluster-wide, once per cluster)"
# Pinned chart version - bump after testing on a non-prod cluster. rbac.clusterWide=true
# because ai-trust-dev hosts dynamically-created per-PR namespaces, each with its own
# Seaweed CR (a static watchNamespaces list isn't workable).
SEAWEEDFS_OPERATOR_VERSION="0.2.4"
SEAWEEDFS_OPERATOR_NAMESPACE="seaweedfs-system"
if ! command -v helm &>/dev/null; then
  echo "error: helm is required to install the SeaweedFS operator" >&2
  exit 1
fi
INSTALLED_CHART=$(helm status seaweedfs-operator -n "${SEAWEEDFS_OPERATOR_NAMESPACE}" -o json 2>/dev/null \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["chart"]["metadata"]["version"])' 2>/dev/null || true)
if [[ "$INSTALLED_CHART" == "$SEAWEEDFS_OPERATOR_VERSION" ]]; then
  echo "    SeaweedFS operator ${SEAWEEDFS_OPERATOR_VERSION} already installed - skipping."
else
  echo "    SeaweedFS operator ${INSTALLED_CHART:-not installed}, want ${SEAWEEDFS_OPERATOR_VERSION} - installing/upgrading."
  helm upgrade --install seaweedfs-operator oci://ghcr.io/seaweedfs/charts/seaweedfs-operator \
    --version "${SEAWEEDFS_OPERATOR_VERSION}" \
    --namespace "${SEAWEEDFS_OPERATOR_NAMESPACE}" --create-namespace \
    --set rbac.clusterWide=true \
    --wait
  echo "    SeaweedFS operator ${SEAWEEDFS_OPERATOR_VERSION} installed."
fi

echo ""
echo "==> [6/6] Applying RBAC (creates ${NAMESPACE} and ocm-system roles for CI)"
sed "s/\${NAMESPACE}/${NAMESPACE}/g" "$SCRIPT_DIR/rbac.yaml" | kubectl apply -f -

# The `garden-reinstall` PR label force-deletes StatefulSets/ReplicaSets/Pods in the PR author's
# namespace. Those extra rights are only granted on the ai-trust-dev cluster - never ai-trust-prod.
if [[ "$CLUSTER_NAME" == "ai-trust-dev" ]]; then
  echo "    Applying reinstall RBAC (garden-reinstall label) for namespace ${NAMESPACE}"
  sed "s/\${NAMESPACE}/${NAMESPACE}/g" "$SCRIPT_DIR/rbac-reinstall.yaml" | kubectl apply -f -
else
  echo "    Skipping reinstall RBAC (only applied on ai-trust-dev, this is '${CLUSTER_NAME}')"
fi

echo ""
echo "==> shoot-cluster-init complete for '$CLUSTER_NAME' (namespace: $NAMESPACE)."
echo ""
echo "    NOTE: all kubectl commands below require the shoot KUBECONFIG to be active."
echo "    If you used gardenctl to authenticate, run: eval \$(gardenctl kubectl-env bash)"
echo ""
echo "    Check certificate status:"
echo "      kubectl get certificate.cert.gardener.cloud ai-trust-tls -n ${NAMESPACE}"
echo "      kubectl describe certificate.cert.gardener.cloud ai-trust-tls -n ${NAMESPACE}"
echo ""
echo "    Bootstrap and deploy the platform:"
echo "      ai-trust namespace: gh workflow run bootstrap-gardener.yml --field cluster=${CLUSTER_NAME}"
echo "      other namespaces:   push to your branch and use the 'garden-deploy' PR label (namespace ${NAMESPACE} is now ready)"
