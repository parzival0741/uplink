"""Immutable packages live in one selected backend. No request controls credentials or keys."""

import hashlib
import os
import re
import tempfile
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from uplink.upstream import Unavailable


def mode():
    return os.getenv("UPLINK_BLOBS", "filesystem")


def key(digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid digest")
    return f"uplink/v1/sha256/{digest[:2]}/{digest}"


@lru_cache(maxsize=1)
def client():
    endpoint = os.getenv("UPLINK_BLOB_ENDPOINT") or None
    if endpoint:
        parsed = urlsplit(endpoint)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Use an HTTPS object endpoint")
    if mode() == "s3":
        import boto3
        from botocore.config import Config

        return boto3.client(
            "s3",
            endpoint_url=endpoint,
            config=Config(
                connect_timeout=10, read_timeout=120, retries={"max_attempts": 3}
            ),
        )
    if mode() == "azure":
        from azure.identity import DefaultAzureCredential
        from azure.storage.blob import ContainerClient

        if not endpoint:
            raise ValueError("Azure account URL required")
        credential = os.getenv("AZURE_STORAGE_KEY") or DefaultAzureCredential()
        return ContainerClient(
            endpoint,
            os.environ["UPLINK_CONTAINER"],
            credential=credential,
            max_single_put_size=8388608,
            max_single_get_size=8388608,
        )
    raise ValueError("Unknown blob store")


def publish(path, digest):
    if mode() == "filesystem":
        return
    name = key(digest)
    try:
        if mode() == "s3":
            from boto3.s3.transfer import TransferConfig

            client().upload_file(
                str(path),
                os.environ["UPLINK_CONTAINER"],
                name,
                Config=TransferConfig(use_threads=False),
            )
        else:
            with open(path, "rb") as src:
                client().upload_blob(name, src, overwrite=True, max_concurrency=1)
    except Exception as exc:
        raise Unavailable("Blob upload failed") from exc


@contextmanager
def materialize(root, digest, *, scratch=None):
    """Bound RAM and verify the complete object before releasing bytes to a client."""
    name = key(digest)
    if mode() == "filesystem":
        yield root / digest
        return
    with tempfile.NamedTemporaryFile(dir=scratch or root, prefix=".blob-") as tmp:
        try:
            if mode() == "s3":
                from boto3.s3.transfer import TransferConfig

                client().download_fileobj(
                    os.environ["UPLINK_CONTAINER"],
                    name,
                    tmp,
                    Config=TransferConfig(use_threads=False),
                )
            else:
                client().download_blob(name, max_concurrency=1).readinto(tmp)
            tmp.seek(0)
            if hashlib.file_digest(tmp, "sha256").hexdigest() != digest:
                raise ValueError("Incorrect content hash")
        except Exception as exc:
            raise Unavailable("Object unavailable or invalid") from exc
        yield Path(tmp.name)
