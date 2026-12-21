"""S3 backend of the blob storage (MPA_BLOB_BACKEND=s3).

An S3-compatible object store (rustfs in the deploy), key = relpath. boto3 is
imported lazily in the constructor -- local development (local backend) does
not pull in this dependency.
"""
from __future__ import annotations

from typing import BinaryIO, Iterable, Iterator

from .base import BlobStore, _norm


class S3BlobStore(BlobStore):
    """S3-compatible backend (rustfs). boto3 is imported lazily."""

    def __init__(self, endpoint: str, bucket: str, access_key: str,
                 secret_key: str, region: str):
        import boto3  # lazy: needed only in the s3 path
        from botocore.config import Config

        self.bucket = bucket
        # Path-style addressing: rustfs & co. do not serve virtual-host buckets
        # (bucket.endpoint) reliably.
        self._s3 = boto3.client(
            "s3", endpoint_url=endpoint, region_name=region,
            aws_access_key_id=access_key, aws_secret_access_key=secret_key,
            config=Config(s3={"addressing_style": "path"},
                          signature_version="s3v4"))
        self._ensure_bucket()

    def _ensure_bucket(self) -> None:
        from botocore.exceptions import ClientError
        try:
            self._s3.head_bucket(Bucket=self.bucket)
        except ClientError:
            try:
                self._s3.create_bucket(Bucket=self.bucket)
            except ClientError:
                pass  # concurrent creation / already exists

    def read(self, key: str) -> bytes:
        obj = self._s3.get_object(Bucket=self.bucket, Key=_norm(key))
        return obj["Body"].read()

    def put(self, key: str, data: bytes) -> None:
        self._s3.put_object(Bucket=self.bucket, Key=_norm(key), Body=data)

    def put_file(self, key: str, handle: BinaryIO) -> None:
        """A multipart upload in parts, never the whole object in memory."""
        self._s3.upload_fileobj(handle, self.bucket, _norm(key))

    def exists(self, key: str) -> bool:
        from botocore.exceptions import ClientError
        try:
            self._s3.head_object(Bucket=self.bucket, Key=_norm(key))
            return True
        except ClientError:
            return False

    def iter_keys(self, prefix: str = "") -> Iterable[str]:
        paginator = self._s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=_norm(prefix)):
            for obj in page.get("Contents", []):
                yield obj["Key"]

    def iter_sizes(self, prefix: str = "") -> Iterator[tuple[str, int]]:
        """Sizes off the listing itself: one LIST per thousand objects
        instead of a HEAD per key."""
        paginator = self._s3.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=_norm(prefix)):
            for obj in page.get("Contents", []):
                yield obj["Key"], int(obj.get("Size") or 0)

    def delete(self, key: str) -> None:
        self._s3.delete_object(Bucket=self.bucket, Key=_norm(key))

    def size(self, key: str) -> int | None:
        from botocore.exceptions import ClientError
        try:
            head = self._s3.head_object(Bucket=self.bucket, Key=_norm(key))
        except ClientError:
            return None
        return int(head["ContentLength"])

    def head(self, key: str) -> dict | None:
        """Size and revision from HEAD — no transfer at all.

        The ETag is content-derived for objects this tool writes: everything
        goes through put_object in one piece, so it is the MD5 of the content.
        (A multipart upload would make it a hash of part hashes — still stable
        per content, which is all the comparison needs.)"""
        from botocore.exceptions import ClientError
        try:
            head = self._s3.head_object(Bucket=self.bucket, Key=_norm(key))
        except ClientError:
            return None
        return {"size": int(head["ContentLength"]),
                "revision": (head.get("ETag") or "").strip('"') or None}

    def stream(self, key: str, chunk: int = 1 << 20) -> Iterator[bytes]:
        obj = self._s3.get_object(Bucket=self.bucket, Key=_norm(key))
        body = obj["Body"]
        try:
            yield from body.iter_chunks(chunk_size=chunk)
        finally:
            body.close()

    def stream_range(self, key: str, start: int, length: int,
                     chunk: int = 1 << 20) -> Iterator[bytes]:
        """`length` bytes from `start`, asked of the store AS a range.

        A viewer reads a large report in dozens of small ranges, several at a
        time. Served by `stream` and skipped up to `start`, every one of them
        pulled the object from byte 0 — for a 118 MB scan near its end, 118 MB
        per request — and the store held that many full reads at once until its
        memory limit killed it mid-body (2026-09-26, rustfs OOMKilled while a
        citation opened). A ranged GET moves what was asked for and no more."""
        obj = self._s3.get_object(Bucket=self.bucket, Key=_norm(key),
                                  Range=f"bytes={start}-{start + length - 1}")
        body = obj["Body"]
        try:
            yield from body.iter_chunks(chunk_size=chunk)
        finally:
            body.close()
