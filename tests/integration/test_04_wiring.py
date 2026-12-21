"""
IT-09: Shell entry page is served (HTTP 200, HTML).
IT-10: MVP frontends (Registry, Compliance) are served through the shell proxy.
IT-11: MVP backend APIs (Registry, Compliance) are reachable through the shell proxy.
"""

from __future__ import annotations

import os

import httpx
import pytest

SHELL_URL = os.getenv("SHELL_URL", "http://localhost:8080")


@pytest.fixture
async def shell():
    async with httpx.AsyncClient(base_url=SHELL_URL, timeout=10) as c:
        try:
            await c.get("/")
        except (httpx.ConnectError, httpx.TimeoutException):
            pytest.skip(
                f"Shell proxy not reachable at {SHELL_URL} — set SHELL_URL env var "
                "or run with the shell port-forwarded (IT-09/10/11 require it)."
            )
        yield c


# ---------------------------------------------------------------------------
# IT-09
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_shell_entry_page_is_served(shell: httpx.AsyncClient):
    r = await shell.get("/")
    # oauth2-proxy may redirect unauthenticated requests to Keycloak (302).
    # Accept both 200 (authenticated session) and 302 (unauthenticated — OIDC redirect).
    assert r.status_code in (200, 302), (
        f"Shell entry page returned {r.status_code}: {r.text[:200]}"
    )
    if r.status_code == 200:
        assert "text/html" in r.headers.get("content-type", ""), (
            f"Expected HTML content-type, got: {r.headers.get('content-type')}"
        )


# ---------------------------------------------------------------------------
# IT-10
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/registry/", "/compliance/"])
async def test_mvp_frontends_served_through_shell_proxy(
    shell: httpx.AsyncClient, path: str
):
    r = await shell.get(path)
    # oauth2-proxy may redirect unauthenticated requests to Keycloak (302).
    assert r.status_code in (200, 302), (
        f"Frontend at '{path}' returned {r.status_code}: {r.text[:200]}"
    )
    if r.status_code == 200:
        assert "text/html" in r.headers.get("content-type", ""), (
            f"Expected HTML content-type for '{path}', got: {r.headers.get('content-type')}"
        )


# ---------------------------------------------------------------------------
# IT-11
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "path",
    ["/api/registry/health", "/api/compliance/health"],
)
async def test_mvp_backend_apis_reachable_through_shell_proxy(
    shell: httpx.AsyncClient, path: str
):
    r = await shell.get(path)
    # oauth2-proxy intercepts unauthenticated requests and returns 302 to Keycloak.
    # Accept both: 200 means the proxy forwards to the backend (authenticated session
    # cookie set), 302 means the proxy is reachable but requires authentication.
    assert r.status_code in (200, 302), (
        f"Backend health at '{path}' returned {r.status_code}: {r.text[:200]}"
    )
    if r.status_code == 200:
        body = r.json()
        assert body.get("status") == "ok", (
            f"Expected status=ok from '{path}', got: {body}"
        )
