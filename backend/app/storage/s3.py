"""S3 client for SeaweedFS.

boto3 is blocking: every call made from async code goes through `asyncio.to_thread` so the
event loop (and the live stream) never waits on storage.
"""

import asyncio
import time

import boto3
from botocore.config import Config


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

    async def ping(self) -> float:
        """HEAD the bucket; return latency in ms. Raises if unreachable or missing."""
        start = time.perf_counter()
        await asyncio.to_thread(self._client.head_bucket, Bucket=self.bucket)
        return (time.perf_counter() - start) * 1000
