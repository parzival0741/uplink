import importlib.util
import os
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from uplink import policies, providers, registry
from uplink import server as uplink


class AccessTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, clear=True))
        self.enterContext(patch.multiple(uplink, ROOT=root, DSN=None))
        self.enterContext(patch.object(uplink, "MIRROR", root / "mirror"))
        uplink.init()
        uplink.configure(["apps"], "create", kind="oci")
        self.db = self.enterContext(closing(uplink.connect()))
        policies.change_team(
            self.db, dict(action="create", name="ops", members=["sam", "ldap/alex"])
        )

    def test_scopes(self):
        db = self.db
        common = dict(action="policy", revision=0, restricted=True)
        policies.change(
            db, dict(common, repo="@oci", groups={"ops": "reader"}, grants={})
        )
        policies.change(
            db,
            dict(
                common,
                repo="apps",
                groups={},
                grants={"sam": "writer", "pat": "writer"},
            ),
        )
        path = "/v2/apps/image/manifests/latest"
        registry.authorize(db, "GET", path, "sam", "writer")
        self.assertRaises(
            policies.Forbidden, registry.authorize, db, "PUT", path, "sam", "writer"
        )
        self.assertEqual(policies.repositories(db, "pat", "writer", "", ""), [])
        self.assertEqual(policies.repositories(db, "ldap/alex", "reader", "", ""), [])
        policies.change(
            db,
            dict(common, repo="@oci", revision=1, groups={"ops": "writer"}, grants={}),
        )
        registry.authorize(db, "PUT", path, "sam", "writer")
        self.assertRaises(
            policies.Forbidden, registry.authorize, db, "PUT", path, "sam", "reader"
        )
        policies.change_team(
            db, dict(action="save", name="ops", members=[], revision=0)
        )
        self.assertRaises(
            policies.Forbidden, registry.authorize, db, "GET", path, "sam", "reader"
        )
        registry.authorize(db, "PUT", path, "admin", "admin")

    def test_invalid_targets(self):
        for path in [
            "/v2/_catalog",
            "/v2/apps/../secret/tags/list",
            "/v2/apps/%2e%2e/secret/tags/list",
            "/v2/apps/image/blobs/uploads/?mount=hash&from=another",
        ]:
            self.assertRaises(
                policies.Forbidden,
                registry.authorize,
                self.db,
                "POST",
                path,
                "admin",
                "admin",
            )

    @unittest.skipUnless(importlib.util.find_spec("ldap3"), "Install ldap3")
    def test_directory(self):
        providers.update(
            self.db,
            dict(
                name="ldap",
                enabled=True,
                revision=0,
                host="directory.example",
                dn="uid={user},dc=example",
                port=636,
            ),
        )
        with patch("ldap3.Connection") as connection:
            self.assertIsNone(providers.directory(self.db, "ldap/new", "test"))
            connection.assert_not_called()
            connection.return_value.bind.return_value = True
            self.assertEqual(
                providers.directory(self.db, "ldap/alex", "test"),
                ("ldap/alex", "reader"),
            )
            self.assertEqual(connection.call_args.kwargs["user"], "uid=alex,dc=example")
            connection.return_value.bind.return_value = False
            self.assertIsNone(providers.directory(self.db, "ldap/alex", "test"))
