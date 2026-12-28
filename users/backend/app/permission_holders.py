"""Resolve which users hold a permission — never by role name (#387).

The OpenFGA model grants every `platform:global` relation to `role#member`
usersets, so "holders of permission X" = members of every role (built-in or
custom) that carries the X tuple. This mirrors what `check()` evaluates, so the
answer stays correct when an admin creates a custom role or changes a built-in
role's permissions.
"""

from __future__ import annotations

import asyncio

from ai_trust_authorization import openfga_client
from ai_trust_authorization.constants import PLATFORM_OBJECT, RELATION_BY_PERMISSION


async def users_with_permission(permission: str) -> set[str]:
    """Usernames (without the `user:` prefix) that hold `permission`."""
    relation = RELATION_BY_PERMISSION[permission]
    subjects = await openfga_client.read_permission_subjects(relation, PLATFORM_OBJECT)

    holders: set[str] = set()
    role_objects: list[str] = []
    for subject in subjects:
        if subject.startswith("user:"):
            holders.add(subject.removeprefix("user:"))
        elif subject.startswith("role:") and subject.endswith("#member"):
            role_objects.append(subject.removesuffix("#member"))

    member_lists = await asyncio.gather(
        *[openfga_client.read_role_members(r) for r in role_objects]
    )
    for members in member_lists:
        holders.update(
            m.removeprefix("user:") for m in members if m.startswith("user:")
        )
    return holders


async def permissions_by_user(permissions: list[str]) -> dict[str, set[str]]:
    """Map every role member to which of `permissions` their roles grant.

    Only the requested permissions are resolved — callers ask for exactly what
    they decide on, so nothing else leaks. One read per requested permission plus
    one per distinct role — independent of the number of users.
    """
    relation_to_perm = {RELATION_BY_PERMISSION[p]: p for p in permissions}
    subject_lists = await asyncio.gather(
        *[
            openfga_client.read_permission_subjects(rel, PLATFORM_OBJECT)
            for rel in relation_to_perm
        ]
    )

    perms_by_role: dict[str, set[str]] = {}
    direct: dict[str, set[str]] = {}
    for rel, subjects in zip(relation_to_perm, subject_lists):
        perm = relation_to_perm[rel]
        for subject in subjects:
            if subject.startswith("role:") and subject.endswith("#member"):
                perms_by_role.setdefault(subject.removesuffix("#member"), set()).add(
                    perm
                )
            elif subject.startswith("user:"):
                direct.setdefault(subject.removeprefix("user:"), set()).add(perm)

    roles = list(perms_by_role)
    member_lists = await asyncio.gather(
        *[openfga_client.read_role_members(r) for r in roles]
    )
    result = direct
    for role, members in zip(roles, member_lists):
        for m in members:
            if m.startswith("user:"):
                result.setdefault(m.removeprefix("user:"), set()).update(
                    perms_by_role[role]
                )
    return result
