"""
IT-18: Document upload size cap (20 MB) is rejected with 413 before reaching object store.
IT-19: Audit trail is append-only — the audit backend exposes no DELETE or UPDATE paths.
IT-28: Registration document round-trips through the real object store (SeaweedFS) —
       upload, then read back byte-for-byte via the presigned download URL.
"""

from __future__ import annotations

import secrets

import httpx
import pytest

from conftest import (
    TEST_USER_HEADERS,
    REGISTRY_URL,
    AUDIT_URL,
    register_system,
)


# ---------------------------------------------------------------------------
# IT-28
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_registration_document_round_trips_through_object_store(
    registry: httpx.AsyncClient,
):
    """A registration document actually reaches the object store (SeaweedFS) on
    upload and can be read back byte-for-byte via its presigned download URL.

    Every other test touching the object-store client (unit + e2e) patches it to
    a no-op, so this is the only automated check that a real write + read against
    the object store succeeds end-to-end. A regression here (e.g. SeaweedFS volume
    growth starvation returning 500s on write, or a broken presigned-URL scheme)
    would not be caught by the mocked suites.
    """
    system = await register_system(registry, name="Doc Round-Trip IT Test")
    system_id = system["id"]

    content = f"integration-test-payload-{secrets.token_hex(8)}".encode()

    upload_r = await registry.post(
        f"/v1/systems/{system_id}/documents",
        files={"file": ("roundtrip.pdf", content, "application/pdf")},
        headers=TEST_USER_HEADERS,
        timeout=30,
    )
    assert upload_r.status_code == 200, f"Upload failed: {upload_r.text[:300]}"
    docs = upload_r.json().get("registration_documents") or []
    assert docs, "Uploaded document missing from registration_documents"
    assert docs[-1]["filename"] == "roundtrip.pdf"
    doc_index = len(docs) - 1

    download_r = await registry.get(
        f"/v1/systems/{system_id}/documents/{doc_index}/download-url",
        headers=TEST_USER_HEADERS,
    )
    assert download_r.status_code == 200, (
        f"download-url failed: {download_r.text[:300]}"
    )
    presigned_url = download_r.json()["url"]

    # The presigned URL points directly at the object store (not the registry
    # backend), so it must be fetched with a plain client, not the `registry` fixture.
    async with httpx.AsyncClient(timeout=15) as plain:
        fetched = await plain.get(presigned_url)
    assert fetched.status_code == 200, (
        f"Presigned GET failed: {fetched.status_code} {fetched.text[:300]}"
    )
    assert fetched.content == content, (
        "Downloaded bytes differ from the uploaded document"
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
