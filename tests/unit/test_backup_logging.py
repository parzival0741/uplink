"""Recovery of mirrored data, safe diagnostics and separation from HTTP counts."""

import hashlib
import io
import tarfile
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from uplink import activity, backup, restore, server, telemetry


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(server, ROOT=self.root, DSN=None))
        server.init()
        self.db = self.enterContext(closing(server.connect()))

    def test_duplicate_roundtrip(self):
        root = self.root
        body = b"artifact"
        digest = hashlib.sha256(body).hexdigest()
        (root / digest).write_bytes(body)
        mirror = root / "mirror"
        (mirror / "demo").mkdir(parents=True)
        (mirror / "demo" / digest).write_bytes(body)
        (mirror / "demo" / "extra").write_bytes(b"other")
        self.db.execute("insert into files values('demo','p',?,'{}',1)", (digest,))
        dump = root / "dump"
        dump.write_bytes(b"dump")
        _, copies = backup.required_space(self.db, root, mirror, dump)
        self.assertEqual(copies, {Path("demo", digest)})
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w") as tar:
            tar.add(root / digest, arcname="data/" + digest)
            backup.add_tree(tar, mirror, "mirror", copies)
        stream.seek(0)
        restore.extract(stream, root / "out", root / "recovered", root)
        copy = root / "recovered" / "demo" / digest
        self.assertEqual(copy.read_bytes(), body)
        self.assertFalse(copy.samefile(root / "out" / digest))
        self.assertEqual((copy.parent / "extra").read_bytes(), b"other")
        (mirror / "demo" / digest).write_bytes(b"corrupt")
        self.assertRaises(
            backup.BackupError, backup.required_space, self.db, root, mirror, dump
        )

    def test_diagnostics(self):
        self.assertRaisesRegex(
            backup.BackupError,
            "Insufficient backup space",
            backup.preflight,
            10000000000,
            100,
        )
        msg = backup.failure(
            backup.encryption_error(
                2, io.BytesIO(b"private path: No space left on device")
            )
        )
        self.assertIn("full", msg)
        self.assertNotIn("private", msg)

    def test_job_in_logs_not_http_totals(self):
        db = self.db
        backup.queue(db, "daily", "admin")
        db.execute(
            "update backup_jobs set status='failed',finished=?,detail='Insufficient backup space'",
            (int(time.time()),),
        )
        for filter in ("backups", "errors", ""):
            data = activity.logs(db, dict(filter=[filter], q=["space"]))
            self.assertEqual(data["jobs"][0][-1], "admin")
            self.assertFalse(data["rows"])
        for filter in ("4xx", "5xx", "cache"):
            self.assertFalse(activity.logs(db, dict(filter=[filter]))["jobs"])
        self.assertFalse(telemetry.dashboard(db, 1)["series"])
