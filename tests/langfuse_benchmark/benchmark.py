"""Benchmark the AI Trust Platform classifier against known ground truth, in Langfuse.

On demand (via the ``langfuse-test`` PR label, see
``.github/workflows/langfuse-benchmark.yml``) this:

1. logs into a deployed namespace over OIDC (``auth.login``),
2. **batch-imports** the ground-truth scenarios into the platform via
   ``POST /api/registry/v1/intake/batch`` (one multipart call; needs
   ``ENABLE_BATCH_IMPORT=true`` on the namespace — wired in ``k8s/env/ai-trust-test/.env``),
   setting ``business_owners`` to the bench user so the owner-scoped ``GET /systems``
   lookup can resolve each scenario name to its ``SYS-`` id,
3. **classifies** every scenario by driving the assessment pipeline:
   ``POST /assessment/open`` (starts the background AI prefill) → poll
   ``GET /assessment/state`` until ``prefill_pending`` is false → read the resolved
   ``tier``. Replaces the single-shot ``/classify/evaluate`` endpoint, which was
   removed. Runs bounded-concurrent over the systems (``BENCH_CONCURRENCY``, default 8;
   per-system poll budget ``BENCH_POLL_TIMEOUT_SECONDS``, default 120 — raise it, or
   lower concurrency, when a single-replica LLM backend makes prefills queue). A
   resolved tier that is not a real risk tier (e.g. the import stub's starting
   ``pending``) is counted as a miss, not a wrong answer. **Requires a live LLM** — in
   stub mode every answer is "not enough information" (``prefill_stub``), which is
   counted as a miss, not a score.
4. loads the whole run into Langfuse as a dataset + experiment, scoring predicted tier
   vs the baseline (the scenarios file's ``ground_truth_risk_tier``) so accuracy /
   precision / recall / F1 show up per tier under Datasets -> <name> -> Runs.

Scoring logic mirrors ``experiments/classify_trust_systems.py`` from the
``ai-testing-pipeline`` reference. The assessment pipeline resolves a tier to one of
``prohibited`` / ``high`` / ``minimal_no`` (``label_to_tier``); it does not emit the
``gpai-*`` tiers or ``transparency`` (transparency is a CO companion flag, not a tier).
Ground truth uses ``minimal_no`` / ``transparency`` / ``high`` / ``prohibited``, so a
``transparency`` scenario can never be matched by a prediction — that is inherent to the
flow, not a regression. ``RISK_TIERS`` still lists all six so any unexpected label scores
as a mismatch rather than crashing the evaluators.

Run locally against kind (:8080) — requires a live LLM for meaningful scores:
    APP_URL=http://localhost:8080 \
    BENCH_USERNAME=dev-engineer BENCH_PASSWORD=... \
    LANGFUSE_HOST=... LANGFUSE_PUBLIC_KEY=... LANGFUSE_SECRET_KEY=... \
        python tests/langfuse_benchmark/benchmark.py --limit 20

Offline self-test of the pure logic (no network, no Langfuse):
    python tests/langfuse_benchmark/benchmark.py --self-check
"""

from __future__ import annotations

import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import click
import httpx
from auth import login

# Least -> most restrictive. The assessment pipeline only resolves to minimal_no / high /
# prohibited; the gpai-* and transparency entries are retained so any unexpected label
# scores as a mismatch (not a crash) rather than because the current flow can emit them.
RISK_TIERS = [
    "minimal_no",
    "transparency",
    "gpai-standard",
    "gpai-systemic",
    "high",
    "prohibited",
]

TRUTH_KEY = "ground_truth_risk_tier"
DEFAULT_DATA = Path(__file__).resolve().parent / "scenarios_import.json"
DEFAULT_DATASET = "ai-trust-scenarios"

REGISTRY = "/api/registry/v1"

# Page size for GET /systems (the endpoint caps limit at 200).
SYSTEMS_PAGE_SIZE = 200
# Bounded concurrency over the per-system open→poll→resolve pipeline, so a live run
# over 339 systems stays in the tens-of-minutes range without hammering the single LLM
# backend or the registry pod. Env-overridable (BENCH_CONCURRENCY): lower it when the
# LLM backend is a single replica so prefills don't queue past the poll budget.
CLASSIFY_CONCURRENCY = int(os.getenv("BENCH_CONCURRENCY", "8"))
# Per-system poll budget. The background prefill fans out several LLM calls; a live
# deployment takes tens of seconds. On timeout the scenario is recorded as a miss.
# Env-overridable (BENCH_POLL_TIMEOUT_SECONDS): under LLM contention a single prefill
# can take much longer than the happy-path tens of seconds, so raise this (or lower
# BENCH_CONCURRENCY) to avoid silently counting slow-but-valid runs as misses.
POLL_INTERVAL_SECONDS = 3.0
POLL_TIMEOUT_SECONDS = float(os.getenv("BENCH_POLL_TIMEOUT_SECONDS", "120"))


# --------------------------------------------------------------------------- #
# Pure data wrangling (unit-tested via --self-check; no network).
# --------------------------------------------------------------------------- #
def scenario_pairs(path: Path) -> list[dict]:
    """(name, intended_purpose, truth) triples from the scenarios JSON."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    return [
        {
            "name": r["name"],
            "intended_purpose": r.get("intended_purpose", ""),
            "truth": r[TRUTH_KEY],
        }
        for r in data
        if r.get("name") and r.get(TRUTH_KEY)
    ]


# --------------------------------------------------------------------------- #
# Evaluators (ported from the reference; see module docstring). Langfuse imports
# are deferred so --self-check and import of this module stay network/SDK-free.
# --------------------------------------------------------------------------- #
def risk_tier_match(*, input, output, expected_output, metadata=None, **kwargs):
    from langfuse import Evaluation

    pred = (output or {}).get("risk_tier")
    exp = (expected_output or {}).get("risk_tier")
    return Evaluation(
        name="risk_tier_match",
        value=1.0 if pred == exp else 0.0,
        comment=f"predicted '{pred}' vs baseline '{exp}'",
    )


def tier_distance(*, input, output, expected_output, metadata=None, **kwargs):
    from langfuse import Evaluation

    pred = (output or {}).get("risk_tier")
    exp = (expected_output or {}).get("risk_tier")
    try:
        dist = abs(RISK_TIERS.index(pred) - RISK_TIERS.index(exp))
        value = 1.0 - dist / (len(RISK_TIERS) - 1)
    except ValueError:
        value = 0.0  # unknown / missing tier -> worst score, never crashes
    return Evaluation(
        name="tier_closeness",
        value=round(value, 3),
        comment=f"ordinal closeness of '{pred}' to '{exp}' (1.0 = exact)",
    )


def multiclass_metrics(*, item_results, **kwargs):
    from langfuse import Evaluation
    from sklearn.metrics import classification_report

    y_true, y_pred = [], []
    for r in item_results:
        exp = (
            r.item.expected_output
            if hasattr(r.item, "expected_output")
            else (r.item or {}).get("expected_output")
        )
        out = r.output or {}
        true_tier = (exp or {}).get("risk_tier")
        pred_tier = out.get("risk_tier")
        # Keep every ground-truth label. A failed classification (pred None) is a miss,
        # not a dropped row — otherwise failures would silently inflate the metrics.
        # The sentinel is outside RISK_TIERS, so it can never match a label and always
        # scores as a mismatch.
        if true_tier:
            y_true.append(true_tier)
            y_pred.append(pred_tier or "__classification_failed__")

    if not y_true:
        return []

    report = classification_report(
        y_true, y_pred, labels=RISK_TIERS, output_dict=True, zero_division=0
    )
    # Compute accuracy directly: classification_report omits the "accuracy" key when the
    # predictions contain values outside `labels` (e.g. the failure sentinel).
    accuracy = sum(t == p for t, p in zip(y_true, y_pred)) / len(y_true)
    evals = [Evaluation(name="accuracy", value=round(accuracy, 4))]
    for tier in RISK_TIERS:
        stats = report.get(tier, {})
        evals += [
            Evaluation(
                name=f"precision_{tier}", value=round(stats.get("precision", 0.0), 4)
            ),
            Evaluation(name=f"recall_{tier}", value=round(stats.get("recall", 0.0), 4)),
            Evaluation(name=f"f1_{tier}", value=round(stats.get("f1-score", 0.0), 4)),
        ]
    macro = report.get("macro avg", {})
    evals += [
        Evaluation(name="macro_precision", value=round(macro.get("precision", 0.0), 4)),
        Evaluation(name="macro_recall", value=round(macro.get("recall", 0.0), 4)),
        Evaluation(name="macro_f1", value=round(macro.get("f1-score", 0.0), 4)),
    ]
    return evals


# --------------------------------------------------------------------------- #
# Platform HTTP.
# --------------------------------------------------------------------------- #
def _client(app_url: str, cookies: dict[str, str]) -> httpx.Client:
    return httpx.Client(base_url=app_url.rstrip("/"), cookies=cookies, timeout=120)


def batch_import(client: httpx.Client, data_path: Path, owner: str) -> dict:
    """POST the scenarios file to /intake/batch. Returns the ImportResult body.

    The scenarios' extra `ground_truth_risk_tier` key is ignored by AISystemImport
    (model_config extra="ignore"), so the domain data uploads unchanged. Insert-only
    (no dedup).

    We set ``business_owners`` on every record to ``owner`` (the authenticated bench
    user) before upload. This is required for the id lookup to work: GET /systems scopes
    results to systems the caller owns/contributes to for a write-not-approve user, and
    the scenarios file carries no owner (every imported system would otherwise be owned
    by nobody and invisible to the lookup). ``business_owners`` is a field AISystemImport
    already accepts — this adds request *data*, not a new API field.
    """
    records = json.loads(Path(data_path).read_text(encoding="utf-8"))
    for rec in records:
        rec["business_owners"] = owner
    payload = json.dumps(records).encode("utf-8")
    resp = client.post(
        f"{REGISTRY}/intake/batch",
        files={"file": ("scenarios_import.json", payload, "application/json")},
        data={"target_status": "draft"},
    )
    if resp.status_code == 404:
        raise SystemExit(
            "POST /intake/batch returned 404 — ENABLE_BATCH_IMPORT is not true on this "
            "namespace. Deploy with ENABLE_BATCH_IMPORT=true (see k8s/env/ai-trust-test/.env)."
        )
    resp.raise_for_status()
    return resp.json()


def build_system_id_map(client: httpx.Client) -> dict[str, str]:
    """Build a ``name -> SYS-id`` map by paging GET /systems.

    GET /systems is ordered ``created_at DESC`` and caps ``limit`` at 200, so we page
    until a short page. On duplicate names (batch import is insert-only — a re-run
    inserts fresh copies) the first id seen wins, i.e. the most recently created.
    """
    mapping: dict[str, str] = {}
    offset = 0
    while True:
        resp = client.get(
            f"{REGISTRY}/systems",
            params={"limit": SYSTEMS_PAGE_SIZE, "offset": offset},
        )
        resp.raise_for_status()
        page = resp.json()
        for row in page:
            # First occurrence wins (newest, given created_at DESC ordering).
            mapping.setdefault(row["name"], row["id"])
        if len(page) < SYSTEMS_PAGE_SIZE:
            break
        offset += SYSTEMS_PAGE_SIZE
    return mapping


async def classify(client: httpx.AsyncClient, system_id: str) -> str | None:
    """Drive the assessment pipeline for one system and return its resolved risk tier.

    Flow (replaces the removed single-shot /classify/evaluate endpoint):
      1. GET /assessment/state — if a cycle is already prefilled and not failed
         (e.g. a prior `--skip-import` run already opened it, or a previous run's
         poll timed out while the server kept prefilling), skip the POST so we never
         schedule a *second* background prefill that races the first on the tier.
      2. POST /assessment/open — only when no usable cycle exists yet (not prefilled,
         or `prefill_failed`); seeds the cycle and starts the AI prefill pipeline
         (questionnaire → classification → hierarchy solver) in the background.
      3. Poll GET /assessment/state until ``prefill_pending`` flips false.
      4. Return the resolved top-level ``tier``.

    Returns ``None`` (scored as a miss) when:
      * the prefill failed (``prefill_failed``),
      * the prefill ran on the offline stub (``prefill_stub`` — no live LLM, every
        answer is "not enough information", so the classification is not meaningful),
      * the poll budget is exhausted, or
      * the prefill completed but left an unresolved tier (e.g. ``"pending"`` — the
        import stub's starting tier that the solver never overwrote). Any value not in
        ``RISK_TIERS`` is a non-answer, not a wrong answer, so it must score as a miss
        rather than a mismatch against the ground-truth tier.

    Mirrors the open→poll pattern in ``tests/integration/conftest.py``.
    """
    # Open only when there is no usable cycle. Re-POSTing /open while the server still
    # has llm_status=pending schedules a second background prefill that races the first
    # (nondeterministic tier) — so check state first and reuse an in-flight/done cycle.
    state = (
        await client.get(f"{REGISTRY}/systems/{system_id}/assessment/state")
    ).json()
    if not state.get("prefilled") or state.get("prefill_failed"):
        open_resp = await client.post(f"{REGISTRY}/systems/{system_id}/assessment/open")
        open_resp.raise_for_status()

    deadline = asyncio.get_running_loop().time() + POLL_TIMEOUT_SECONDS
    while True:
        state_resp = await client.get(
            f"{REGISTRY}/systems/{system_id}/assessment/state"
        )
        state_resp.raise_for_status()
        state = state_resp.json()
        if state.get("prefill_failed") or state.get("prefill_stub"):
            return None
        if not state.get("prefill_pending"):
            tier = state.get("tier")
            # A resolved tier outside RISK_TIERS (notably the import stub's starting
            # "pending", if the solver never landed a winner) is a non-answer, not a
            # prediction — count it as a miss so it isn't scored against ground truth.
            return tier if tier in RISK_TIERS else None
        if asyncio.get_running_loop().time() >= deadline:
            return None
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


async def classify_all(
    app_url: str,
    cookies: dict[str, str],
    pairs: list[dict],
    id_map: dict[str, str],
) -> dict[str, str | None]:
    """Classify every scenario with bounded concurrency; return ``name -> tier|None``.

    A scenario whose name has no imported system id (import/visibility gap) is recorded
    as a miss. Any error during the pipeline (HTTP, non-JSON body, unexpected state
    shape) is also a miss — a single scenario never aborts the run.
    """
    sem = asyncio.Semaphore(CLASSIFY_CONCURRENCY)
    preds: dict[str, str | None] = {}

    async with httpx.AsyncClient(
        base_url=app_url.rstrip("/"), cookies=cookies, timeout=POLL_TIMEOUT_SECONDS + 30
    ) as client:

        async def _one(name: str, system_id: str | None) -> None:
            if system_id is None:
                preds[name] = None
                return
            async with sem:
                try:
                    preds[name] = await classify(client, system_id)
                except (httpx.HTTPError, ValueError, KeyError):
                    # httpx.HTTPError: transport/status error. ValueError: a 2xx with a
                    # non-JSON body (e.g. an oauth2-proxy/nginx HTML page) → JSONDecodeError
                    # on .json(). KeyError: an unexpected state shape. Any of these is one
                    # scenario's miss — never abort the whole (~40 min) run before Langfuse.
                    preds[name] = None

        await asyncio.gather(*(_one(p["name"], id_map.get(p["name"])) for p in pairs))
    return preds


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #
@click.command()
@click.option(
    "--data",
    type=click.Path(path_type=Path),
    default=DEFAULT_DATA,
    show_default=True,
    help="Ground-truth scenarios JSON (with ground_truth_risk_tier).",
)
@click.option(
    "--limit",
    type=int,
    default=lambda: int(os.getenv("BENCH_LIMIT", "0")) or None,
    help="Max scenarios to run (default: all). Env: BENCH_LIMIT.",
)
@click.option(
    "--dataset",
    default=lambda: os.getenv("DATASET_NAME", DEFAULT_DATASET),
    help="Langfuse dataset name. Env: DATASET_NAME.",
)
@click.option(
    "--skip-import",
    is_flag=True,
    help="Skip the batch import step (classify against already-present systems).",
)
@click.option(
    "--self-check", is_flag=True, help="Offline self-test of the pure logic, then exit."
)
def main(
    data: Path,
    limit: int | None,
    dataset: str,
    skip_import: bool,
    self_check: bool,
) -> None:
    if self_check:
        return _self_check()

    app_url = os.environ.get("APP_URL", "http://localhost:8080")
    # The benchmark user needs systems:write (/intake/batch, /assessment/open) +
    # systems:read (GET /systems, /assessment/state). The ai_engineer role has both;
    # the platform admin (iam:manage only) does not. Default to dev-engineer, seeded on
    # dev/test clusters. This same identity is set as business_owners on every imported
    # system (so the owner-scoped GET /systems lookup can see them) — see batch_import.
    bench_user = os.environ.get("BENCH_USERNAME", "dev-engineer")
    bench_pass = os.environ.get("BENCH_PASSWORD")
    if not bench_pass:
        raise SystemExit("BENCH_PASSWORD must be set.")
    for var in ("LANGFUSE_HOST", "LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY"):
        if not os.environ.get(var):
            raise SystemExit(f"{var} must be set (push target for the benchmark).")

    pairs = scenario_pairs(data)
    if limit:
        pairs = pairs[:limit]
    if not pairs:
        raise SystemExit("No scenarios with ground truth found.")

    click.echo(f"Logging in as '{bench_user}' at {app_url} ...")
    cookies = login(app_url, bench_user, bench_pass)

    with _client(app_url, cookies) as client:
        # 1. Batch import (insert-only, no dedup — run once on a clean namespace).
        if not skip_import:
            result = batch_import(client, data, bench_user)
            click.echo(
                f"Batch import: {result.get('imported', 0)} imported, "
                f"{len(result.get('failed', []))} failed"
            )
            if not result.get("imported"):
                raise SystemExit("Batch import inserted 0 records — aborting.")

        # 2. Resolve each scenario name to its SYS-id (name -> id map via GET /systems).
        id_map = build_system_id_map(client)
        missing = [p["name"] for p in pairs if p["name"] not in id_map]
        if missing:
            click.echo(
                f"warn: {len(missing)} scenarios have no imported system "
                "(counted as a miss). The bench user must own the imported systems "
                "— confirm BENCH_USERNAME matches business_owners."
            )
        if not any(p["name"] in id_map for p in pairs):
            raise SystemExit(
                "No scenario resolved to a system id — aborting (nothing to classify)."
            )

    # 3. Classify every scenario through the assessment pipeline (open → poll → resolve),
    #    bounded-concurrent. This is the expensive part (one LLM prefill per system).
    click.echo(
        f"Classifying {len(pairs)} scenarios (concurrency {CLASSIFY_CONCURRENCY}) ..."
    )
    preds = asyncio.run(classify_all(app_url, cookies, pairs, id_map))
    failed = sum(1 for p in pairs if preds.get(p["name"]) is None)
    if failed:
        click.echo(
            f"warn: {failed} scenarios produced no tier (miss) — failed/stubbed "
            "prefill, timeout, or missing system."
        )

    # 4. Seed the Langfuse dataset (idempotent via name-as-id) and run the experiment.
    # get_client() reads LANGFUSE_TRACING_ENVIRONMENT automatically, so the experiment's
    # traces are tagged with the deploy namespace and are filterable by environment in
    # Langfuse alongside the platform's own traces from this namespace.
    from langfuse import get_client

    environment = (
        os.environ.get("LANGFUSE_TRACING_ENVIRONMENT", "").strip() or "default"
    )
    langfuse = get_client()
    if not langfuse.auth_check():
        raise SystemExit(f"Langfuse auth failed for {os.environ['LANGFUSE_HOST']}.")
    click.echo(f"Langfuse environment: {environment}")

    langfuse.create_dataset(
        name=dataset,
        description="AI Trust Platform EU AI Act classification benchmark vs ground truth.",
    )
    for p in pairs:
        langfuse.create_dataset_item(
            dataset_name=dataset,
            id=p["name"],
            input={"name": p["name"], "intended_purpose": p["intended_purpose"]},
            expected_output={"risk_tier": p["truth"]},
        )

    async def task(*, item, **kwargs) -> dict:
        name = (item.input or {}).get("name")
        return {"risk_tier": preds.get(name)}

    ts = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    experiment = langfuse.get_dataset(dataset).run_experiment(
        name=f"benchmark-{ts}",
        description="AI Trust Platform classifier vs ground truth.",
        task=task,
        evaluators=[risk_tier_match, tier_distance],
        run_evaluators=[multiclass_metrics],
    )
    print(experiment.format())
    langfuse.flush()
    print(f"\nView: {os.environ['LANGFUSE_HOST'].rstrip('/')}/")


def _self_check() -> None:
    # scenario_pairs keeps only records with both name and ground truth.
    import tempfile

    sample = [
        {"name": "a", "intended_purpose": "x", TRUTH_KEY: "high"},
        {"name": "b", "intended_purpose": "y"},  # no truth -> dropped
        {"intended_purpose": "z", TRUTH_KEY: "minimal_no"},  # no name -> dropped
    ]
    with tempfile.NamedTemporaryFile(
        "w", suffix=".json", delete=False, encoding="utf-8"
    ) as fh:
        json.dump(sample, fh)
        tmp = Path(fh.name)
    pairs = scenario_pairs(tmp)
    tmp.unlink()
    assert [p["name"] for p in pairs] == ["a"], pairs

    # RISK_TIERS ordering is self-consistent and covers the 4 ground-truth tiers.
    for t in ("minimal_no", "transparency", "high", "prohibited"):
        assert t in RISK_TIERS, t
    assert RISK_TIERS.index("minimal_no") < RISK_TIERS.index("prohibited")

    # The import stub's starting tier is "pending" — it must NOT be a valid risk tier,
    # so classify() scores an unresolved cycle as a miss, not a mismatch (see classify).
    assert "pending" not in RISK_TIERS

    _check_system_id_map_paging()
    _check_classify_miss_rules()

    print("self-check ok")


def _check_system_id_map_paging() -> None:
    """build_system_id_map pages until a short page and keeps the first id per name."""
    # Page 1 is full (SYSTEMS_PAGE_SIZE rows) so a second page must be fetched; "dup"
    # appears on both pages and the first (page-1) id must win.
    page1 = [{"name": f"s{i}", "id": f"SYS-{i:04d}"} for i in range(SYSTEMS_PAGE_SIZE)]
    page1[0] = {"name": "dup", "id": "SYS-NEW"}
    page2 = [{"name": "dup", "id": "SYS-OLD"}, {"name": "last", "id": "SYS-LAST"}]

    def handler(request: httpx.Request) -> httpx.Response:
        offset = int(request.url.params.get("offset", "0"))
        return httpx.Response(200, json=page1 if offset == 0 else page2)

    client = httpx.Client(
        base_url="http://test", transport=httpx.MockTransport(handler)
    )
    mapping = build_system_id_map(client)
    client.close()
    assert mapping["dup"] == "SYS-NEW", mapping["dup"]  # first (page-1) id wins
    assert mapping["last"] == "SYS-LAST", mapping  # second page was fetched
    assert len(mapping) == SYSTEMS_PAGE_SIZE + 1, len(mapping)


def _check_classify_miss_rules() -> None:
    """classify() returns the tier on success and None for every miss variant."""

    def run(state_body: dict) -> str | None:
        def handler(request: httpx.Request) -> httpx.Response:
            if request.url.path.endswith("/assessment/open"):
                return httpx.Response(200, json={})
            # Always "not prefilled" so classify() issues the /open then reads state.
            if request.method == "GET":
                return httpx.Response(200, json=state_body)
            return httpx.Response(200, json={})

        async def _run() -> str | None:
            async with httpx.AsyncClient(
                base_url="http://test", transport=httpx.MockTransport(handler)
            ) as client:
                return await classify(client, "SYS-0001")

        return asyncio.run(_run())

    base = {"prefilled": False, "prefill_pending": False}
    assert run({**base, "tier": "high"}) == "high"  # success
    assert run({**base, "tier": "pending"}) is None  # unresolved tier -> miss
    assert run({**base, "tier": None}) is None  # no tier -> miss
    assert run({**base, "prefill_failed": True}) is None  # failed -> miss
    assert run({**base, "prefill_stub": True}) is None  # offline stub -> miss


if __name__ == "__main__":
    main()
