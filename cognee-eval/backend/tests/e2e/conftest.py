"""E2E test infrastructure for cognee-eval backend.

Uses httpx.AsyncClient + ASGITransport — no running server needed.

All cognee calls (recall, answer_question) are mocked — they require a running
AI gateway and the full cognee pipeline which is not available in CI.
"""

from __future__ import annotations

import os
import sys
import types
from unittest.mock import AsyncMock, MagicMock

import pytest_asyncio
import httpx

os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:3001")
os.environ.setdefault("COGNEE_DATA_PATH", "/tmp/cognee_test")


# Stub out `cognee` and `litellm` before any app import — not installed in CI.
def _stub_cognee_modules() -> None:
    cognee_stub = types.ModuleType("cognee")
    cognee_stub.config = MagicMock()

    for name in [
        "cognee",
        "cognee.modules",
        "cognee.modules.search",
        "cognee.modules.search.types",
        "cognee.modules.search.types.SearchType",
    ]:
        sys.modules.setdefault(name, types.ModuleType(name))
    sys.modules["cognee"] = cognee_stub

    litellm_stub = types.ModuleType("litellm")
    litellm_stub.drop_params = False
    litellm_stub.num_retries = 0
    litellm_stub.rpm_limit = 0
    sys.modules.setdefault("litellm", litellm_stub)


_stub_cognee_modules()

_MOCK_PASSAGES = [
    {
        "text": "Article 6 defines high-risk AI systems.",
        "node_id": "node-001",
        "score": 0.92,
    },
    {
        "text": "Annex III lists high-risk use cases.",
        "node_id": "node-002",
        "score": 0.85,
    },
]
_MOCK_ANSWER = "High-risk AI systems are defined in Article 6 of the EU AI Act."


def _patch_cognee() -> None:
    import app.cognee_client as _cc

    _cc.setup_cognee = lambda: None
    _cc.consistency_check = lambda: (True, "graph ok (stub)")
    _cc.recall = AsyncMock(return_value=_MOCK_PASSAGES)
    _cc.answer_question = AsyncMock(return_value=_MOCK_ANSWER)


_patch_cognee()


@pytest_asyncio.fixture
async def client():
    from app.main import app

    # ASGITransport does not trigger the ASGI lifespan, so the lifespan's
    # consistency_check() never runs and app.state.graph_ready stays False.
    # Set it directly here to match what the patched consistency_check would do.
    app.state.graph_ready = True

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        timeout=10,
    ) as ac:
        yield ac
