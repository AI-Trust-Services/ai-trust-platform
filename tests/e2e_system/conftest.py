"""E2E System test infrastructure.

Runs black-box against a live platform (kind, ai-trust-dev, or ai-trust-main) through the
single entry point (oauth2-proxy on APP_URL). Unlike tests/integration, this suite:

- goes through the shell proxy on :8080 (``/api/<svc>/v1/...``), never backend ports;
- authenticates with a REAL Keycloak OIDC session cookie — no ``X-Forwarded-*`` header bypass.

Auth model: a real authorization-code login is performed once per persona per session (see
``login``). The resulting oauth2-proxy session cookie is captured and replayed into a lightweight
per-test ``httpx.AsyncClient``. Doing the real login in a session-scoped SYNC fixture via
``asyncio.run`` (then handing tests plain cookie dicts) keeps every ``AsyncClient`` on the test's
own event loop — the same pattern tests/integration uses to avoid session-scoped async-loop issues.

Personas (one Keycloak user + one role each; single-role invariant):
- admin       — APP_ADMIN_USERNAME, platform_administrator (provisions the others, cleans up).
- engineer    — e2e-engineer-<suffix>, ai_engineer.
(owner / compliance / contributor are added as their scenarios are implemented.)
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from html.parser import HTMLParser

import httpx
import pytest
import pytest_asyncio

APP_URL = os.getenv("APP_URL", "http://localhost:8080").rstrip("/")
KEYCLOAK_URL = os.getenv("KEYCLOAK_URL", "http://localhost:8180").rstrip("/")
ADMIN_USER = os.getenv("APP_ADMIN_USERNAME", "admin")
ADMIN_PASS = os.environ.get("APP_ADMIN_PASSWORD", "")

# Unique per session so parallel runs / reruns never collide on Keycloak usernames.
SUFFIX = os.getenv("E2E_SUFFIX") or uuid.uuid4().hex[:8]
TEMP_PASS = "E2eTempPass1!"  # temporary password set at user creation (POST /users forces temporary)
PERM_PASS = (
    "E2eSystem1!"  # permanent password set via the one-time UPDATE_PASSWORD action
)

# Session-level state.
_created_system_ids: list[str] = []
_created_user_ids: list[str] = []
_sessions: dict[str, dict[str, str]] = {}  # persona key -> captured cookie dict
_usernames: dict[str, str] = {}  # persona key -> keycloak username


# ---------------------------------------------------------------------------
# Keycloak login-form parsing (stdlib only — no lxml/bs4)
# ---------------------------------------------------------------------------


class _FormParser(HTMLParser):
    """Collects every <form> with its action and the names of its <input> fields."""

    def __init__(self) -> None:
        super().__init__()
        self.forms: list[dict] = []
        self._cur: dict | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "form":
            self._cur = {"action": a.get("action"), "inputs": set()}
            self.forms.append(self._cur)
        elif tag == "input" and self._cur is not None and a.get("name"):
            self._cur["inputs"].add(a["name"])

    def handle_endtag(self, tag: str) -> None:
        if tag == "form":
            self._cur = None


def _forms(html: str) -> list[dict]:
    p = _FormParser()
    p.feed(html)
    return p.forms


def _pick_form(forms: list[dict], required: set[str]) -> dict | None:
    """First form whose inputs cover ``required`` and that has an action URL."""
    for f in forms:
        if f["action"] and required <= f["inputs"]:
            return f
    return None


async def login(
    username: str, password: str, *, new_password: str | None = None
) -> dict[str, str]:
    """Perform a real OIDC authorization-code login and return the resulting cookie dict.

    Steps: GET APP_URL/oauth2/start -> oauth2-proxy 302 -> Keycloak login page -> POST credentials ->
    (first login only) UPDATE_PASSWORD page -> POST new password -> 302 /oauth2/callback ->
    oauth2-proxy sets the session cookie -> 200 shell. ``new_password`` is required for a
    freshly-created user (temporary password); omit it for an account with a permanent password.

    We hit ``/oauth2/start`` (the canonical login initiation) rather than ``/`` so the flow works
    whether or not oauth2-proxy shows its "Sign in with …" provider-button interstitial page.
    """
    async with httpx.AsyncClient(follow_redirects=True, timeout=30) as c:
        r = await c.get(f"{APP_URL}/oauth2/start", params={"rd": "/"})
        form = _pick_form(_forms(r.text), {"username", "password"})
        assert form, (
            f"No Keycloak login form at {r.url} for '{username}'. "
            f"Page start:\n{r.text[:500]}"
        )
        r = await c.post(
            form["action"], data={"username": username, "password": password}
        )

        update = _pick_form(_forms(r.text), {"password-new", "password-confirm"})
        if update:
            assert new_password, (
                f"Keycloak requires a password update for '{username}' "
                "but new_password was not provided"
            )
            r = await c.post(
                update["action"],
                data={"password-new": new_password, "password-confirm": new_password},
            )

        assert r.status_code == 200, (
            f"Login for '{username}' did not land on 200 (got {r.status_code}).\n"
            f"Body start:\n{r.text[:400]}"
        )
        cookies = {ck.name: ck.value for ck in c.cookies.jar}
        assert cookies, f"No session cookie captured after login for '{username}'"
        return cookies


# ---------------------------------------------------------------------------
# Session-scoped provisioning + cleanup (sync fixture, real login via asyncio.run)
# ---------------------------------------------------------------------------


@pytest.fixture(scope="session", autouse=True)
def _provision_personas():
    assert ADMIN_PASS, (
        "APP_ADMIN_PASSWORD must be set (source .env locally, or the CI secret). "
        "The E2E system suite logs the admin in via real OIDC — there is no header bypass."
    )
    asyncio.run(_setup())
    yield
    asyncio.run(_cleanup())


async def _setup() -> None:
    admin_cookies = await login(ADMIN_USER, ADMIN_PASS)
    _sessions["admin"] = admin_cookies
    _usernames["admin"] = ADMIN_USER

    await _provision_user(
        admin_cookies, "engineer", f"e2e-engineer-{SUFFIX}", "ai_engineer"
    )
    await _provision_user(
        admin_cookies, "owner", f"e2e-owner-{SUFFIX}", "business_owner"
    )
    await _provision_user(
        admin_cookies, "compliance", f"e2e-compliance-{SUFFIX}", "ai_compliance_officer"
    )
    await _provision_user(
        admin_cookies, "contributor", f"e2e-contributor-{SUFFIX}", "ai_engineer"
    )


async def _provision_user(
    admin_cookies: dict[str, str], key: str, username: str, role: str
) -> None:
    """Create a Keycloak user (idempotent) and assign one role, then capture its OIDC session."""
    async with httpx.AsyncClient(
        base_url=APP_URL, cookies=admin_cookies, timeout=30
    ) as a:
        r = await a.post(
            "/api/users/v1/users",
            json={
                "username": username,
                "email": f"{username}@e2e.example.com",
                "firstName": "E2E",
                "lastName": "Test",
                "temporaryPassword": TEMP_PASS,
            },
        )
        assert r.status_code in (
            201,
            409,
        ), f"create user {username}: {r.status_code} {r.text}"

        s = await a.get("/api/users/v1/users", params={"search": username})
        assert s.status_code == 200, s.text
        users_list = s.json().get("users", s.json())
        uid = next((u["id"] for u in users_list if u.get("username") == username), None)
        assert uid, f"user '{username}' not found after creation"

        rr = await a.post(f"/api/users/v1/users/{uid}/roles/{role}")
        assert rr.status_code in (
            200,
            201,
            204,
        ), f"assign role {role}: {rr.status_code} {rr.text}"

    _created_user_ids.append(uid)
    _usernames[key] = username
    _sessions[key] = await login(username, TEMP_PASS, new_password=PERM_PASS)


async def _cleanup() -> None:
    # Delete rules (issue: delete permissions): only the system Owner may delete a
    # system, and only once it has no assessments. Draft assessments are deleted by
    # the Owner, submitted ones by the CO. Approved/inactive assessments are
    # undeletable, so their systems are expected leftovers (409) until a
    # decommission state exists.
    admin_cookies = _sessions.get("admin")
    if not admin_cookies:
        return
    by_username = {u: _sessions[k] for k, u in _usernames.items() if k in _sessions}
    co_cookies = _sessions.get("compliance")

    def _client(cookies) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=APP_URL, cookies=cookies, timeout=30)

    reader_cookies = co_cookies or _sessions.get("owner") or admin_cookies
    async with _client(reader_cookies) as reader:
        for sid in _created_system_ids:
            r = await reader.get(f"/api/registry/v1/systems/{sid}")
            if r.status_code == 404:
                continue
            owner_cookies = by_username.get(r.json().get("business_owners") or "")
            if not owner_cookies:
                print(f"Warning: cleanup of system {sid} -> owner session unknown")
                continue
            ar = await reader.get(
                "/api/compliance/v1/assessments", params={"ai_system_id": sid}
            )
            assessments = ar.json() if ar.status_code == 200 else []
            # Approved/inactive cycles are undeletable → the system 409s by design.
            frozen = any(a["status"] in ("approved", "inactive") for a in assessments)
            async with _client(owner_cookies) as owner:
                for a in assessments:
                    if a["status"] in ("approved", "inactive"):
                        continue
                    submitted = a["status"] in (
                        "submitted",
                        "pending_review",
                        "under_review",
                    )
                    actor = reader if submitted and co_cookies else owner
                    d = await actor.delete(f"/api/compliance/v1/assessments/{a['id']}")
                    if d.status_code not in (200, 404):
                        print(
                            f"Warning: cleanup of assessment {a['id']} -> "
                            f"{d.status_code}: {d.text}"
                        )
                r = await owner.delete(f"/api/registry/v1/systems/{sid}")
            ok = (200, 204, 404) + ((409,) if frozen else ())
            if r.status_code not in ok:
                print(f"Warning: cleanup of system {sid} -> {r.status_code}: {r.text}")
    async with httpx.AsyncClient(
        base_url=APP_URL, cookies=admin_cookies, timeout=30
    ) as a:
        for uid in _created_user_ids:
            r = await a.delete(f"/api/users/v1/users/{uid}")
            if r.status_code not in (200, 204, 404):
                print(f"Warning: cleanup of user {uid} -> {r.status_code}: {r.text}")
    _created_system_ids.clear()
    _created_user_ids.clear()


# ---------------------------------------------------------------------------
# Domain helpers (re-exported for test modules)
# ---------------------------------------------------------------------------

# Imported here so test files can do `from conftest import VALID_TIERS, register_system`
# rather than knowing about the helpers module.
from helpers import VALID_TIERS, BUSINESS_ANSWERS
from helpers import register_manual_system as _reg


async def register_system(
    client: httpx.AsyncClient,
    *,
    flags: dict | None = None,
    business_answers: dict | None = None,
    name: str | None = None,
    mode: str = "manual_questionnaire",
) -> dict:
    """Convenience wrapper — forwards session state to helpers.register_manual_system."""
    return await _reg(
        client,
        APP_URL,
        _created_system_ids,
        flags=flags,
        business_answers=business_answers,
        name=name or f"E2E System {SUFFIX}",
        mode=mode,
    )


# ---------------------------------------------------------------------------
# Per-test fixtures
# ---------------------------------------------------------------------------


def _authed_client(key: str) -> httpx.AsyncClient:
    client = httpx.AsyncClient(
        base_url=APP_URL,
        cookies=_sessions[key],
        follow_redirects=True,
        timeout=30,
    )
    # The persona's Keycloak username — workflow payloads reference assignees by username.
    client.e2e_username = _usernames[key]
    return client


@pytest.fixture
def app_url() -> str:
    return APP_URL


@pytest_asyncio.fixture
async def admin_client():
    c = _authed_client("admin")
    yield c
    await c.aclose()


@pytest_asyncio.fixture
async def engineer():
    c = _authed_client("engineer")
    yield c
    await c.aclose()


@pytest_asyncio.fixture
async def owner():
    c = _authed_client("owner")
    yield c
    await c.aclose()


@pytest_asyncio.fixture
async def compliance():
    c = _authed_client("compliance")
    yield c
    await c.aclose()


@pytest_asyncio.fixture
async def contributor():
    c = _authed_client("contributor")
    yield c
    await c.aclose()


# ---------------------------------------------------------------------------
# Workflow helper (importable from test modules)
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Single-page assessment helpers (importable from test modules)
# ---------------------------------------------------------------------------


async def open_assessment(client: httpx.AsyncClient, system_id: str) -> dict:
    """POST /assessment/open — lazy AI prefill + classification. Returns the state."""
    r = await client.post(f"/api/registry/v1/systems/{system_id}/assessment/open")
    assert r.status_code == 200, f"open failed: {r.status_code} {r.text[:300]}"
    return r.json()


async def confirm_all(client: httpx.AsyncClient, system_id: str, state: dict) -> None:
    """Owner-confirm every question (the submit gate).

    Waits for the background prefill to finish first — otherwise _on_batch may
    overwrite a manually-set answer with NOT_ENOUGH_INFORMATION after our POST,
    causing the confirm gate to reject with 422.

    Always POSTs a real answer before confirming; skips on answer-422
    (appliesWhen-gated questions).
    """
    import json as _json

    _MULTISELECT_KEYS = {"Scope_2", "Prohibited_1", "High_Risk_1", "High_Risk_2"}

    base = f"/api/registry/v1/systems/{system_id}/assessment"

    # Wait for prefill to complete before touching answers.
    deadline = time.time() + 30
    while time.time() < deadline:
        poll_r = await client.get(f"{base}/state")
        assert poll_r.status_code == 200, poll_r.text
        if not poll_r.json().get("prefill_pending"):
            break
        await asyncio.sleep(1)

    _SCALAR_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT", "NOT_APPLICABLE"}
    _ARRAY_SENTINELS = {"NOT_ENOUGH_INFORMATION", "CONFLICT"}

    def _is_confirmable(q: dict) -> bool:
        """Mirror the backend's _has_confirmable_answer — only overwrite sentinel/null answers.

        Real AI answers with concrete confidence MUST NOT be overwritten: doing so
        changes them from the AI original, triggering Rule C (_changed_from_ai=True)
        which requires a comment before confirming, causing a 422 on /confirm.
        """
        ans = q.get("answer")
        if not ans or not str(ans).strip():
            return False
        s = str(ans).strip()
        if s in _SCALAR_SENTINELS:
            return False
        if s.startswith("["):
            try:
                items = [v for v in _json.loads(s) if isinstance(v, str)]
                return any(
                    v.strip() and v.strip() not in _ARRAY_SENTINELS for v in items
                )
            except (ValueError, TypeError):
                return False
        return True

    # Re-fetch state each pass to pick up gating changes (appliesWhen); bounded loop.
    for _ in range(10):
        state_r = await client.get(f"{base}/state")
        assert state_r.status_code == 200, state_r.text
        progressed = False
        for q in state_r.json().get("questions", []):
            if q.get("owner_confirmed"):
                continue
            qkey = q["question_key"]
            # Only overwrite sentinel/null answers — leave real AI answers alone.
            # Overwriting a real AI answer triggers Rule C (_changed_from_ai=True),
            # requiring a comment before confirming, causing a 422 on /confirm.
            if not _is_confirmable(q):
                answer = (
                    _json.dumps(["NOT_APPLICABLE"])
                    if qkey in _MULTISELECT_KEYS
                    else "NO"
                )
                ans_r = await client.post(
                    f"{base}/questions/{qkey}/answer",
                    json={"answer": answer},
                )
                # 422 = gated ("locked by a dependency condition"); skip.
                if ans_r.status_code == 422:
                    continue
                assert ans_r.status_code == 200, f"answer {qkey} failed: {ans_r.text}"
            confirm_r = await client.post(f"{base}/questions/{qkey}/confirm")
            assert confirm_r.status_code == 200, (
                f"confirm {qkey} failed: {confirm_r.status_code} {confirm_r.text[:300]}"
            )
            progressed = True
        if not progressed:
            break


async def co_confirm_all(co_client: httpx.AsyncClient, system_id: str) -> None:
    """CO confirms every question via PUT /co-answers before issuing.

    Sends all question keys as confirmed_keys. The /issue gate recomputes gated
    questions from the effective answers and excludes them, so over-confirming is
    harmless (mirrors the pattern in tests/integration/conftest.py).
    """
    state_r = await co_client.get(
        f"/api/registry/v1/systems/{system_id}/assessment/state"
    )
    assert state_r.status_code == 200, state_r.text
    all_keys = [q["question_key"] for q in state_r.json().get("questions", [])]
    r = await co_client.put(
        f"/api/registry/v1/systems/{system_id}/assessment/co-answers",
        json={"answers": {}, "confirmed_keys": all_keys},
    )
    assert r.status_code == 200, f"co-answers failed: {r.status_code} {r.text[:300]}"


async def drive_to_pending_review(
    system_id: str,
    owner_client: httpx.AsyncClient,
    compliance_username: str,
) -> dict:
    """Open the assessment, owner-confirm all questions, and submit to the CO —
    leaving the system in pending_review (locked). Returns the final state.

    The CO is recorded via the compliance 'New Assessment' assign path; here we
    set it directly through the workflow/assign utility (still live) so /submit
    assigns the right compliance officer, matching how creation records it.
    """
    # Record the CO (and owner as business assignee) while the system is a draft.
    assign = await owner_client.post(
        f"/api/registry/v1/systems/{system_id}/workflow/assign",
        json={
            "business_assignee_username": owner_client.e2e_username,
            "compliance_officer_username": compliance_username,
        },
    )
    assert assign.status_code == 200, (
        f"assign failed: {assign.status_code} {assign.text[:300]}"
    )

    state = await open_assessment(owner_client, system_id)
    await confirm_all(owner_client, system_id, state)

    r = await owner_client.post(
        f"/api/registry/v1/systems/{system_id}/assessment/submit",
        json={"note": "ready for review"},
    )
    assert r.status_code == 200, f"submit failed: {r.status_code} {r.text[:300]}"
    sys = (await owner_client.get(f"/api/registry/v1/systems/{system_id}")).json()
    assert sys["workflow_status"] == "pending_review", sys["workflow_status"]
    return r.json()
