# cognee-eval — read-only graph Q&A

Graph ingestion **always happens in ai-test-lab** (separate repo, Docker Compose).
ai-trust-platform always runs with a digest-pinned `cogneeEval.graphImage`, pulling a frozen snapshot from GHCR.

- **ai-test-lab** (separate repo): full ingest + feedback loop, owns the live graph, publishes promoted snapshots to `ghcr.io/ai-trust-services/ai-test-lab/cognee-graph`.
- **ai-trust-platform** (this repo): always read-only. Only `POST /v1/evaluate` exists — no ingest, no feedback routes.

---

## Gardener deploys (`ai-trust-main` / `ai-trust-test`)

1. An operator sets `COGNEE_GRAPH_TAG=<tag>` in `k8s/env/<cluster>/.env` to whatever tag ai-test-lab just published (e.g. `eu-ai-act-20261104`).
2. On the next run of `build-push-deploy.yml`, the `mirror-cognee-graph` composite action checks whether that tag already exists in `ghcr.io/<owner>/ai-trust-platform/cognee-graph`. If not, it pulls from ai-test-lab's package and re-pushes it, then emits the resulting `@sha256`-pinned digest either way.
3. That digest is injected into the Flux `valuesFrom` Secret as `COGNEE_GRAPH_IMAGE` → mapped onto `cogneeEval.graphImage` — no chart commit required.
4. If `COGNEE_GRAPH_TAG` is blank/unset, the mirror step is skipped and cognee-eval is not deployed (template requires `graphImage`).

## kind (local development)

Set `COGNEE_GRAPH_TAG=<tag>` in `.env` to a tag that exists in `ghcr.io/<owner>/ai-trust-platform/cognee-graph` (mirrored by a prior CI run). `make up` / `make upgrade` resolves the digest via `docker buildx imagetools inspect` and passes it as `--set cogneeEval.graphImage=<digest>`. Leave `COGNEE_GRAPH_TAG` blank to skip cognee-eval entirely.

## Notes

- **GHCR auth**: on kind, set `GHCR_PULL_TOKEN=<PAT with read:packages>` in `.env` — `bootstrap.sh` creates the pull secret automatically.
- **Graph promotion is owned by ai-test-lab** — a human blesses the graph there before it ships here.
