"""Lifecycle guarantees for shared package storage."""

import io
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uplink import lifecycle, policies, storage, server as u


class Lifecycle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for context in [
            patch.multiple(u, DSN=None, ROOT=self.root),
            patch.dict(os.environ, {}, clear=True),
        ]:
            context.start()
            self.addCleanup(context.stop)
        u.init()
        u.configure(["one", "two"], "create")

    def cmd(self, action, repo="one", **args):
        with closing(u.connect()) as db, db:
            return lifecycle.change(db, dict(action=action, repo=repo, **args), "admin")

    def sql(self, statement):
        with closing(u.connect()) as db, db:
            return db.execute(statement).fetchall()

    def put(self, path="a", repo="one", body=b"shared"):
        return u.store(repo, path, io.BytesIO(body), len(body), {"key": "value"})

    def policy(self, **args):
        self.cmd(
            "settings",
            **(
                dict(quota=0, days=0, keep=0, immutable=0, automatic=0, revision=0)
                | args
            ),
        )

    def test_quota_serializes_writers(self):
        self.policy(quota=6)

        def attempt(path):
            try:
                self.put(path)
                return True
            except storage.Capacity:
                return False

        with ThreadPoolExecutor(2) as pool:
            self.assertEqual(sum(pool.map(attempt, ["a", "b"])), 1)
        self.assertEqual(self.sql("select sum(bytes) from file_life"), [(6,)])

    def test_pin_and_immutable(self):
        digest = self.put()
        self.cmd("pin", path="a", digest=digest)
        for immutable in [False, True]:
            if immutable:
                self.cmd("unpin", path="a", digest=digest)
                self.policy(immutable=1)
            self.assertEqual(self.put(), digest)
            with self.assertRaises(policies.Conflict):
                self.put(body=b"changed")
            with self.assertRaises(policies.Conflict):
                self.cmd("trash", path="a", digest=digest)

    def test_shared_blob_requires_last_reference_and_opt_in(self):
        digest = self.put()
        self.put(repo="two")

        def collect():
            self.sql("update candidates set queued=0")
            storage.collect(u.connect, self.root)

        def purge():
            uid = self.sql("select id from discarded")[0][0]
            self.cmd("purge", id=uid, confirmation="PURGE")

        self.cmd("trash", path="a", digest=digest)
        purge()
        collect()
        self.assertTrue(self.sql("select * from candidates"))
        os.environ["UPLINK_COLLECT"] = "1"
        collect()
        self.assertTrue((self.root / digest).exists())
        self.cmd("trash", repo="two", path="a", digest=digest)
        self.sql(f"insert into candidates values('{digest}',6,0)")
        collect()
        self.assertTrue((self.root / digest).exists())
        purge()
        storage.collect(u.connect, self.root)
        self.assertTrue((self.root / digest).exists())
        collect()
        self.assertFalse((self.root / digest).exists())

    def test_preview_and_restore_conflict(self):
        digest = self.put()
        self.put("b")
        self.sql("update file_life set created=1 where path='a'")
        self.policy(keep=1)
        preview = self.cmd("preview")
        self.assertEqual(preview["rows"], [("a", digest, 6)])
        self.cmd("pin", path="a", digest=digest)
        with self.assertRaises(policies.Conflict):
            self.cmd("apply", token=preview["token"])
        self.cmd("unpin", path="a", digest=digest)
        self.cmd("apply", token=preview["token"])
        uid = self.sql("select id from discarded")[0][0]
        self.put(body=b"changed")
        with self.assertRaises(policies.Conflict):
            self.cmd("restore", id=uid)
        self.assertEqual(self.sql("select digest from discarded_files"), [(digest,)])

    def test_automatic_retention_and_recovery(self):
        self.put()
        self.policy(days=1, automatic=1)
        self.sql("update file_life set created=1")
        lifecycle.tick(u.connect, self.root)
        self.assertFalse(self.sql("select * from files"))
        uid = self.sql("select id from discarded")[0][0]
        self.cmd("restore", id=uid)
        self.assertEqual(self.sql("select bytes from file_life"), [(6,)])
        self.cmd("archive", confirmation="one", revision=0, generation="", count=1)
        self.cmd("restore", id=self.sql("select id from discarded")[0][0])
        self.assertEqual(
            self.sql(
                "select restricted,automatic from formats join limits using(repo)"
            ),
            [(1, 0)],
        )
        self.assertEqual(
            self.sql("select metadata from files"), [('{"key": "value"}',)]
        )
