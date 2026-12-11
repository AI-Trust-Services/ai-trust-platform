"""E2E tests for cognee-eval backend.

Covers POST /v1/evaluate only — the read-only graph serving path.
All cognee calls are mocked in conftest.py — no AI gateway needed.
"""

from __future__ import annotations

import httpx


# ── /v1/evaluate ──────────────────────────────────────────────────────────────


async def test_create_evaluation_returns_200(client: httpx.AsyncClient):
    r = await client.post(
        "/v1/evaluate", json={"question": "What is a high-risk AI system?"}
    )
    assert r.status_code == 200
    body = r.json()
    assert (
        body["answer"]
        == "High-risk AI systems are defined in Article 6 of the EU AI Act."
    )
    assert len(body["source_evidence"]) == 2
    assert body["source_evidence"][0]["node_id"] == "node-001"
    assert body["knowledge_gap"] is False


async def test_create_evaluation_knowledge_gap_when_no_passages(
    client: httpx.AsyncClient,
):
    import app.cognee_client as _cc
    from unittest.mock import AsyncMock

    orig = _cc.recall
    _cc.recall = AsyncMock(return_value=[])
    try:
        r = await client.post("/v1/evaluate", json={"question": "Unknown question?"})
        assert r.status_code == 200
        body = r.json()
        assert body["knowledge_gap"] is True
        assert body["source_evidence"] == []
    finally:
        _cc.recall = orig


# ── /health ───────────────────────────────────────────────────────────────────


async def test_health_returns_ok(client: httpx.AsyncClient):
    r = await client.get("/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok"}


async def test_health_returns_503_when_graph_not_ready(client: httpx.AsyncClient):
    from app.main import app

    app.state.graph_ready = False
    try:
        r = await client.get("/health")
        assert r.status_code == 503
        assert r.json()["status"] == "not_ready"
    finally:
        app.state.graph_ready = True
