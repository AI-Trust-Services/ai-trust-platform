{{/*
Standard labels for a resource named .name
*/}}
{{- define "ai-trust.labels" -}}
app: {{ .name }}
{{- end -}}

{{/*
imagePullSecrets for pods that pull locally-built images from a real registry
(e.g. ghcr.io on Gardener). Empty/omitted for kind, where images are loaded
directly via `kind load docker-image` and no registry auth is needed.
Usage: {{- include "ai-trust.imagePullSecrets" $ | nindent 6 }}
*/}}
{{- define "ai-trust.imagePullSecrets" -}}
{{- if .Values.imagePullSecrets }}
imagePullSecrets:
  {{- toYaml .Values.imagePullSecrets | nindent 2 }}
{{- end }}
{{- end -}}

{{/*
initContainer that blocks until a TCP port is accepting connections.
Mirrors docker-compose's `depends_on: condition: service_healthy` for
services whose healthcheck is a plain port check.
Usage: {{ include "ai-trust.waitForTcp" (dict "name" "postgres" "port" 5432 "image" .Values.waitImages.busybox) }}
*/}}
{{- define "ai-trust.waitForTcp" -}}
- name: wait-for-{{ .name }}
  image: {{ .image }}
  command:
    - sh
    - -c
    - until nc -z {{ .name }} {{ .port }}; do echo "waiting for {{ .name }}:{{ .port }}"; sleep 2; done
{{- end -}}

{{/*
initContainer that blocks until an HTTP endpoint returns 2xx/3xx.
Usage: {{ include "ai-trust.waitForHttp" (dict "name" "clickhouse" "port" 8123 "path" "/ping" "image" .Values.waitImages.busybox) }}
*/}}
{{- define "ai-trust.waitForHttp" -}}
- name: wait-for-{{ .name }}
  image: {{ .image }}
  command:
    - sh
    - -c
    - until wget -q -O- http://{{ .name }}:{{ .port }}{{ .path }} >/dev/null 2>&1; do echo "waiting for {{ .name }}:{{ .port }}{{ .path }}"; sleep 2; done
{{- end -}}

{{/*
Per-revision name for a one-shot Job: `<base>-r<release-revision>`.
Each helm upgrade bumps .Release.Revision, so the Job gets a NEW name every
deploy - a create, not a patch, which sidesteps Kubernetes Job immutability
(`spec.template: field is immutable`) on Flux/Gardener upgrades. Helm prunes the
prior revision's Job automatically (it's absent from the new manifest). Both the
Job's metadata.name and every waitForJob initContainer target this same helper,
so the name and the `kubectl wait job/<name>` target can never drift apart.
Usage: {{ include "ai-trust.jobName" (dict "base" "db-migrate" "rev" .Release.Revision) }}
*/}}
{{- define "ai-trust.jobName" -}}
{{- printf "%s-r%d" .base (int .rev) -}}
{{- end -}}

{{/*
Blocks the render if a switchable Service's serviceType is NodePort while
ingress.enabled is true (the Gardener/cloud signal - see values-gardener.yaml).
NodePort exposes the port on every node's IP, bypassing the Ingress entirely;
it is supported for kind (local dev) only - values-kind.yaml is the only place
that ever sets serviceType: NodePort. Call this once per switchable Service,
anywhere in its template (it renders to nothing when the check passes, so it's
safe to place right above the `apiVersion: v1 / kind: Service` block).
This is the single enforcement point for every NodePort Service in the chart -
adding a new switchable Service must call this too, or it is NOT protected.
Usage: {{ include "ai-trust.assertNoNodePortInCloud" (dict "ctx" $ "name" "keycloak.serviceType" "serviceType" .Values.keycloak.serviceType) }}
*/}}
{{- define "ai-trust.assertNoNodePortInCloud" -}}
{{- if and (eq (.serviceType | default "ClusterIP") "NodePort") .ctx.Values.ingress.enabled }}
{{- fail (printf "%s must not be NodePort when ingress.enabled is true (Gardener/cloud) - NodePort Services bypass the Ingress and expose the port on every node's IP. NodePort is for kind only (values-kind.yaml)." .name) }}
{{- end }}
{{- end -}}

{{/*
initContainer that blocks until a Job reaches condition=complete. Requires the
pod to run under the job-waiter ServiceAccount (RBAC created by bootstrap.sh).
Mirrors docker-compose's `depends_on: condition: service_completed_successfully`.
Takes the Job's BASE name + the release revision and resolves the same suffixed
name the Job template uses, so it always waits on the current revision's Job.
Usage: {{ include "ai-trust.waitForJob" (dict "job" "db-migrate" "rev" .Release.Revision "image" .Values.waitImages.kubectl) }}
*/}}
{{- define "ai-trust.waitForJob" -}}
{{- $name := include "ai-trust.jobName" (dict "base" .job "rev" .rev) -}}
- name: wait-for-{{ .job }}
  image: {{ .image }}
  env:
    - name: POD_NAMESPACE
      valueFrom:
        fieldRef:
          fieldPath: metadata.namespace
  # rancher/kubectl is a `FROM scratch` image (just the static kubectl binary at
  # /bin/kubectl, no shell) - rely on its ENTRYPOINT + Kubernetes' native $(VAR)
  # arg substitution instead of `sh -c` (there's no sh to invoke).
  args:
    - wait
    - --for=condition=complete
    - --timeout=600s
    - job/{{ $name }}
    - -n
    - $(POD_NAMESPACE)
{{- end -}}
