"""OpenFGA Read is paginated (server default 50) — the role/permission readers
must follow continuation tokens instead of silently truncating at page one."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from unittest.mock import patch

from ai_trust_authorization import openfga_client


def _page(users: list[str], token: str) -> SimpleNamespace:
    return SimpleNamespace(
        tuples=[SimpleNamespace(key=SimpleNamespace(user=u)) for u in users],
        continuation_token=token,
    )


class _FakeClient:
    """Serves the given pages in order and records each call's options."""

    def __init__(self, pages: list[SimpleNamespace]):
        self._pages = list(pages)
        self.calls: list[tuple[object, dict]] = []

    async def __aenter__(self) -> "_FakeClient":
        return self

    async def __aexit__(self, *exc) -> None:
        return None

    async def read(self, body, options=None):
        self.calls.append((body, options or {}))
        return self._pages.pop(0)


def test_read_role_members_follows_continuation_tokens():
    fake = _FakeClient(
        [
            _page(["user:alice", "user:bob"], "tok-2"),
            _page(["user:carol"], "tok-3"),
            _page([], ""),
        ]
    )
    with patch.object(openfga_client, "get_client", return_value=fake):
        members = asyncio.run(openfga_client.read_role_members("role:auditor"))

    assert members == ["user:alice", "user:bob", "user:carol"]
    assert [opts for _, opts in fake.calls] == [
        {},
        {"continuation_token": "tok-2"},
        {"continuation_token": "tok-3"},
    ]
    body = fake.calls[0][0]
    assert (body.relation, body.object) == ("member", "role:auditor")


def test_read_permission_subjects_single_page_stops_without_token():
    fake = _FakeClient([_page(["role:ai_engineer#member"], None)])
    with patch.object(openfga_client, "get_client", return_value=fake):
        subjects = asyncio.run(
            openfga_client.read_permission_subjects(
                "can_write_systems", "platform:global"
            )
        )

    assert subjects == ["role:ai_engineer#member"]
    assert len(fake.calls) == 1
    body = fake.calls[0][0]
    assert (body.relation, body.object) == ("can_write_systems", "platform:global")


def test_read_tuples_without_relation_reads_whole_object_across_pages():
    """read_tuples(obj) — no relation filter — is what custom_roles uses to read
    every role→permission tuple on platform:global."""
    fake = _FakeClient(
        [_page(["role:a#member"], "tok-2"), _page(["role:b#member"], "")]
    )
    with patch.object(openfga_client, "get_client", return_value=fake):
        keys = asyncio.run(openfga_client.read_tuples("platform:global"))

    assert [k.user for k in keys] == ["role:a#member", "role:b#member"]
    body = fake.calls[0][0]
    assert (body.relation, body.object) == (None, "platform:global")
