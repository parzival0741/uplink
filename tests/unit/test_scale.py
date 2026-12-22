import sqlite3
import unittest
from unittest.mock import patch

from uplink import connections, sources


class ScaleTests(unittest.TestCase):
    def test_budget_recovers_after_failure_and_double_close(self):
        budget = connections.Budget(1)
        with patch.object(connections.PostgreSQL, "connect", side_effect=OSError):
            with self.assertRaises(OSError):
                budget.open("test", timeout=0)
        with (
            patch.object(connections.PostgreSQL, "__init__", return_value=None),
            patch.object(connections.psycopg.Connection, "close"),
        ):
            db = connections.PostgreSQL()
            with patch.object(connections.PostgreSQL, "connect", return_value=db):
                budget.open("test", timeout=0)
                with self.assertRaises(connections.Busy):
                    budget.open("test", timeout=0)
                db.close()
                db.close()
                budget.open("test", timeout=0).close()

    def test_search_paginates_before_loading_metadata(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.execute(
            "create table files(repo,path,digest,metadata,primary key(repo,path))"
        )
        db.executemany(
            "insert into files values (?,?,?,?)",
            [
                (repo, f"pkg-{i:03}", repo, '{"size":1}')
                for repo in ("a", "b")
                for i in range(120)
            ],
        )
        items = [("b", {}), ("a", {})]
        page = sources.artifacts(db, items, "", "pkg")
        self.assertEqual(len(page), 101)
        self.assertEqual(page[-1], ["pkg-100", "b", {"size": 1}])
        self.assertEqual(len(sources.artifacts(db, items, "pkg-099", "pkg-1")), 20)
        self.assertEqual(sources.artifacts(db, items, "", "other"), [])

    def test_volume_expiry_and_recovery(self):
        import tempfile
        from uplink.volume_health import VolumeHealth

        with tempfile.TemporaryDirectory() as root:
            probe = VolumeHealth(root)
            self.assertFalse(probe.ready())
            probe.check()
            self.assertTrue(probe.ready())
            with patch("time.monotonic", return_value=probe.last_success + 21):
                self.assertFalse(probe.ready())
            with patch("os.fsync", side_effect=OSError):
                probe.check()
                self.assertFalse(probe.ready())
            probe.check()
            self.assertTrue(probe.ready())
