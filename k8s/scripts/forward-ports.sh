#!/usr/bin/env bash
# Forward all backend service ports to localhost.
# Usage: ./forward-ports.sh [NAMESPACE]
# NAMESPACE defaults to ai-trust.
set -euo pipefail

NAMESPACE="${1:-ai-trust}"
PID_FILE="/tmp/ai-trust-port-forwards.pid"
LOG_DIR="/tmp/ai-trust-port-forward-logs"
mkdir -p "${LOG_DIR}"
# Truncate before recording this run's PIDs — stale entries from a previous
# run could kill unrelated processes if the OS reused those PIDs.
> "${PID_FILE}"

echo "==> Forwarding ports for namespace: ${NAMESPACE}"

# Verify the namespace exists before attempting forwards.
if ! kubectl get namespace "${NAMESPACE}" > /dev/null 2>&1; then
    echo "ERROR: namespace '${NAMESPACE}' not found in cluster" >&2
    kubectl get namespaces >&2
    exit 1
fi

_forward() {
    local svc="$1" port="$2"
    kubectl port-forward "svc/${svc}" "${port}:${port}" -n "${NAMESPACE}" \
        > "${LOG_DIR}/${svc}.log" 2>&1 &
    echo $! >> "${PID_FILE}"
}

_forward ai-system-registry-backend 8001
# [MVP-off] monitoring + alerts are GenAI-observability services, disabled for the MVP.
# _forward monitoring-backend          8003
# _forward alerts-backend              8005
_forward compliance-backend          8007
_forward users-backend               8008
_forward audit-backend               8009
_forward admin-backend               8010

# cognee-eval-backend is conditional (deployed only when cogneeEval.graphImage is set); skip silently if not deployed.
COGNEE_ENABLED=false
if kubectl get svc cognee-eval-backend -n "${NAMESPACE}" > /dev/null 2>&1; then
    _forward cognee-eval-backend 8014
    COGNEE_ENABLED=true
else
    echo "    cognee-eval-backend not found in ${NAMESPACE} — skipping port 8014"
fi

# SeaweedFS (operator-managed, per-namespace Seaweed CR): master UI/API 9333, filer UI 8888, S3 gateway 8333.
# Browse http://localhost:9333 (cluster/volumes) and http://localhost:8888 (files under /buckets).
# Skipped silently if the Seaweed CR isn't deployed (e.g. the operator isn't installed yet).
SEAWEED_PORTS=()
SEAWEED_SVCS=()
for pair in seaweedfs-master:9333 seaweedfs-filer:8888 seaweedfs-s3:8333; do
    svc="${pair%%:*}"; port="${pair##*:}"
    if kubectl get svc "${svc}" -n "${NAMESPACE}" > /dev/null 2>&1; then
        _forward "${svc}" "${port}"
        SEAWEED_PORTS+=("${port}")
        SEAWEED_SVCS+=("${svc}")
    else
        echo "    ${svc} not found in ${NAMESPACE} — skipping port ${port}"
    fi
done

# Wait until every port is actually accepting TCP connections (up to 60s).
# [MVP-off] 8003 (monitoring) + 8005 (alerts) omitted — disabled for the MVP.
PORTS=(8001 8007 8008 8009 8010)
SVCS=(ai-system-registry-backend compliance-backend users-backend audit-backend admin-backend)
if [[ "$COGNEE_ENABLED" == "true" ]]; then
    PORTS+=(8014)
    SVCS+=(cognee-eval-backend)
fi
if [[ ${#SEAWEED_PORTS[@]} -gt 0 ]]; then
    PORTS+=("${SEAWEED_PORTS[@]}")
    SVCS+=("${SEAWEED_SVCS[@]}")
fi
DEADLINE=$((SECONDS + 60))
for i in "${!PORTS[@]}"; do
    PORT="${PORTS[$i]}"
    SVC="${SVCS[$i]}"
    while ! bash -c "echo > /dev/tcp/localhost/${PORT}" 2>/dev/null; do
        if [[ ${SECONDS} -ge ${DEADLINE} ]]; then
            echo "ERROR: port ${PORT} (${SVC}) not ready after 60s — kubectl log:" >&2
            cat "${LOG_DIR}/${SVC}.log" >&2
            exit 1
        fi
        sleep 1
    done
    echo "    port ${PORT} (${SVC}) ready"
done

echo "==> Port forwards ready (PIDs in ${PID_FILE})"
