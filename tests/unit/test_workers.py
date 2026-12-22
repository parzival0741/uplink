import sqlite3
import unittest
from unittest.mock import Mock, patch

from uplink import sessions, workers


class BackgroundTests(unittest.TestCase):
    def test_task_selection(self):
        self.assertEqual(set(workers.tasks("worker", True)), set(workers.LOCKS))
        self.assertNotIn("backup", workers.tasks("worker", False))
        for task in workers.LOCKS:
            self.assertEqual(workers.tasks(task, True), [task])
        with self.assertRaises(ValueError):
            workers.tasks("backup", False)

    @patch("uplink.workers.time.sleep")
    @patch("uplink.workers.threading.Thread")
    def test_standby_cannot_start_until_it_owns_lock(self, thread, sleep):
        owner = Mock()

        def check_wait(seconds):
            if seconds == 2:
                thread.assert_not_called()

        sleep.side_effect = check_wait
        owner.execute.return_value.fetchone.side_effect = [(False,), (True,)]
        thread.return_value.name = "backup"
        thread.return_value.is_alive.return_value = False
        with self.assertRaisesRegex(RuntimeError, "backup task stopped"):
            workers.supervise(lambda: owner, {"backup": [Mock()]})
        self.assertTrue(owner.autocommit)
        thread.return_value.start.assert_called_once()
        owner.close.assert_called_once()


class SessionTests(unittest.TestCase):
    @patch("uplink.sessions.time.time", return_value=1200)
    def test_session_clock_no_duplicate_write_or_revival(self, clock):
        class Database(sqlite3.Connection):
            def close(self):
                pass

        db = sqlite3.connect(":memory:", factory=Database)
        self.addCleanup(sqlite3.Connection.close, db)
        db.executescript("""
        create table sessions(id,name,role,proof,csrf,touched,created);
        create table accounts(name,role,verifier);
        insert into accounts values('test','reader','current');
        """)
        db.execute(
            "insert into sessions values('id','test','reader','current',?,1199,1100)",
            (sessions.digest("tab"),),
        )
        handler = sessions.SessionMixin()
        handler.connect = lambda: db
        handler.sid, handler.token, handler.command = "id", "tab", "GET"
        handler.path = "/repos"
        before = db.total_changes
        for _ in range(5):
            self.assertEqual(handler.session(), ("test", "reader"))
        self.assertEqual(db.total_changes, before + 1)
        self.assertEqual(db.execute("select touched from sessions").fetchone(), (1200,))
        clock.return_value = 2100
        self.assertIsNone(handler.session())
        self.assertEqual(db.total_changes, before + 1)
