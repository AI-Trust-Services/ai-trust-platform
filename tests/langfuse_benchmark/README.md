# Langfuse classification benchmark

On-demand benchmark of the AI Trust Platform's EU AI Act classifier against a
known-ground-truth dataset, with results visualised in **Langfuse** (dataset +
experiment run, scored per risk tier).

## What it does

1. **Logs in** to a deployed namespace over OIDC through oauth2-proxy (`auth.login` —
   the same real-login flow `tests/e2e_system/` uses, no `X-Forwarded-*` bypass).
2. **Batch-imports** `scenarios_import.json` (339 ground-truth scenarios) via
   `POST /api/registry/v1/intake/batch` — one multipart call. Requires
   `ENABLE_BATCH_IMPORT=true` on the namespace (wired into `k8s/env/ai-trust-test/.env`;
   see the root `CLAUDE.md`). If the flag is off the endpoint 404s and the script aborts
   with a clear message. The benchmark sets `business_owners` to the bench user on every
   record before upload, so the owner-scoped `GET /systems` lookup (next step) can see
   them.
3. **Classifies** every scenario by driving the **assessment pipeline**. Per system:
   `POST …/assessment/open` starts the AI prefill (questionnaire → classification →
   hierarchy solver) in the background → poll `GET …/assessment/state` until
   `prefill_pending` is false → read the resolved top-level `tier`. Systems are resolved
   from scenario name to `SYS-` id by paging `GET /systems`, and classified
   bounded-concurrent. **A live LLM is required for meaningful scores** — in stub mode
   (no live model) every answer is "not enough information" (`prefill_stub`), which the
   benchmark counts as a miss, not a tier. A failed/stubbed prefill, a per-system poll
   timeout, or a scenario with no imported system are all counted as misses.
4. **Pushes to Langfuse**: creates/updates the `ai-trust-scenarios` dataset (one item per
   scenario, `expected_output` = the scenario's `ground_truth_risk_tier`) and runs an
   experiment that scores the predictions. Evaluators: `risk_tier_match` (exact),
   `tier_closeness` (ordinal distance), and run-level `multiclass_metrics`
   (accuracy + per-tier precision/recall/F1 + macro averages, via scikit-learn).

The assessment pipeline resolves a tier to one of `minimal_no`, `high`, or `prohibited`
(`hierarchy_solver.label_to_tier`); it does **not** emit the `gpai-*` tiers or
`transparency` (transparency is a compliance-officer companion flag, not a tier). Ground
truth uses `minimal_no` / `transparency` / `high` / `prohibited`, so a `transparency`
scenario can never be matched by a prediction — this is inherent to the current flow, not
a regression. `RISK_TIERS` still lists all six so any unexpected label scores as a
mismatch rather than crashing the ordinal/sklearn evaluators.

## Files

| File | Purpose |
|---|---|
| `benchmark.py` | The script (`click` CLI). Import → classify → score → Langfuse. |
| `auth.py` | OIDC login + stdlib HTML form parsing (lifted from `tests/e2e_system/conftest.py`). |
| `scenarios_import.json` | 339 ground-truth scenarios (`name`, `org_role`, `intended_purpose`, `ground_truth_risk_tier`). |
| `requirements.txt` | `httpx`, `click`, `langfuse==5.0.3` (matches backend), `scikit-learn`. |

## Run it

### CI (the normal path)

Add the **`langfuse-test`** label to a PR (after `garden-deploy` has deployed the PR
author's namespace). `.github/workflows/langfuse-benchmark.yml` runs this script against
`https://<github-username>.ai-trust-test…` and comments the result on the PR.

### Locally against kind (`:8080`)

Local kind defaults to the **offline LLM stub**, so every scenario comes back
`prefill_stub` and is counted as a miss — a local run proves the plumbing (import →
id lookup → open → poll → Langfuse push) but is **not** a meaningful benchmark. For real
scores, point `APP_URL` at a namespace with a live LLM configured, or configure a live
provider on the kind deployment.

```bash
pip install -r tests/langfuse_benchmark/requirements.txt

# needs ENABLE_BATCH_IMPORT=true on the registry backend:
#   set it in .env, then: make upgrade && make rollout
APP_URL=http://localhost:8080 \
BENCH_USERNAME=dev-engineer BENCH_PASSWORD=<dev-user-pass> \
LANGFUSE_HOST=<url> LANGFUSE_PUBLIC_KEY=<pk> LANGFUSE_SECRET_KEY=<sk> \
    python tests/langfuse_benchmark/benchmark.py --limit 20
```

### Offline self-test (no network, no Langfuse)

```bash
python tests/langfuse_benchmark/benchmark.py --self-check
```

## Options / env

| Flag | Env | Default | Meaning |
|---|---|---|---|
| `--limit` | `BENCH_LIMIT` | all 339 | Cap the number of scenarios. |
| `--dataset` | `DATASET_NAME` | `ai-trust-scenarios` | Langfuse dataset name. |
| `--skip-import` | — | off | Classify against systems already in the namespace (no import). |
| `--data` | — | `scenarios_import.json` | Alternative ground-truth file. |
| `--self-check` | — | off | Run the offline logic self-test and exit. |
| — | `APP_URL` | `http://localhost:8080` | Platform entry point (oauth2-proxy). |
| — | `BENCH_USERNAME` / `BENCH_PASSWORD` | `dev-engineer` / — | Benchmark login. Needs `systems:write` (`/intake/batch`, `/assessment/open`) + `systems:read` (`GET /systems`, `/assessment/state`) — the `ai_engineer` role has both; the platform admin (`iam:manage` only) does **not**. Also set as `business_owners` on each imported system so the lookup can see them. |
| — | `LANGFUSE_HOST` / `LANGFUSE_PUBLIC_KEY` / `LANGFUSE_SECRET_KEY` | — | Langfuse push target (required). |
| — | `LANGFUSE_TRACING_ENVIRONMENT` | `default` | Tags the experiment's traces with this environment (the workflow sets it to the deploy namespace), so the run is filterable by environment in Langfuse alongside the platform's own traces. |

> **Note** — batch import is insert-only (no dedup); each run inserts a fresh copy of the
> scenarios. The Langfuse dataset is keyed by scenario `name`, so dataset items are
> idempotent across runs even though the imported systems are not.
>
> **Re-running against the same systems** (`--skip-import`) is safe: for each system the
> benchmark first reads `GET /assessment/state` and only POSTs `/open` when no cycle is
> prefilled yet (or the last prefill `failed`). So a run whose client-side poll timed out
> while the server was still prefilling will reuse that in-flight cycle rather than
> starting a second, racing prefill. `--skip-import` also requires that the already-present
> systems were imported by the **same** `BENCH_USERNAME`, since `GET /systems` is
> owner-scoped for a write-not-approve user.
