"""Short-lived shared audit-session storage backed by Upstash Redis REST."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from typing import Any, Optional
from urllib.parse import urlparse

import httpx


_CHUNK_BYTES = 6 * 1024 * 1024
_REQUEST_TIMEOUT_SECONDS = 15.0


class SharedAuditSessionStore:
    """Store audit payloads as bounded, expiring chunks in a shared Redis database."""

    def __init__(
        self,
        *,
        url: str = "",
        token: str = "",
        ttl_seconds: int = 3600,
        max_size: int = 20,
        max_bytes: Optional[int] = None,
        key_prefix: str = "claimaudit:audit-sessions",
        http_transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        cleaned_url = (url or "").strip().rstrip("/")
        parsed_url = urlparse(cleaned_url) if cleaned_url else None
        self._url = (
            cleaned_url
            if parsed_url is not None
            and parsed_url.scheme == "https"
            and parsed_url.netloc
            and (token or "").strip()
            else ""
        )
        self._token = (token or "").strip() if self._url else ""
        self._ttl_seconds = max(1, int(ttl_seconds))
        self._max_size = max(1, int(max_size))
        self._max_bytes = max(1, int(max_bytes)) if max_bytes is not None else None
        self._prefix = key_prefix.strip().strip(":") or "claimaudit:audit-sessions"
        self._transport = http_transport

    @property
    def enabled(self) -> bool:
        return bool(self._url and self._token)

    def _manifest_key(self, audit_id: str) -> str:
        return f"{self._prefix}:{audit_id}:manifest"

    def _metadata_key(self, audit_id: str, index: int) -> str:
        return f"{self._prefix}:{audit_id}:metadata:{index}"

    def _pdf_key(self, audit_id: str, index: int) -> str:
        return f"{self._prefix}:{audit_id}:pdf:{index}"

    @property
    def _lru_key(self) -> str:
        return f"{self._prefix}:index:lru"

    @property
    def _sizes_key(self) -> str:
        return f"{self._prefix}:index:sizes"

    def _headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
        }

    async def _command(self, client: httpx.AsyncClient, *args: Any) -> Any:
        response = await client.post(
            self._url,
            headers=self._headers(),
            json=list(args),
        )
        response.raise_for_status()
        payload = response.json()
        if not isinstance(payload, dict) or "error" in payload:
            raise ValueError("Upstash Redis returned an invalid command response.")
        if "result" not in payload:
            raise ValueError("Upstash Redis response is missing its result.")
        return payload["result"]

    @staticmethod
    def _encode_chunks(data: bytes) -> list[str]:
        return [
            base64.b64encode(data[offset : offset + _CHUNK_BYTES]).decode("ascii")
            for offset in range(0, len(data), _CHUNK_BYTES)
        ] or [""]

    @staticmethod
    def _decode_chunks(chunks: list[str]) -> bytes:
        return b"".join(base64.b64decode(chunk, validate=True) for chunk in chunks)

    async def _set_chunks(
        self,
        client: httpx.AsyncClient,
        audit_id: str,
        *,
        kind: str,
        chunks: list[str],
        expires_at: int,
    ) -> None:
        key_for = self._metadata_key if kind == "metadata" else self._pdf_key
        for index, chunk in enumerate(chunks):
            await self._command(
                client,
                "SET",
                key_for(audit_id, index),
                chunk,
                "EXAT",
                expires_at,
            )

    async def _get_chunks(
        self,
        client: httpx.AsyncClient,
        audit_id: str,
        *,
        kind: str,
        count: int,
    ) -> list[str]:
        key_for = self._metadata_key if kind == "metadata" else self._pdf_key
        values = await asyncio.gather(
            *(
                self._command(client, "GET", key_for(audit_id, index))
                for index in range(count)
            )
        )
        if any(not isinstance(value, str) for value in values):
            raise ValueError(f"Audit session {kind} chunks are incomplete.")
        return values

    async def put(self, audit_id: str, metadata: bytes, pdf_bytes: bytes) -> None:
        if not self.enabled:
            return
        metadata_chunks = self._encode_chunks(metadata)
        pdf_chunks = self._encode_chunks(pdf_bytes)
        stored_bytes = sum(map(len, metadata_chunks)) + sum(map(len, pdf_chunks))
        created_at = time.time()
        expires_at = int(created_at) + self._ttl_seconds
        manifest = {
            "metadata_chunks": len(metadata_chunks),
            "pdf_chunks": len(pdf_chunks),
            "stored_bytes": stored_bytes,
            "created_at": created_at,
            "expires_at": expires_at,
        }

        try:
            async with httpx.AsyncClient(
                timeout=_REQUEST_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                await self._set_chunks(
                    client,
                    audit_id,
                    kind="pdf",
                    chunks=pdf_chunks,
                    expires_at=expires_at,
                )
                await self._set_chunks(
                    client,
                    audit_id,
                    kind="metadata",
                    chunks=metadata_chunks,
                    expires_at=expires_at,
                )
                await self._command(
                    client,
                    "SET",
                    self._manifest_key(audit_id),
                    json.dumps(manifest, separators=(",", ":")),
                    "EXAT",
                    expires_at,
                )
                await self._command(client, "ZADD", self._lru_key, time.time(), audit_id)
                await self._command(
                    client, "HSET", self._sizes_key, audit_id, stored_bytes
                )
                await self._trim(client, protected_id=audit_id)
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            raise SharedAuditSessionError("Could not save the audit session.") from exc

    async def update(self, audit_id: str, metadata: bytes, pdf_bytes: bytes) -> None:
        """Update session metadata while preserving the original session expiry."""
        if not self.enabled:
            return
        try:
            async with httpx.AsyncClient(
                timeout=_REQUEST_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                manifest = await self._get_manifest(client, audit_id)
                if manifest is None:
                    raise ValueError("Audit session has expired.")

                expires_at = int(manifest["expires_at"])
                if expires_at <= int(time.time()):
                    raise ValueError("Audit session has expired.")

                old_metadata_chunks = int(manifest["metadata_chunks"])
                metadata_chunks = self._encode_chunks(metadata)
                await self._set_chunks(
                    client,
                    audit_id,
                    kind="metadata",
                    chunks=metadata_chunks,
                    expires_at=expires_at,
                )
                manifest["metadata_chunks"] = len(metadata_chunks)
                manifest["stored_bytes"] = sum(map(len, metadata_chunks)) + sum(
                    len(chunk)
                    for chunk in self._encode_chunks(pdf_bytes)
                )
                await self._command(
                    client,
                    "SET",
                    self._manifest_key(audit_id),
                    json.dumps(manifest, separators=(",", ":")),
                    "EXAT",
                    expires_at,
                )
                for index in range(len(metadata_chunks), old_metadata_chunks):
                    await self._command(
                        client, "DEL", self._metadata_key(audit_id, index)
                    )
                await self._command(
                    client,
                    "HSET",
                    self._sizes_key,
                    audit_id,
                    manifest["stored_bytes"],
                )
                await self._command(
                    client, "ZADD", self._lru_key, time.time(), audit_id
                )
                await self._trim(client, protected_id=audit_id)
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            raise SharedAuditSessionError("Could not update the audit session.") from exc

    async def get(
        self, audit_id: str, *, include_pdf: bool = True
    ) -> Optional[tuple[bytes, Optional[bytes], float]]:
        if not self.enabled:
            return None
        try:
            async with httpx.AsyncClient(
                timeout=_REQUEST_TIMEOUT_SECONDS,
                transport=self._transport,
            ) as client:
                manifest = await self._get_manifest(client, audit_id)
                if manifest is None:
                    await self._remove_index_entries(client, [audit_id])
                    return None

                metadata_chunks = await self._get_chunks(
                    client,
                    audit_id,
                    kind="metadata",
                    count=int(manifest["metadata_chunks"]),
                )
                metadata = self._decode_chunks(metadata_chunks)
                pdf_bytes: Optional[bytes] = None
                if include_pdf:
                    pdf_chunks = await self._get_chunks(
                        client,
                        audit_id,
                        kind="pdf",
                        count=int(manifest["pdf_chunks"]),
                    )
                    pdf_bytes = self._decode_chunks(pdf_chunks)
                await self._command(client, "ZADD", self._lru_key, time.time(), audit_id)
                return metadata, pdf_bytes, float(manifest["created_at"])
        except (httpx.HTTPError, ValueError, TypeError, KeyError) as exc:
            raise SharedAuditSessionError("Could not load the audit session.") from exc

    async def _get_manifest(
        self, client: httpx.AsyncClient, audit_id: str
    ) -> Optional[dict[str, Any]]:
        raw = await self._command(client, "GET", self._manifest_key(audit_id))
        if raw is None:
            return None
        if not isinstance(raw, str):
            raise ValueError("Audit session manifest is malformed.")
        manifest = json.loads(raw)
        if not isinstance(manifest, dict):
            raise ValueError("Audit session manifest is malformed.")
        for field in (
            "metadata_chunks",
            "pdf_chunks",
            "stored_bytes",
            "created_at",
            "expires_at",
        ):
            if field not in manifest:
                raise ValueError("Audit session manifest is incomplete.")
        return manifest

    async def _trim(self, client: httpx.AsyncClient, *, protected_id: str) -> None:
        ids = await self._command(client, "ZRANGE", self._lru_key, 0, -1)
        sizes_raw = await self._command(client, "HGETALL", self._sizes_key)
        if not isinstance(ids, list):
            raise ValueError("Audit cache index is malformed.")
        sizes = self._parse_hash(sizes_raw)
        if not ids:
            return

        manifests = await self._command(
            client,
            "MGET",
            *(self._manifest_key(str(audit_id)) for audit_id in ids),
        )
        if not isinstance(manifests, list) or len(manifests) != len(ids):
            raise ValueError("Audit cache index manifest response is malformed.")

        active: list[tuple[str, int, dict[str, Any]]] = []
        stale: list[str] = []
        for audit_id_value, raw_manifest in zip(ids, manifests):
            audit_id = str(audit_id_value)
            if raw_manifest is None:
                stale.append(audit_id)
                continue
            if not isinstance(raw_manifest, str):
                raise ValueError("Audit cache index manifest is malformed.")
            manifest = json.loads(raw_manifest)
            size = max(0, int(sizes.get(audit_id, manifest.get("stored_bytes", 0))))
            active.append((audit_id, size, manifest))

        await self._remove_index_entries(client, stale)
        total_bytes = sum(item[1] for item in active)
        while len(active) > 1 and (
            len(active) > self._max_size
            or (self._max_bytes is not None and total_bytes > self._max_bytes)
        ):
            audit_id, size, manifest = active.pop(0)
            await self._delete_session(client, audit_id, manifest)
            total_bytes -= size

        if protected_id not in {item[0] for item in active}:
            raise ValueError("Audit cache capacity evicted the newly saved session.")

    @staticmethod
    def _parse_hash(raw: Any) -> dict[str, str]:
        if isinstance(raw, dict):
            return {str(key): str(value) for key, value in raw.items()}
        if isinstance(raw, list) and len(raw) % 2 == 0:
            return {
                str(raw[index]): str(raw[index + 1])
                for index in range(0, len(raw), 2)
            }
        return {}

    async def _remove_index_entries(
        self, client: httpx.AsyncClient, audit_ids: list[str]
    ) -> None:
        for audit_id in audit_ids:
            await self._command(client, "ZREM", self._lru_key, audit_id)
            await self._command(client, "HDEL", self._sizes_key, audit_id)

    async def _delete_session(
        self,
        client: httpx.AsyncClient,
        audit_id: str,
        manifest: dict[str, Any],
    ) -> None:
        keys = [self._manifest_key(audit_id)]
        keys.extend(
            self._metadata_key(audit_id, index)
            for index in range(int(manifest.get("metadata_chunks", 0)))
        )
        keys.extend(
            self._pdf_key(audit_id, index)
            for index in range(int(manifest.get("pdf_chunks", 0)))
        )
        await self._command(client, "DEL", *keys)
        await self._remove_index_entries(client, [audit_id])


class SharedAuditSessionError(RuntimeError):
    """A shared audit-session operation failed."""
