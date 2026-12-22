"""Identity protocol tests use disposable signing keys and real catalog transactions."""

import os
import sqlite3
import time
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from uplink import oidc, providers, upstream


class OpenIDTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.keys = [
            rsa.generate_private_key(public_exponent=65537, key_size=2048)
            for _ in range(2)
        ]
        cls.jwks = [
            jwt.algorithms.RSAAlgorithm.to_jwk(k.public_key(), as_dict=True)
            | {"kid": str(i)}
            for i, k in enumerate(cls.keys)
        ]

    def setUp(self):
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "UPLINK_OIDC_ISSUER": "https://id.example/tenant",
                    "UPLINK_OIDC_ORIGIN": "https://repo.example",
                },
                clear=True,
            )
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.executescript(providers.SCHEMA + "create table sessions(name text);")
        providers.update(
            self.db,
            {"name": "oidc", "client": "console", "revision": 0, "enabled": True},
        )
        self.cfg = providers.get(self.db, "oidc")
        self.meta = {
            "issuer": self.cfg["issuer"],
            "authorization_endpoint": "https://id.example/auth",
            "token_endpoint": "https://id.example/token",
            "jwks_uri": "https://id.example/keys",
        }

    def token(self, i=0, **claims):
        now = int(time.time())
        payload = {
            "aud": "console",
            "iss": self.cfg["issuer"],
            "nonce": "nonce",
            "sub": "alice",
            "iat": now,
            "exp": now + 3600,
        } | claims
        return jwt.encode(
            payload, self.keys[i], algorithm="RS256", headers={"kid": str(i)}
        )

    def test_key_overlap_and_retirement(self):
        for i in (0, 1):
            name, exp = oidc.verify(
                self.cfg, self.token(i), "nonce", {"keys": self.jwks}
            )
            self.assertEqual(name, self.cfg["prefix"] + "alice")
            self.assertLessEqual(exp, time.time() + 900)
        for keys in ([], self.jwks[1:], self.jwks * 2, [self.jwks[0] | {"use": "enc"}]):
            with self.assertRaises(PermissionError):
                oidc.verify(self.cfg, self.token(), "nonce", {"keys": keys})

    def test_claims(self):
        for changes in [
            {"nonce": "other"},
            {"aud": "else"},
            {"iss": "https://other.example"},
            {"azp": "other"},
            {"exp": 1},
            {"iat": int(time.time()) - 400},
            {"sub": ""},
            {"aud": ["console", "another"]},
        ]:
            with self.subTest(changes=changes), self.assertRaises(PermissionError):
                oidc.verify(
                    self.cfg, self.token(**changes), "nonce", {"keys": self.jwks}
                )

    def test_one_time_pkce(self):
        result = oidc.begin(self.db, self.cfg, self.meta, "tab")
        params = parse_qs(urlsplit(result["url"]).query)
        self.assertEqual(params["redirect_uri"], ["https://repo.example/sign-in"])
        self.assertEqual(params["code_challenge"], [oidc.challenge(result["verifier"])])
        self.assertNotIn(result["verifier"], result["url"])
        result["code"] = "example"
        with self.assertRaises(PermissionError):
            oidc.consume(self.db, self.cfg, result, "replaced")
        for field in ("verifier", "state"):
            with self.assertRaises(PermissionError):
                oidc.consume(self.db, self.cfg, result | {field: "a" * 43}, "tab")
        self.assertEqual(
            oidc.consume(self.db, self.cfg, result, "tab"), params["nonce"][0]
        )
        with self.assertRaises(PermissionError):
            oidc.consume(self.db, self.cfg, result, "tab")

    def test_expired_and_changed_flows(self):
        result = oidc.begin(self.db, self.cfg, self.meta, "tab") | {"code": "c"}
        with self.assertRaises(PermissionError):
            oidc.consume(self.db, self.cfg | {"revision": 2}, result, "tab")
        self.db.execute("update oidc_flows set expires=0")
        with self.assertRaises(PermissionError):
            oidc.consume(self.db, self.cfg, result, "tab")
        with patch.dict(os.environ, UPLINK_OIDC_ISSUER="https://other.example"):
            self.assertFalse(oidc.active(self.cfg))
            self.assertNotEqual(self.cfg["prefix"], oidc.deployment()["prefix"])

    def test_invalid_deployment_disables_provider(self):
        for env in [
            {"UPLINK_OIDC_ISSUER": "http://id.example"},
            {"UPLINK_OIDC_ORIGIN": "https://repo.example/path"},
            {"UPLINK_SECURE_COOKIE": "false"},
            {"UPLINK_AUTH": "jwt"},
        ]:
            with patch.dict(os.environ, env):
                self.assertFalse(oidc.active(self.cfg))

    def test_discovery_boundaries(self):
        for key in self.meta:
            with (
                patch.object(
                    oidc,
                    "request",
                    return_value=self.meta | {key: "https://other.example/else"},
                ),
                self.assertRaises(upstream.Unavailable),
            ):
                oidc.discover(self.cfg)
        with patch.object(upstream, "PinnedConnection") as mock:
            mock.return_value.getresponse.return_value.status = 302
            with self.assertRaises(upstream.Unavailable):
                oidc.discover(self.cfg)
            self.assertEqual(mock.return_value.request.call_count, 1)
