"""CI startup must tolerate a delayed listener and fail on process exit."""

import unittest
from unittest.mock import Mock, patch

from tests.integration.readiness import wait_for_http, wait_until


class ReadinessTests(unittest.TestCase):
    @patch("tests.integration.readiness.time.sleep")
    @patch("tests.integration.readiness.http.client.HTTPConnection")
    def test_slow_start(self, connect, sleep):
        process = Mock()
        process.poll.return_value = None
        client = connect.return_value
        client.request.side_effect = [ConnectionRefusedError(), None, None]
        client.getresponse.side_effect = [
            Mock(status=503),
            Mock(status=200, read=lambda: b"true"),
        ]
        wait_for_http(process, 18080)
        self.assertEqual(client.close.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_process_failure_and_timeout(self):
        process = Mock()
        process.poll.return_value = 1
        with self.assertRaisesRegex(RuntimeError, "exited with 1"):
            wait_until(process, "worker", lambda: True)
        process.poll.return_value = None
        with self.assertRaisesRegex(TimeoutError, "worker"):
            wait_until(process, "worker", lambda: False, timeout=0)
