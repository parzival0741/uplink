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
