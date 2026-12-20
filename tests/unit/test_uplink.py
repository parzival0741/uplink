import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from uplink import server as u


class Tests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        paths = patch.multiple(u, DSN=None, ROOT=root, MIRROR=root / "backup")
        paths.start()
        self.addCleanup(paths.stop)
        u.init()

    def test_remote_deletion(self):
        opts = dict(mode="remote", origin="https://example.org/simple/")
        u.configure(["cache", "member"], "create", kind="pypi", options=opts)
        u.configure(
            ["combined"],
            "create",
            kind="pypi",
            options=dict(mode="virtual", members=["cache"]),
        )
        args = dict(confirmation="cache", revision=0, count=0, generation="")

        def remove():
            u.configure(["cache"], "delete_remote", options=args)

        with self.assertRaises(u.policies.Conflict):
            remove()
        u.configure(
            ["combined"],
            "settings",
            options=dict(mode="virtual", members=["member"], revision=0),
        )
        with u.connect() as db:
            db.execute("insert into rules values ('protect','pypi',1,1)")
            db.execute("insert into rule_targets values ('protect','cache')")
        with self.assertRaises(u.policies.Conflict):
            remove()
        with u.connect() as db:
            db.execute("delete from rule_targets where name='protect'")
            db.execute("insert into files values('cache','a','test','{}',0)")
            u.storage.record(db, "cache", "a", "test", 4, 1)
            db.execute("insert into files values('member','a','test','{}',0)")
        with self.assertRaises(u.policies.Conflict):
            remove()
        args["count"] = 1
        remove()
        u.configure(["cache"], "create", kind="pypi", options=opts)
        with u.connect() as db:
            self.assertTrue(u.sources.config(db, "cache")["generation"])
            self.assertEqual(
                db.execute("select repo from files").fetchall(), [("member",)]
            )
        args["count"] = 0
        with self.assertRaises(u.policies.Conflict):
            remove()
        with self.assertRaises(u.policies.Forbidden):
            u.configure(["combined"], "delete_remote", options=args)

    def test_selection(self):
        u.configure([f"r{i}" for i in range(250)], "create")
        for repo in ["r0", "r125", "r249"]:
            u.store(repo, "a", io.BytesIO(b"x"), 1, {"build": "42"})
        self.assertEqual(len(list(u.ROOT.glob("?" * 64))), 1)
        u.configure(["r0", "r249"], "enable")
        self.assertEqual(u.replicate(), 2)
        self.assertFalse((u.MIRROR / "r125").exists())
        u.configure(["r0"], "remove")
        for repo in ["r0", "r249"]:
            u.store(repo, "a", io.BytesIO(b"y"), 1, {})
        self.assertEqual(u.replicate(), 1)
        manifest = next((u.MIRROR / "r0").glob("*.json"))
        self.assertEqual(json.loads(manifest.read_text())["metadata"], {"build": "42"})

    def test_short_upload(self):
        u.configure(["demo"], "create")
        with self.assertRaises(ValueError):
            u.store("demo", "a", io.BytesIO(b"x"), 2, {})

    def test_auth(self):
        file = u.ROOT / "secret"
        file.write_text("abc")
        with patch.dict(
            os.environ, dict(TOKEN_FILE=str(file), UPLINK_PASSWORD="p"), clear=True
        ):
            self.assertTrue(u.authorized("Bearer abc"))
            file.write_text("xyz")
            self.assertFalse(u.authorized("Bearer abc"))
