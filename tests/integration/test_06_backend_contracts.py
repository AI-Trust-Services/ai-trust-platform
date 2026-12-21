"""
IT-18: Document upload size cap (20 MB) is rejected with 413 before reaching object store.
IT-19: Audit trail is append-only — the audit backend exposes no DELETE or UPDATE paths.
"""

from __future__ import annotations

import httpx
import pytest

from conftest import (
    TEST_USER_HEADERS,
    REGISTRY_URL,
    AUDIT_URL,
    register_system,
)


# ---------------------------------------------------------------------------
# IT-18
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registration_document_upload_size_cap(
    registry: httpx.AsyncClient,
):
    """A registration document larger than 20 MB is rejected with 413
    before the backend attempts to write it to object store."""
    system = await register_system(registry, name="Doc Size Cap IT Test")
    system_id = system["id"]

    oversized = b"x" * (20 * 1024 * 1024 + 1)  # 20 MB + 1 byte

    r = await registry.post(
        f"/v1/systems/{system_id}/documents",
        files={"file": ("big.pdf", oversized, "application/pdf")},
        headers=TEST_USER_HEADERS,
        timeout=30,
    )
    assert r.status_code == 413, (
        f"Expected 413 for oversized upload, got {r.status_code}: {r.text[:200]}"
    )


# ---------------------------------------------------------------------------
# IT-19
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_audit_trail_is_append_only():
    """The audit backend must not expose any DELETE or UPDATE (PUT/PATCH) routes.
    Verified by checking the OpenAPI schema — if no such operations are listed,
    the contract holds by design."""
    async with httpx.AsyncClient(base_url=AUDIT_URL, timeout=10) as audit:
        r = await audit.get("/openapi.json")
        assert r.status_code == 200, f"Could not fetch audit OpenAPI schema: {r.text}"

    schema = r.json()
    paths = schema.get("paths", {})
    destructive_ops: list[str] = []
    for path, methods in paths.items():
        for method in methods:
            if method.lower() in ("delete", "put", "patch"):
                destructive_ops.append(f"{method.upper()} {path}")

    assert not destructive_ops, (
        "Audit backend exposes destructive operations — append-only contract violated:\n"
        + "\n".join(destructive_ops)
    )
