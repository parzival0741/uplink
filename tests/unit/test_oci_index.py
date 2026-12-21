"""Read-only tag inventory and descriptor coverage tests."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from contextlib import closing
from unittest.mock import patch

from uplink import oci_index as idx, policies, registry, server, tags


class IndexTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(server, ROOT=self.root, DSN=None))
        server.init()
        server.configure(["images", "other"], "create", kind="oci")
        self.db = self.enterContext(closing(server.connect()))
        self.layer = self.write(b"shared content")
        self.config = self.write(b"{}")
        self.manifest = self.write(
            dict(schemaVersion=2, config=self.config, layers=[self.layer])
        )
        self.index = self.write(
            dict(schemaVersion=2, manifests=[self.manifest, self.manifest])
        )

    def file(self, digest):
        h = digest[7:]
        return (
            self.root / "registry/docker/registry/v2/blobs/sha256" / h[:2] / h / "data"
        )

    def write(self, data):
        raw = json.dumps(data).encode() if isinstance(data, dict) else data
        digest = "sha256:" + hashlib.sha256(raw).hexdigest()
        file = self.file(digest)
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(raw)
        return dict(digest=digest, size=len(raw))

    def tag(self, repo, name, descriptor):
        link = (
            tags.base(self.root, repo)
            / "team/app/_manifests/tags"
            / name
            / "current/link"
        )
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text(descriptor["digest"])
        return link

    def inspect(self):
        return idx.inspect(
            self.db,
            self.root,
            "images",
            dict(image="team/app", tag="main", digest=self.index["digest"]),
            False,
        )

    def test_shared_and_incremental(self):
        self.tag("images", "main", self.index)
        old = self.tag("other", "copy", self.manifest)
        for name in ["images", "other"]:
            idx.refresh(self.db, self.root, name)
        result = self.inspect()
        self.assertTrue(result["complete"])
        self.assertEqual(len(result["rows"]), 4)
        self.assertEqual(result["shared"], result["size"] - self.index["size"])
        old.unlink()
        idx.refresh(self.db, self.root, "other")
        self.assertEqual(self.inspect()["shared"], 0)
        with patch.object(idx, "hosted", side_effect=AssertionError):
            idx.refresh(self.db, self.root, "images")
        self.file(self.layer["digest"]).unlink()
        idx.refresh(self.db, self.root, "images", force=True)
        self.assertFalse(self.inspect()["complete"])

    def test_page_and_live_protection(self):
        for i in range(105):
            self.tag("images", f"release_{i:03}", self.index)
        idx.refresh(self.db, self.root, "images")
        self.assertEqual(
            idx.page(self.db, "images", "release_", "active", 100)["total"], 105
        )
        self.assertEqual(len(idx.page(self.db, "images", "", "all", 100)["rows"]), 5)
        with patch.object(tags, "scan", side_effect=AssertionError):
            self.assertEqual(
                tags.state(self.db, self.root, dict(repo=["images"]))["total"], 105
            )
        tags.change(
            self.db,
            self.root,
            dict(
                repo="images",
                action="retire",
                image="team/app",
                tag="release_000",
                digest=self.index["digest"],
            ),
            "admin",
        )
        self.assertEqual(idx.page(self.db, "images", "", "retired", 0)["total"], 1)
        self.assertNotIn(
            "team/app:release_000",
            [
                r[0]
                for r in registry.browse(
                    self.db, self.root, "images", "admin", "admin", "", ""
                )
            ],
        )

    def test_partial_graph_and_invalid_manifest(self):
        self.tag("images", "main", self.index)
        self.file(self.config["digest"]).unlink()
        idx.refresh(self.db, self.root, "images")
        self.assertFalse(self.inspect()["complete"])
        self.file(self.manifest["digest"]).write_bytes(b"corrupt")
        idx.refresh(self.db, self.root, "images")
        self.assertIn("invalid", [r["status"] for r in self.inspect()["rows"]])
        self.assertRaises(
            policies.Conflict,
            idx.inspect,
            self.db,
            self.root,
            "images",
            dict(image="team/app", tag="main", digest=self.layer["digest"]),
            False,
        )

    def test_missing_remote_layer(self):
        server.configure(
            ["cache"],
            "create",
            kind="oci",
            options=dict(mode="remote", origin="https://example.com/"),
        )
        for obj, path in [
            (self.manifest, "app/manifests/release"),
            (self.config, "app/blobs/" + self.config["digest"]),
        ]:
            digest = obj["digest"][7:]
            (self.root / digest).write_bytes(self.file(obj["digest"]).read_bytes())
            self.db.execute(
                "insert into files values('cache',?,?,'{}',1)", (path, digest)
            )
            self.db.execute(
                "insert into file_life values('cache',?,?,?,0,0,0)",
                (path, digest, obj["size"]),
            )
        result = tags.change(
            self.db,
            self.root,
            dict(
                repo="cache",
                image="app",
                tag="release",
                digest=self.manifest["digest"],
                action="inspect",
            ),
            "admin",
        )
        self.assertFalse(result["complete"])
        self.assertEqual(
            [r["kind"] for r in result["rows"] if r["status"] == "missing"], ["layer"]
        )
