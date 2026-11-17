"""S3 client for SeaweedFS.

boto3 is blocking: every call made from async code goes through `asyncio.to_thread` so the
event loop (and the live stream) never waits on storage.
"""

import asyncio
import time
from collections.abc import Iterator

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError


class ObjectNotFoundError(KeyError):
    """The requested object key does not exist in the bucket."""


class S3Storage:
    def __init__(self, endpoint: str, access_key: str, secret_key: str, bucket: str) -> None:
        self.bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name="us-east-1",  # SeaweedFS ignores the region but boto3 needs one
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=2,
                read_timeout=5,
                retries={"max_attempts": 1},
            ),
        )

    # The three methods below are blocking: call them from a worker thread
    # (`asyncio.to_thread`), never directly on the event loop.

    def put_bytes(self, key: str, data: bytes, content_type: str) -> None:
        """Write one object. Rule 3: the ONLY caller is `FramePipeline._store`, which receives
        already-blurred images (enforced by tests/processing/test_faces.py)."""
        self._client.put_object(Bucket=self.bucket, Key=key, Body=data, ContentType=content_type)

    def open_stream(self, key: str) -> tuple[Iterator[bytes], int]:
        """Open an object for streaming: (chunk iterator, size). Raises ObjectNotFoundError."""
        try:
            obj = self._client.get_object(Bucket=self.bucket, Key=key)
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise ObjectNotFoundError(key) from exc
            raise
        return obj["Body"].iter_chunks(64 * 1024), int(obj["ContentLength"])

    def get_bytes(self, key: str) -> bytes:
        """Read a whole (small) object, e.g. a stored blurred frame for the vision model.
        Raises ObjectNotFoundError."""
        chunks, _ = self.open_stream(key)
        return b"".join(chunks)

    def delete_keys(self, keys: list[str]) -> None:
        """Delete objects; a key that is already gone is not an error (idempotent)."""
        for key in keys:
            self._client.delete_object(Bucket=self.bucket, Key=key)

    async def ping(self) -> float:
        """HEAD the bucket; return latency in ms. Raises if unreachable or missing."""
        start = time.perf_counter()
        await asyncio.to_thread(self._client.head_bucket, Bucket=self.bucket)
        return (time.perf_counter() - start) * 1000
