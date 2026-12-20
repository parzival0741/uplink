import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from uplink import tags, registry, policies, server


class Tags(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(server, ROOT=self.root, DSN=None))
        server.init()
        server.configure(["images", "other"], "create", kind="oci")
        server.configure(
            ["all"],
            "create",
            kind="oci",
            options=dict(mode="virtual", members=["images", "other"]),
        )
        self.db = self.enterContext(closing(server.connect()))
        self.digest = "sha256:" + "a" * 64
        for image in ["app", "group/chart"]:
            self.put("images", image, "old", 1)
            self.put("images", image, "new", 2)
        self.put("other", "app", "old", 1)
        self.put("other", "app", "duplicate", 2)

    def put(self, repo, image, tag, mtime):
        link = (
            tags.base(self.root, repo)
            / image
            / "_manifests/tags"
            / tag
            / "current/link"
        )
        link.parent.mkdir(parents=True, exist_ok=True)
        link.write_text(self.digest)
        os.utime(link, (mtime, mtime))
        return link

    def change(self, op, **data):
        body = dict(
            action=op, repo="images", image="app", tag="old", digest=self.digest
        )
        with self.db:
            return tags.change(self.db, self.root, body | data, "admin")

    def resolve(self, repo, method, tag="old"):
        return registry.resolve(
            self.db,
            self.root,
            method,
            f"/v2/{repo}/app/manifests/{tag}",
            "admin",
            "admin",
        )

    def test_retire_and_restore_virtual_shadow(self):
        self.change("retire")
        for repo in ("images", "all"):
            for method in ("GET", "HEAD", "PUT"):
                self.assertRaises(policies.Forbidden, self.resolve, repo, method)
            rows = registry.browse(self.db, self.root, repo, "admin", "admin", "", "")
            self.assertNotIn("app:old", [r[0] for r in rows])
            result, _ = tags.listing(
                self.db, self.root, f"/v2/{repo}/app/tags/list", "admin", "admin"
            )
            self.assertNotIn("old", result["tags"])
        self.resolve("images", "GET", self.digest)
        self.change("restore")
        self.resolve("images", "GET")
        self.assertRaises(policies.Forbidden, self.resolve, "images", "PUT")
        self.change("unprotect")
        self.resolve("images", "PUT")

    def test_limits_and_stale_preview(self):
        self.change("settings", days=0, keep=1, automatic=0, frozen=0, revision=0)
        preview = self.change("preview")
        self.assertEqual([r["image"] for r in preview["rows"]], ["app", "group/chart"])
        self.change("protect")
        self.assertRaises(
            policies.Conflict, self.change, "apply", token=preview["token"]
        )
        self.assertRaises(policies.Conflict, self.change, "retire")
        self.change("apply", token=self.change("preview")["token"])
        self.assertEqual(
            tags.state(self.db, self.root, {"repo": ["images"]})["counts"],
            dict(active=2, protected=1, retired=1),
        )

    def test_automatic_and_restore(self):
        self.change("settings", days=1, keep=1, automatic=1, frozen=0, revision=0)
        tags.tick(server.connect, self.root)
        self.assertRaises(policies.Forbidden, self.resolve, "images", "GET")
        self.change("restore")
        tags.tick(server.connect, self.root)
        self.resolve("images", "GET")

    def test_freeze_only_existing(self):
        self.change("settings", days=0, keep=0, automatic=0, frozen=1, revision=0)
        self.assertRaises(policies.Forbidden, self.resolve, "images", "PUT")
        self.resolve("images", "PUT", "future")
        self.assertRaises(policies.Conflict, self.change, "retire")
        self.assertRaises(policies.Forbidden, self.change, "protect", repo="all")
        self.assertRaises(policies.Conflict, self.change, "protect", digest="stale")

    def test_list_pagination(self):
        def page(suffix):
            return tags.listing(
                self.db,
                self.root,
                "/v2/all/app/tags/list?n=2" + suffix,
                "admin",
                "admin",
            )

        result, link = page("")
        self.assertEqual(result["tags"], ["duplicate", "new"])
        self.assertIn("last=new", link)
        self.assertEqual(page("&last=new")[0]["tags"], ["old"])

    def test_mount_proposal_becomes_plain_upload(self):
        suffix = "/app/blobs/uploads/"
        query = "?mount=" + self.digest + "&from=unrelated/private"

        def resolve(repo, role):
            return registry.resolve(
                self.db,
                self.root,
                "POST",
                "/v2/" + repo + suffix + query,
                "admin" if role == "admin" else "reader",
                role,
            )

        self.assertEqual(resolve("images", "admin"), "/v2/images" + suffix)
        self.assertRaises(policies.Forbidden, resolve, "all", "admin")
        self.assertRaises(policies.Forbidden, resolve, "images", "reader")
