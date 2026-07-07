"""Thin async wrapper over aioboto3 / S3 — MinIO-compatible."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

import aioboto3
from botocore.config import Config as BotoConfig


@dataclass
class StoredObject:
    storage_key: str
    size_bytes: int
    checksum_sha256: str
    content_type: str
    public_url: str | None


class S3Storage:
    """Thin async wrapper over aioboto3 / S3 — MinIO-compatible."""

    def __init__(
        self,
        *,
        endpoint_url: str,
        access_key: str,
        secret_key: str,
        bucket: str,
        region: str = "us-east-1",
        public_base_url: str | None = None,
        force_path_style: bool = True,
        supports_object_acl: bool = False,
    ) -> None:
        self._endpoint = endpoint_url.rstrip("/") if endpoint_url else None
        self._access_key = access_key
        self._secret_key = secret_key
        self._bucket = bucket
        self._region = region
        self._public_base = (
            public_base_url.rstrip("/")
            if public_base_url is not None
            else (f"{self._endpoint}/{bucket}" if self._endpoint else "")
        )
        self._supports_object_acl = supports_object_acl
        self._config = BotoConfig(
            signature_version="s3v4",
            s3={"addressing_style": "path" if force_path_style else "auto"},
        )
        self._session = aioboto3.Session()

    @property
    def bucket(self) -> str:
        return self._bucket

    def _client(self):
        return self._session.client(
            "s3",
            endpoint_url=self._endpoint,
            aws_access_key_id=self._access_key,
            aws_secret_access_key=self._secret_key,
            region_name=self._region,
            config=self._config,
        )

    async def ensure_bucket(self) -> None:
        async with self._client() as s3:
            try:
                await s3.head_bucket(Bucket=self._bucket)
            except Exception:
                await s3.create_bucket(Bucket=self._bucket)

    async def upload(
        self,
        *,
        storage_key: str,
        data: bytes,
        content_type: str,
        public: bool,
    ) -> StoredObject:
        digest = hashlib.sha256(data).hexdigest()
        extra: dict[str, str] = {"ContentType": content_type}
        if public and self._supports_object_acl:
            extra["ACL"] = "public-read"
        async with self._client() as s3:
            await s3.put_object(
                Bucket=self._bucket,
                Key=storage_key,
                Body=data,
                **extra,
            )
        public_url = (
            f"{self._public_base}/{storage_key}" if (public and self._public_base) else None
        )
        return StoredObject(
            storage_key=storage_key,
            size_bytes=len(data),
            checksum_sha256=digest,
            content_type=content_type,
            public_url=public_url,
        )

    async def download(self, storage_key: str) -> bytes:
        """Fetch an object's bytes. Used to render hosted documents server-side."""
        async with self._client() as s3:
            response = await s3.get_object(Bucket=self._bucket, Key=storage_key)
            async with response["Body"] as stream:
                return await stream.read()

    async def delete(self, storage_key: str) -> None:
        async with self._client() as s3:
            await s3.delete_object(Bucket=self._bucket, Key=storage_key)

    async def presign_get(self, storage_key: str, expires_in: int = 3600) -> str:
        async with self._client() as s3:
            return await s3.generate_presigned_url(
                "get_object",
                Params={"Bucket": self._bucket, "Key": storage_key},
                ExpiresIn=expires_in,
            )
