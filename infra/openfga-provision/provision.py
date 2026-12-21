#!/usr/bin/env python3
"""OpenFGA provisioning script.

Runs once after OpenFGA is healthy. Idempotent — safe to re-run.

Steps:
  1. Find (or create) the store named "ai-trust".
  2. Write the authorization model (flat RBAC against platform:global).
  3. Reconcile role→permission tuples for all built-in roles (add missing,
     prune stale) so the store matches ROLE_PERMISSIONS on every run.
  4. If INITIAL_ADMIN_USER is set, assign it the platform_administrator role.
  5. Write the store ID to /config/store_id on the shared volume so backends
     can read it on startup.

Required env vars:
  OPENFGA_URL            internal URL e.g. http://openfga:8080

Optional env vars:
  OPENFGA_STORE_NAME     store name (default "ai-trust")
  OPENFGA_STORE_ID_FILE  path to write store ID (default /config/store_id)
  INITIAL_ADMIN_USER     username to seed as platform_administrator
"""

import asyncio
import json
import os
import sys

from openfga_sdk import ClientConfiguration, OpenFgaClient
from openfga_sdk.client.models import ClientTuple, ClientWriteRequest
from openfga_sdk.models.create_store_request import CreateStoreRequest
from openfga_sdk.models.write_authorization_model_request import (
    WriteAuthorizationModelRequest,
)

from ai_trust_authorization.constants import (
    PLATFORM_OBJECT,
    RELATION_BY_PERMISSION,
    ROLE_PERMISSIONS,
)

OPENFGA_URL = os.environ["OPENFGA_URL"]
STORE_NAME = os.environ.get("OPENFGA_STORE_NAME", "ai-trust")
STORE_ID_FILE = os.environ.get("OPENFGA_STORE_ID_FILE", "/config/store_id")
INITIAL_ADMIN_USER = os.environ.get("INITIAL_ADMIN_USER", "").strip()

DEV_USER_ROLES = [
    ("dev-owner", "business_owner"),
    ("dev-engineer", "ai_engineer"),
    ("dev-compliance", "ai_compliance_officer"),
]

# Non-human service principals seeded in every environment (not gated behind
# SEED_DEV_USERS). The registry's external read API (/v1/external/*) forwards
# this principal as the downstream username when it calls document-indexing
# retrieval on behalf of an off-platform caller; `auditor` is the least-privileged
# read-only role that grants the required systems:read. The username is derived
# from EXTERNAL_API_SERVICE_PRINCIPAL so a configured override is actually seeded
# (the registry forwards the same env var).
SERVICE_PRINCIPAL_ROLES = [
    (os.environ.get("EXTERNAL_API_SERVICE_PRINCIPAL", "svc-external-api"), "auditor"),
    # Assessment-prefill worker: needs systems:read to retrieve indexed documents
    # during the questionnaire/classification pipeline run.
    (
        os.environ.get("PREFILL_WORKER_SERVICE_PRINCIPAL", "svc-prefill-worker"),
        "ai_engineer",
    ),
]

# platform:global split into (type, id) for tuple objects.
PLATFORM_TYPE, PLATFORM_ID = PLATFORM_OBJECT.split(":", 1)


def build_model() -> dict:
    """Build the authorization model JSON from the shared permission constants.

    Every relation on `platform` is directly assignable to `role#member`, so a
    user gains a permission by being a member of a role that has that relation.
    """
    platform_relations = {}
    platform_metadata = {}
    for relation in RELATION_BY_PERMISSION.values():
        platform_relations[relation] = {"this": {}}
        platform_metadata[relation] = {
            "directly_related_user_types": [{"type": "role", "relation": "member"}]
        }

    return {
        "schema_version": "1.1",
        "type_definitions": [
            {"type": "user", "relations": {}},
            {
                "type": "role",
                "relations": {"member": {"this": {}}},
                "metadata": {
                    "relations": {
                        "member": {"directly_related_user_types": [{"type": "user"}]}
                    }
                },
            },
            {
                "type": PLATFORM_TYPE,
                "relations": platform_relations,
                "metadata": {"relations": platform_metadata},
            },
        ],
    }


async def find_or_create_store(client: OpenFgaClient) -> str:
    """Return the ID of the store named STORE_NAME, creating it if absent."""
    response = await client.list_stores()
    for store in response.stores or []:
        if store.name == STORE_NAME:
            print(f"Store '{STORE_NAME}' already exists: {store.id}")
            return store.id

    print(f"Creating store '{STORE_NAME}'...")
    created = await client.create_store(CreateStoreRequest(name=STORE_NAME))
    print(f"Created store: {created.id}")
    return created.id


def _canonical_model(model: dict) -> str:
    """Return a canonical JSON string for comparing two authorization models.

    Drops the server-assigned ``id`` and any null / empty fields so a freshly
    built model compares equal to the stored one when they are semantically
    identical. Stripping is symmetric (applied to both sides), so it only ever
    hides differences that are equally absent on both — a real change (e.g. a
    new relation for a new permission) always survives normalization.
    """

    def strip(value):
        if isinstance(value, dict):
            return {
                k: strip(v)
                for k, v in value.items()
                if k != "id" and v not in (None, {}, [])
            }
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    return json.dumps(strip(model), sort_keys=True)


async def write_model_if_needed(client: OpenFgaClient) -> None:
    """Write the authorization model only when it differs from the latest stored one.

    OpenFGA models are append-only versioned — every write creates a new
    version that is never garbage-collected. Writing unconditionally on every
    startup (deploy, crash, scaling) would accumulate identical versions and
    slowly bloat OpenFGA's database. We therefore compare the freshly built
    model against the latest stored version and write only on a real change
    (e.g. a permission was added to constants.py). New relations still take
    effect on restart without a volume wipe; an unchanged restart is a no-op.
    """
    built = build_model()
    existing = await client.read_authorization_models()
    models = existing.authorization_models or []
    if models and _canonical_model(models[0].to_dict()) == _canonical_model(built):
        print("Authorization model unchanged, skipping write.")
        return
    await write_model(client)


async def write_model(client: OpenFgaClient) -> None:
    model = build_model()
    request = WriteAuthorizationModelRequest(
        schema_version=model["schema_version"],
        type_definitions=model["type_definitions"],
    )
    response = await client.write_authorization_model(request)
    print(f"Wrote authorization model: {response.authorization_model_id}")


async def seed_role_tuples(client: OpenFgaClient) -> None:
    """Reconcile role→permission tuples for all built-in roles to match constants.

    Declarative: on every run the store is converged to ``ROLE_PERMISSIONS`` — the
    desired tuples are written (idempotent add) AND any permission a built-in role
    no longer holds is deleted. Without the prune step a *removal* in constants.py
    (e.g. dropping ``systems:approve`` from ``business_owner`` for separation of
    duties) would never take effect on an already-provisioned store, since OpenFGA
    writes only add. Scoped strictly to built-in role→permission tuples on
    ``platform:global`` — user→role memberships, custom roles, admin assignments,
    and service principals are never touched.

    OpenFGA's write/delete is not on-conflict-safe: writing an existing tuple or
    deleting a missing one errors. We apply each tuple individually and ignore the
    'already exists' / 'tuple does not exist' errors so the script stays idempotent.
    """
    all_relations = set(RELATION_BY_PERMISSION.values())
    writes: list[ClientTuple] = []
    deletes: list[ClientTuple] = []
    for role, permissions in ROLE_PERMISSIONS.items():
        desired = {RELATION_BY_PERMISSION[p] for p in permissions}
        for relation in desired:
            writes.append(
                ClientTuple(
                    user=f"role:{role}#member",
                    relation=relation,
                    object=PLATFORM_OBJECT,
                )
            )
        # Prune any permission this role no longer holds (stale from a prior model).
        for relation in all_relations - desired:
            deletes.append(
                ClientTuple(
                    user=f"role:{role}#member",
                    relation=relation,
                    object=PLATFORM_OBJECT,
                )
            )
    await _write_tuples_idempotent(client, writes, label="role permission")
    await _delete_tuples_idempotent(client, deletes, label="stale role permission")


async def seed_admin_users(client: OpenFgaClient) -> None:
    """Assign platform_administrator membership to the bootstrap admin user."""
    if not INITIAL_ADMIN_USER:
        print("No bootstrap admin user to seed (INITIAL_ADMIN_USER not set).")
        return

    tuples = [
        ClientTuple(
            user=f"user:{INITIAL_ADMIN_USER}",
            relation="member",
            object="role:platform_administrator",
        )
    ]
    await _write_tuples_idempotent(client, tuples, label="admin assignment")
    print(f"Seeded platform_administrator for: {INITIAL_ADMIN_USER}")


async def ensure_dev_users(client: OpenFgaClient) -> None:
    if os.environ.get("SEED_DEV_USERS", "").lower() != "true":
        return
    tuples = [
        ClientTuple(user=f"user:{username}", relation="member", object=f"role:{role}")
        for username, role in DEV_USER_ROLES
    ]
    await _write_tuples_idempotent(client, tuples, label="dev user assignment")


async def seed_service_principals(client: OpenFgaClient) -> None:
    """Seed non-human service principals (every environment, always on).

    Unlike dev users, these are required in prod too — the external-api gateway
    forwards `svc-external-api` on every downstream call, so the principal must
    hold its role before the first request.
    """
    tuples = [
        ClientTuple(user=f"user:{username}", relation="member", object=f"role:{role}")
        for username, role in SERVICE_PRINCIPAL_ROLES
    ]
    await _write_tuples_idempotent(client, tuples, label="service principal assignment")


async def _write_tuples_idempotent(
    client: OpenFgaClient, tuples: list[ClientTuple], label: str
) -> None:
    written = 0
    for t in tuples:
        try:
            await client.write(ClientWriteRequest(writes=[t]))
            written += 1
        except Exception as e:
            # OpenFGA returns 400 write_failed_due_to_invalid_input when the
            # tuple already exists. Treat as idempotent success.
            if "already exists" in str(e) or "write_failed" in str(e):
                continue
            raise
    print(f"Wrote {written} new {label} tuple(s) ({len(tuples)} total).")


async def _delete_tuples_idempotent(
    client: OpenFgaClient, tuples: list[ClientTuple], label: str
) -> None:
    deleted = 0
    for t in tuples:
        try:
            await client.write(ClientWriteRequest(deletes=[t]))
            deleted += 1
        except Exception as e:
            # OpenFGA returns 400 write_failed_due_to_invalid_input when the tuple
            # to delete does not exist. Treat as idempotent success (already pruned).
            msg = str(e)
            if (
                "write_failed" in msg
                or "does not exist" in msg
                or "not found" in msg
                or "cannot delete" in msg
            ):
                continue
            raise
    print(f"Deleted {deleted} stale {label} tuple(s) ({len(tuples)} candidate(s)).")


def write_store_id_file(store_id: str) -> None:
    os.makedirs(os.path.dirname(STORE_ID_FILE), exist_ok=True)
    with open(STORE_ID_FILE, "w", encoding="utf-8") as f:
        f.write(store_id)
    print(f"Wrote store ID to {STORE_ID_FILE}")


async def main() -> None:
    # First connect without a store to list/create it.
    config = ClientConfiguration(api_url=OPENFGA_URL)
    async with OpenFgaClient(config) as client:
        store_id = await find_or_create_store(client)
        client.set_store_id(store_id)

        await write_model_if_needed(client)
        await seed_role_tuples(client)
        await seed_admin_users(client)
        await ensure_dev_users(client)
        await seed_service_principals(client)

    write_store_id_file(store_id)
    print("OpenFGA provisioning complete.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as e:
        print(f"ERROR: {e}", file=sys.stderr)
        sys.exit(1)
