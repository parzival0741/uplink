"""Use only new buckets on disposable loopback HTTPS Moto and Azurite emulators."""

import hashlib
import os
import secrets
import tempfile
from pathlib import Path

from uplink import blobs
from uplink.upstream import Unavailable


def exercise(provider, url):
    name = "uplink" + secrets.token_hex(5)
    os.environ.update(
        UPLINK_BLOBS=provider, UPLINK_BLOB_ENDPOINT=url, UPLINK_CONTAINER=name
    )
    blobs.client.cache_clear()
    remote = blobs.client()
    if provider == "s3":
        remote.create_bucket(Bucket=name)
    else:
        remote.create_container()
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        path = root / "fixture"
        path.write_bytes(os.urandom(10 * 1024 * 1024))
        sha = hashlib.sha256(path.read_bytes()).hexdigest()
        blobs.publish(path, sha)
        with blobs.materialize(root, sha) as file:
            assert file.read_bytes() == path.read_bytes()
        assert not file.exists()
        # Wrong bytes under an otherwise valid key must never reach the caller.
        path.write_bytes(b"incorrect")
        blobs.publish(path, sha)
        try:
            with blobs.materialize(root, sha):
                raise AssertionError("Checksum mismatch went undetected")
        except Unavailable:
            pass
    print(provider, "10 MiB verified, corrupt object refused")


if __name__ == "__main__":
    os.environ.update(
        AWS_ACCESS_KEY_ID="fixture",
        AWS_SECRET_ACCESS_KEY="fixture",
        AWS_DEFAULT_REGION="us-east-1",
        AWS_EC2_METADATA_DISABLED="true",
    )
    exercise("s3", "https://127.0.0.1:15443")
    exercise("azure", "https://127.0.0.1:15444/uplinktest")
