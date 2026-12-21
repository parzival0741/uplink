"""Credential lifecycle and HTTP challenge handling without live secrets."""

import base64
import os
import tempfile
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from uplink import (
    server,
    sources,
    registry_auth as auth,
    oci_upstream as origin,
    policies,
    tags,
)


class Reply:
    def __init__(self, status, **headers):
        self.status = status
        self.headers = headers

    def getheader(self, key, default=None):
        return self.headers.get(key, default)

    def read(self, n):
        return b'{"token":"temporary-token"}'


class RegistryAuth(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(server, ROOT=root, DSN=None))
        self.enterContext(
            patch.dict(
                os.environ, {"UPLINK_REGISTRY_KEY": os.urandom(32).hex()}, clear=True
            )
        )
        server.init()
        self.db = self.enterContext(closing(server.connect()))
        self.url = "https://registry.example.org/team/"
        self.options = dict(
            mode="remote",
            origin=self.url,
            credentialAction="replace",
            registryUser="reader",
            registrySecret="fixture-token",
        )
        self.basic = "Basic " + base64.b64encode(b"reader:fixture-token").decode()

    def create(self):
        server.configure(["private"], "create", kind="oci", options=self.options)

    def test_rotation_removal_and_local_permissions(self):
        self.create()
        db = self.db
        self.assertRaises(
            policies.Forbidden, policies.check, db, "private", "viewer", "reader"
        )
        self.assertEqual(auth.authorization(db, "private", self.url), self.basic)
        self.assertTrue(auth.status(db, "private")["credentialSet"])
        self.assertNotIn("fixture-token", "".join(db.iterdump()))
        self.assertRaises(
            origin.Invalid,
            auth.authorization,
            db,
            "private",
            "https://elsewhere.example/",
        )
        with patch.dict(os.environ, {"UPLINK_REGISTRY_KEY": "00" * 32}):
            self.assertRaises(
                origin.Invalid, auth.authorization, db, "private", self.url
            )
        changed = self.options | dict(
            registrySecret="rotated", generation="", revision=0
        )
        server.configure(["private"], "settings", options=changed)
        self.assertNotEqual(auth.authorization(db, "private", self.url), self.basic)
        self.assertRaises(
            policies.Conflict,
            server.configure,
            ["private"],
            "settings",
            options=changed,
        )
        server.configure(
            ["private"],
            "settings",
            options=dict(
                mode="remote",
                origin=self.url,
                generation="",
                revision=1,
                credentialAction="remove",
            ),
        )
        self.assertIsNone(auth.authorization(db, "private", self.url))
        self.assertRaises(
            policies.Forbidden, policies.check, db, "private", "viewer", "reader"
        )

    def test_missing_key_rolls_back_and_archive_revokes(self):
        with patch.dict(os.environ, {"UPLINK_REGISTRY_KEY": ""}):
            self.assertRaises(ValueError, self.create)
        self.assertRaises(LookupError, sources.config, self.db, "private")
        self.create()
        server.configure(
            ["private"],
            "delete_remote",
            options=dict(confirmation="private", count=0, revision=0, generation=""),
        )
        self.assertFalse(auth.status(self.db, "private")["credentialSet"])

    def test_probe_respects_offline(self):
        self.options["offline"] = True
        self.create()
        with patch.object(origin, "fetch") as get:
            self.assertFalse(
                tags.change(
                    self.db,
                    None,
                    dict(action="probe", repo="private", image="app", ref="latest"),
                    "admin",
                )["ok"]
            )
            get.assert_not_called()

    def exchange(self, replies, base=None):
        requests = []

        @contextmanager
        def request(url, headers):
            requests.append((url, headers.copy()))
            yield next(replies)

        with patch.object(origin, "get", request):
            with origin.fetch(
                base or self.url, "app", "blobs", "sha256:" + "1" * 64, self.basic
            ):
                pass
        return requests

    def test_basic_and_signed_redirect(self):
        calls = self.exchange(
            iter(
                [
                    Reply(401, **{"WWW-Authenticate": 'Basic realm="registry"'}),
                    Reply(307, Location="https://cdn.example.org/blob?sig=x"),
                    Reply(200),
                ]
            )
        )
        self.assertNotIn("Authorization", calls[0][1])
        self.assertEqual(calls[1][1]["Authorization"], self.basic)
        self.assertEqual(calls[2][1], {})

    def test_bearer_realm_scope_and_credentials(self):
        challenge = Reply(
            401,
            **{
                "WWW-Authenticate": 'Bearer realm="https://auth.docker.io/token",service="registry.docker.io",scope="repository:other:push"'
            },
        )
        calls = self.exchange(
            iter([challenge, Reply(200), Reply(200)]),
            "https://registry-1.docker.io/library/",
        )
        self.assertIn("library%2Fapp%3Apull", calls[1][0])
        self.assertNotIn("push", calls[1][0])
        self.assertEqual(calls[1][1]["Authorization"], self.basic)
        self.assertEqual(calls[2][1]["Authorization"], "Bearer temporary-token")
        self.assertRaises(origin.Invalid, self.exchange, iter([challenge]))
