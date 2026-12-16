# cognee-eval

Read-only graph-based grounded Q&A service for the EU AI Act.

The graph is trained and exported in **ai-test-lab**, packaged as a Docker image, and hydrated into an `emptyDir` by an init container at pod startup. The service never ingests or mutates the graph — it only reads.

**Port:** 8014 · **Helm gate:** `cogneeEval.graphImage` (template skipped when unset) · **API prefix:** `/api/cognee/`

## Routes

| Method | Path | Description |
|---|---|---|
| `POST` | `/v1/evaluate` | Grounded Q&A: recall relevant passages, generate an answer, return |
| `GET` | `/health` | Readiness — 503 until the graph snapshot passes `consistency_check()` |

Request body for `POST /v1/evaluate`:
```json
{ "question": "What are the requirements for high-risk AI systems?" }
```

Response:
```json
{
  "answer": "...",
  "source_evidence": [{"text": "...", "node_id": "...", "score": 0.92}],
  "knowledge_gap": false
}
```

## Storage

The graph snapshot is hydrated at startup from `cogneeEval.graphImage` (a digest-pinned Docker image) into an `emptyDir` at `/app/.cognee_system`. The pod is stateless — the exact pinned snapshot is reconstructed on every start.

**First-boot safety:** `consistency_check()` opens the Kuzu DB read-only and counts `Node` rows. If the snapshot is missing or empty, `/health` returns 503 and the pod never becomes Ready.

## Environment variables

| Variable | Default | Description |
|---|---|---|
| `THALAMUS_BASE_URL` | _(unset → stub)_ | Thalamus OpenAI-compatible gateway (incl. `/v1`); unset or `stub` → stub mode (CI/tests) |
| `THALAMUS_MODEL` | `mistralai/Mistral-Small-4-119B-2603` | Model used for `answer_question()` |
| `THALAMUS_BEARER_TOKEN` | _(empty)_ | Bearer token; required when `THALAMUS_BASE_URL` is a real gateway |
| `THALAMUS_EMBEDDING_MODEL` | `Snowflake/snowflake-arctic-embed-m` | Embedding model for recall query vectorisation — must match the model used during ingest in ai-test-lab |
| `COGNEE_DATA_PATH` | `/app/.cognee_system` | Where Cognee stores its databases (hydrated from `graphImage`) |
| `COGNEE_CONSISTENCY_TIMEOUT` | `30` | Seconds before the startup `consistency_check()` times out and **crashes the process** (Kubernetes restarts it). Must be a positive integer. Keep well below `startupProbe.failureThreshold × periodSeconds` (default 30 × 10s = 300s). |
| `COGNEE_LLM_RATE_LIMIT_REQUESTS` | `60` | Per-minute LLM call cap passed to `litellm.rpm_limit` |
| `COGNEE_SKIP_CONNECTION_TEST` | `true` (set in code) | Suppresses cognee's first-use probe; override with `false` to re-enable |
| `ALLOWED_ORIGINS` | — | Required — comma-separated CORS origins |

## Key files

- `app/cognee_client.py` — `setup_cognee()`, `recall()` (LanceDB vector search), `answer_question()` (Thalamus chat completion), `consistency_check()` (Kuzu node count)
- `app/routers/evaluate.py` — `POST /evaluate` router
- `app/schemas/__init__.py` — `EvaluateRequest`, `EvidenceItem`
- `app/main.py` — FastAPI app + lifespan (calls `setup_cognee` + `consistency_check`)

## Helm

The template renders only when `cogneeEval.graphImage` is set to a digest-pinned `@sha256` ref — skipped entirely when unset (e.g. kind without `COGNEE_GRAPH_TAG`). A non-digest value fails with `{{- fail }}`.

On Gardener the image digest is injected at deploy time via the `COGNEE_GRAPH_IMAGE` key in the Flux `valuesFrom` Secret. On kind it is set via `--set` in the Makefile.

`cogneeEval.dataStorageSize` sets the `emptyDir.sizeLimit` for the hydrated snapshot (default `5Gi`).

## Graph image

The graph image is built and published by **ai-test-lab** (separate repo) to `ghcr.io/ai-trust-services/ai-test-lab/cognee-graph:<tag>`. The `mirror-cognee-graph` composite action (`.github/actions/mirror-cognee-graph/`) re-tags it into `ghcr.io/<owner>/ai-trust-platform/cognee-graph` during `build-push-deploy.yml`. This repo does not build the graph image — there is no `promote-graph.yml` or `graph-image/` directory here.

## Testing

```bash
cd cognee-eval/backend
make setup      # first time — creates .venv, installs requirements-test.txt
make test-e2e   # 4 tests, no Docker or gateway needed
```

The e2e suite (`tests/e2e/`) uses `httpx.AsyncClient` + `ASGITransport` — no running server needed.

**Conftest design:**
- `cognee` and `litellm` are stubbed in `sys.modules` before any app import (not installed in CI).
- `app.cognee_client.consistency_check`, `recall`, and `answer_question` are replaced with `AsyncMock`/lambda in `_patch_cognee()` so tests never touch the real pipeline.
- `app.state.graph_ready = True` is set directly in the `client` fixture because `ASGITransport` does not trigger the ASGI lifespan — the lifespan's `consistency_check` call never runs in tests.
- `kuzu` and `lancedb` are never imported in tests because `consistency_check` and `recall` are patched before any call.
