"""Local SQLite timing fixture. All 5,000 names deliberately share one manifest."""

import hashlib
import json
import statistics
import tempfile
import time
from pathlib import Path

from uplink import oci_index as idx
from uplink import server, tags

with tempfile.TemporaryDirectory() as t:
    root = server.ROOT = Path(t)
    server.DSN = None
    server.init()
    server.configure(["bench"], "create", kind="oci")
    db = server.connect()

    def put(data):
        h = hashlib.sha256(data).hexdigest()
        p = root / "registry/docker/registry/v2/blobs/sha256" / h[:2] / h / "data"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return dict(digest="sha256:" + h, size=len(data))

    layer = put(b"one")
    config = put(b"{}")
    manifest = put(
        json.dumps(dict(schemaVersion=2, layers=[layer], config=config)).encode()
    )
    for i in range(5000):
        p = (
            tags.base(root, "bench")
            / f"image{i // 100}/_manifests/tags/v{i}/current/link"
        )
        p.parent.mkdir(parents=True)
        p.write_text(manifest["digest"])

    def measure(count, op):
        elapsed = []
        for _ in range(count):
            start = time.perf_counter()
            op()
            elapsed.append((time.perf_counter() - start) * 1000)
        return round(statistics.median(elapsed), 1)

    def read():
        result = tags.state(db, root, dict(repo=["bench"]))
        assert result["total"] == 5000 and len(result["rows"]) == 100

    print("scan", measure(5, read))
    print("first index", measure(1, lambda: idx.refresh(db, root, "bench")))
    print("indexed", measure(20, read))
    db.close()
