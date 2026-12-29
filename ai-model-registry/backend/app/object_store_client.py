"""object store client for full-manual registration supporting documents.

The `minio` SDK is synchronous; all blocking calls are wrapped in
``asyncio.to_thread`` so they can be awaited from async request handlers without
blocking the event loop. Credentials are read from the environment (fail-fast).

Unlike the compliance evidence store, registration documents live in a single
shared ``registration-docs`` bucket (not tenant-isolated) — system IDs are
globally unique (``SYS-XXXXXXXX``), so the ``{system_id}/{filename}`` key layout
has no cross-system collision risk.
"""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
from datetime import timedelta
from typing import Any

from ai_trust_logging import get_logger
from minio import Minio
from minio.error import S3Error

logger = get_logger(__name__)

BUCKET = "registration-docs"

_client: Minio | None = None
_presign_client: Minio | None = None


def _get_client() -> Minio:
    global _client
    if _client is None:
        _client = Minio(
            os.environ["OBJECT_STORE_ENDPOINT"],
            access_key=os.environ["OBJECT_STORE_ROOT_USER"],
            secret_key=os.environ["OBJECT_STORE_ROOT_PASSWORD"],
            secure=os.environ["OBJECT_STORE_SECURE"].lower() == "true",
        )
    return _client


def _get_presign_client() -> Minio:
    global _presign_client
    if _presign_client is None:
        # Explicit region avoids a GetBucketLocation network call at presign time —
        # the public endpoint is not reachable from inside the container, and
        # presigning must stay a purely local signing operation.
        # OBJECT_STORE_PUBLIC_SECURE controls the presigned-URL scheme (http vs https).
        # It must be True on Gardener (Traefik terminates TLS; an http:// presigned URL
        # gets redirected and the HMAC signature breaks). Falls back to OBJECT_STORE_SECURE
        # so local dev (.env: both false) needs no change.
        public_secure = (
            os.environ.get(
                "OBJECT_STORE_PUBLIC_SECURE",
                os.environ["OBJECT_STORE_SECURE"],
            ).lower()
            == "true"
        )
        _presign_client = Minio(
            os.environ["OBJECT_STORE_PUBLIC_ENDPOINT"],
            access_key=os.environ["OBJECT_STORE_ROOT_USER"],
            secret_key=os.environ["OBJECT_STORE_ROOT_PASSWORD"],
            secure=public_secure,
            region=os.environ["OBJECT_STORE_REGION"],
        )
    return _presign_client


def _ensure_bucket_sync() -> None:
    client = _get_client()
    if not client.bucket_exists(BUCKET):
        client.make_bucket(BUCKET)
        logger.info("object_store.bucket_created", extra={"bucket": BUCKET})


async def ensure_bucket() -> None:
    """Create the registration-docs bucket if it does not already exist (idempotent)."""
    await asyncio.to_thread(_ensure_bucket_sync)


def object_key(system_id: str, filename: str) -> str:
    """Deterministic, path-traversal-safe object key: ``{system_id}/{filename}``."""
    base = os.path.basename(filename.replace("\\", "/"))
    # Cap the sanitized name: S3/object store enforce a 1024-byte key limit, and an arbitrarily
    # long name passes the [\w.\-] filter untouched (would 500 on put_object).
    safe_name = re.sub(r"[^\w.\-]", "_", base).strip(".")[:200] or "file"
    return f"{system_id}/{safe_name}"


def _upload_sync(key: str, data: bytes, content_type: str) -> None:
    _get_client().put_object(
        BUCKET,
        key,
        io.BytesIO(data),
        length=len(data),
        content_type=content_type or "application/octet-stream",
    )


async def upload_file(
    system_id: str, filename: str, data: bytes, content_type: str
) -> str:
    """Upload document bytes to the registration-docs bucket. Returns the stored object key."""
    key = object_key(system_id, filename)
    await asyncio.to_thread(_upload_sync, key, data, content_type)
    logger.info(
        "object_store.file_uploaded",
        extra={"bucket": BUCKET, "key": key, "size": len(data)},
    )
    return key


def _put_json_sync(key: str, data: bytes) -> None:
    _get_client().put_object(
        BUCKET,
        key,
        io.BytesIO(data),
        length=len(data),
        content_type="application/json",
    )


async def put_json(key: str, obj: Any) -> None:
    """Serialise ``obj`` as UTF-8 JSON and store it under ``key`` (creating the bucket if needed).

    Used by the LLM pipelines for their versioned result files; each run uses a
    new key so nothing is ever overwritten.
    """
    data = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    await ensure_bucket()
    await asyncio.to_thread(_put_json_sync, key, data)
    logger.info("object_store.json_stored", extra={"key": key, "size": len(data)})


def _get_json_sync(key: str) -> bytes:
    response = _get_client().get_object(BUCKET, key)
    try:
        return response.read()
    finally:
        response.close()
        response.release_conn()


async def get_json(key: str) -> Any:
    """Read and parse the JSON object stored under ``key``.

    Raises ``KeyError`` when the object does not exist (callers map that to 404),
    instead of leaking the object store SDK's ``S3Error``.
    """
    try:
        raw = await asyncio.to_thread(_get_json_sync, key)
    except S3Error as exc:
        if exc.code in ("NoSuchKey", "NoSuchBucket"):
            raise KeyError(f"Object '{key}' not found") from exc
        raise
    return json.loads(raw)


def _presigned_sync(key: str, expires: timedelta) -> str:
    return _get_presign_client().presigned_get_object(BUCKET, key, expires=expires)


async def get_presigned_url(key: str, expires_hours: int = 1) -> str:
    """Return a presigned GET URL for the object in the registration-docs bucket."""
    return await asyncio.to_thread(_presigned_sync, key, timedelta(hours=expires_hours))


def _delete_sync(key: str) -> None:
    _get_client().remove_object(BUCKET, key)


async def delete_file(key: str) -> None:
    """Delete an object from the registration-docs bucket. Best-effort — errors logged, not raised."""
    try:
        await asyncio.to_thread(_delete_sync, key)
        logger.info("object_store.file_deleted", extra={"key": key})
    except Exception as e:  # noqa: BLE001 — deletion is best-effort
        logger.warning(
            "object_store.file_delete_failed", extra={"key": key, "error": str(e)}
        )


def _list_latest_classification_sync(system_id: str, config_id: str) -> Any:
    # writer stores under the config id's basename (classification_pipeline.config_id_short);
    # mirror that here so a nested config id ("risk_classification/foo") still matches.
    config_id = os.path.basename(config_id)
    prefix = f"classification-results/{system_id}/{config_id}/"
    objects = list(_get_client().list_objects(BUCKET, prefix=prefix))
    if not objects:
        return None
    # ISO timestamp suffix sorts lexicographically — max object_name == newest run.
    latest = max(objects, key=lambda o: o.object_name)
    return json.loads(_get_json_sync(latest.object_name))


async def list_latest_classification(system_id: str, config_id: str) -> Any:
    """Return the parsed JSON of the most recent classification run for this system+config.

    Returns ``None`` when no run exists yet (caller maps to 404).
    """
    try:
        return await asyncio.to_thread(
            _list_latest_classification_sync, system_id, config_id
        )
    except S3Error as exc:
        if exc.code in ("NoSuchKey", "NoSuchBucket"):
            return None
        raise
