"""Policy boundaries, scheduling, observability and object recovery."""

import json
import os
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from uplink import (
    activity,
    indexes,
    upstream,
    assignments,
    backup,
    blobs,
    policies,
    registry,
    restore,
    server,
    telemetry,
)


class FeatureTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"UPLINK_BACKUP": "1"}, clear=True))
        self.enterContext(
            patch.multiple(
                server, ROOT=self.root, MIRROR=self.root / "mirror", DSN=None
            )
        )
        server.init()
        server.configure(["internal", "external", "hidden"], "create", kind="oci")
        server.configure(
            ["prod"],
            "create",
            kind="oci",
            options=dict(mode="virtual", members=["internal", "external"]),
        )
        server.configure(["other"], "create")
        self.db = self.enterContext(closing(server.connect()))
        policies.change_team(
            self.db, dict(action="create", name="scanner", members=["sam"])
        )
        self.rule = dict(
            name="read-prod-docker",
            revision=0,
            action="save",
            permission="read",
            kind="oci",
            groups=["scanner"],
            users=[],
            repos=["internal", "external", "prod"],
        )

    def test_named_scanner(self):
        db = self.db
        assignments.save(db, self.rule)
        self.assertEqual(
            [r[0] for r in policies.repositories(db, "sam", "writer", "", "")],
            ["external", "internal", "prod"],
        )
        for name in ("prod", "internal", "external"):
            self.assertEqual(policies.check(db, name, "sam", "writer"), "oci")
            self.assertRaises(
                policies.Forbidden, policies.check, db, name, "sam", "writer", True
            )
            self.assertRaises(
                policies.Forbidden, policies.check, db, name, "else", "writer"
            )
        self.assertRaises(
            policies.Forbidden, policies.check, db, "other", "sam", "writer"
        )
        self.assertRaises(policies.Conflict, assignments.save, db, self.rule)
        assignments.save(
            db,
            self.rule
            | dict(
                permission="publish",
                name="builders",
                groups=[],
                users=["ben"],
                repos=["external"],
            ),
        )
        self.assertRaises(
            policies.Forbidden, policies.check, db, "external", "ben", "reader", True
        )
        self.assertEqual(policies.check(db, "external", "ben", "writer", True), "oci")
        self.assertEqual(policies.check(db, "prod", "root", "admin"), "oci")
        policies.change_team(
            db, dict(action="save", revision=0, name="scanner", members=[])
        )
        self.assertRaises(
            policies.Forbidden, policies.check, db, "internal", "sam", "writer"
        )

    def test_type_limits_and_virtual(self):
        db = self.db
        assignments.save(db, self.rule)
        path = "/v2/prod/app/manifests/tag"
        file = (
            self.root
            / "registry/docker/registry/v2/repositories/external/app/_manifests/tags/tag/current/link"
        )
        file.parent.mkdir(parents=True)
        file.write_text("sha256:abc")
        self.assertEqual(
            registry.resolve(db, self.root, "GET", path, "sam", "writer"),
            "/v2/external/app/manifests/tag",
        )
        self.assertRaises(
            policies.Forbidden,
            registry.resolve,
            db,
            self.root,
            "PUT",
            path,
            "root",
            "admin",
        )
        policies.change(
            db,
            dict(
                action="policy",
                revision=0,
                repo="external",
                restricted=True,
                grants={},
                groups={},
            ),
        )
        self.assertRaises(
            policies.Forbidden,
            registry.resolve,
            db,
            self.root,
            "GET",
            path,
            "sam",
            "writer",
        )
        policies.change(
            db,
            dict(
                action="policy",
                revision=0,
                repo="@oci",
                restricted=True,
                grants={},
                groups={},
            ),
        )
        self.assertEqual(policies.repositories(db, "sam", "writer", "", ""), [])

    def test_bad_scopes(self):
        for changes in [
            dict(repos=[]),
            dict(groups=[]),
            dict(permission="admin"),
            dict(repos=["other"]),
            dict(permission="publish"),
        ]:
            with self.assertRaises(ValueError), self.db:
                assignments.save(self.db, self.rule | changes)

    def test_schedule(self):
        cfg = backup.DEFAULT | dict(
            enabled=True, hour=4, minute=2, interval=6, action="save", revision=0
        )
        self.assertEqual(backup.due(cfg, 10 * 3600 + 119), 4 * 3600 + 120)
        self.assertEqual(backup.due(cfg, 10 * 3600 + 120), 10 * 3600 + 120)
        for field, value in (
            ("keep", 0),
            ("keep", 366),
            ("location", "../data"),
            ("interval", 0),
            ("minute", 60),
        ):
            self.assertRaises(ValueError, backup.update, self.db, cfg | {field: value})
        backup.update(self.db, cfg)
        self.assertRaises(policies.Conflict, backup.update, self.db, cfg)
        backup.update(self.db, dict(action="run", revision=1))
        self.assertRaises(
            policies.Conflict, backup.update, self.db, dict(action="run", revision=1)
        )

    def test_remote_diagnostics(self):
        def fail():
            raise upstream.Unavailable("Upstream HTTP 404")

        activity.begin()
        with self.assertRaises(upstream.Unavailable):
            indexes.snapshot(self.root, "cold", "rpm", {"offline": True}, fail)
        self.assertIn("Cache only", activity.finish())
        activity.begin()
        with self.assertRaises(upstream.Unavailable):
            indexes.snapshot(self.root, "cold", "rpm", {"offline": False}, fail)
        details = activity.finish()
        self.assertIn("HTTP 404", details)
        self.assertIsNone(activity.finish())
        activity.migrate(self.db)
        self.db.execute(
            "insert into observations values(?,?,?,?,?,?,?,?,?)",
            (
                int(time.time()),
                "test",
                "dnf",
                "GET",
                "/rpm/virtual/repodata/repomd.xml",
                200,
                50,
                80,
                details,
            ),
        )
        query = {"repo": ["cold"], "filter": ["errors"], "q": ["HTTP 404"]}
        self.assertEqual(len(activity.logs(self.db, query)["rows"]), 1)
        query["q"] = ["%"]
        self.assertEqual(activity.logs(self.db, query)["rows"], [])

    def test_metrics(self):
        for code in (200, 403, 502):
            self.db.execute(
                "insert into observations values(?,?,?,?,?,?,?,?,null)",
                (
                    int(time.time()),
                    "sam",
                    "pip",
                    "GET",
                    "/files/demo/wheel",
                    code,
                    21,
                    10 if code == 200 else 0,
                ),
            )
        data = telemetry.dashboard(self.db, 1)
        self.assertEqual(sum(row[1] for row in data["series"]), 3)
        self.assertEqual(len(data["downloads"]), 1)
        json.dumps(data)

    def test_bad_restore(self):
        self.assertRaises(ValueError, restore.verify, self.root / "file", "../wrong")
        self.assertRaises(ValueError, blobs.key, "../bad")
        with patch.dict(
            os.environ, UPLINK_BLOBS="s3", UPLINK_BLOB_ENDPOINT="http://example.invalid"
        ):
            self.assertRaises(ValueError, blobs.client)
