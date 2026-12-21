"""Cache integrity, offline resolution, and virtual namespace authorization."""

import hashlib
import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uplink import (
    oci_cache as cache,
    oci_upstream as origin,
    server,
    registry,
    policies,
    sources,
    storage,
    upstream,
)


class Response(io.BytesIO):
    def getheader(self, name, default=None):
        return default


class CacheTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(server, ROOT=self.root, DSN=None))
        server.init()
        server.configure(
            ["cache"],
            "create",
            kind="oci",
            options=dict(mode="remote", origin="https://example.org/team/"),
        )
        server.configure(["local"], "create", kind="oci")
        server.configure(
            ["all"],
            "create",
            kind="oci",
            options=dict(mode="virtual", members=["cache", "local"]),
        )
        self.db = self.enterContext(closing(server.connect()))
        self.cfg = sources.config(self.db, "cache")
        self.manifest = json.dumps(
            dict(schemaVersion=2, mediaType=origin.TYPES[0], manifests=[])
        ).encode()

    def lookup(self, ref="latest", kind="manifests"):
        return cache.lookup(self.db, self.root, "cache", self.cfg, "app", kind, ref)

    def test_warm_and_offline(self):
        digest = hashlib.sha256(self.manifest).hexdigest()
        with patch.object(
            origin, "fetch", return_value=Response(self.manifest)
        ) as fetch:
            self.assertEqual(self.lookup()[0], digest)
            self.assertEqual(self.lookup("sha256:" + digest)[0], digest)
            self.assertEqual(fetch.call_count, 1)
        self.db.execute("update file_life set created=0")
        with patch.object(origin, "fetch", side_effect=upstream.Unavailable("offline")):
            self.assertEqual(self.lookup()[0], digest)
        self.cfg["offline"] = True
        with patch.object(origin, "fetch") as fetch:
            self.assertIsNone(self.lookup("missing"))
            self.assertEqual(self.lookup()[0], digest)
            fetch.assert_not_called()

    def test_reject_corruption_and_quota(self):
        with patch.object(origin, "fetch", return_value=Response(b"bad")):
            self.assertRaises(
                origin.Invalid, self.lookup, "sha256:" + "0" * 64, "blobs"
            )
        self.db.execute("insert into limits values('cache',1,0,0,0,0,1)")
        with patch.object(origin, "fetch", return_value=Response(self.manifest)):
            self.assertRaises(storage.Capacity, self.lookup)
        self.assertEqual(storage.usage(self.db, "cache")[0], 0)

    def test_hosted_priority_and_no_remote_write(self):
        def resolve(repo, method):
            return registry.resolve(
                self.db,
                self.root,
                method,
                f"/v2/{repo}/app/manifests/latest",
                "admin",
                "admin",
            )

        self.assertEqual(resolve("all", "GET"), "cache")
        self.assertRaises(policies.Forbidden, resolve, "cache", "PUT")
        link = (
            self.root
            / "registry/docker/registry/v2/repositories/local/app/_manifests/tags/latest/current/link"
        )
        link.parent.mkdir(parents=True)
        link.write_text("sha256:" + "a" * 64)
        self.assertEqual(resolve("all", "GET"), "/v2/local/app/manifests/latest")

    def test_reject_untrusted_token_service(self):
        with patch.object(origin, "get") as get:
            self.assertRaises(
                origin.Invalid,
                origin.bearer,
                origin.origin("https://example.org/"),
                "org/app",
                'Bearer realm="https://other.example/token"',
            )
            get.assert_not_called()
