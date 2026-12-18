import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    import jwt
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    jwt = None

from uplink import server as uplink


@unittest.skipUnless(jwt, "Install PyJWT[crypto] for identity tests")
class IdentityTests(unittest.TestCase):
    def test_policy(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        with tempfile.TemporaryDirectory() as d:
            pem = Path(d) / "public.pem"
            pem.write_bytes(
                key.public_key().public_bytes(
                    ser.Encoding.PEM, ser.PublicFormat.SubjectPublicKeyInfo
                )
            )
            now = int(time.time())
            claims = dict(
                sub="tester",
                exp=now + 120,
                iat=now,
                aud="uplink",
                iss="https://id.example",
                jti="123",
                client_id="app",
                scope="uplink:read",
            )

            def identity(typ="at+jwt", signer=key, **overrides):
                return uplink.identity(
                    "Bearer "
                    + jwt.encode(
                        claims | overrides,
                        signer,
                        algorithm="RS256",
                        headers={"typ": typ},
                    )
                )

            with patch.dict(
                os.environ,
                dict(
                    UPLINK_AUTH="jwt",
                    UPLINK_ISSUER=claims["iss"],
                    UPLINK_AUDIENCE="uplink",
                    UPLINK_PUBLIC_KEY=str(pem),
                    UPLINK_TOKEN="local",
                ),
                clear=True,
            ):
                self.assertEqual(identity(), ("tester", "reader"))
                self.assertEqual(identity(scope="uplink:write"), ("tester", "writer"))
                self.assertEqual(identity(scope="uplink:admin"), ("tester", "admin"))
                for change in [
                    dict(exp=now - 1),
                    dict(exp=now + 9999),
                    dict(aud="other"),
                    dict(iss="https://other"),
                    dict(scope="admin"),
                    dict(typ="JWT"),
                    dict(
                        signer=rsa.generate_private_key(
                            public_exponent=65537, key_size=2048
                        )
                    ),
                ]:
                    self.assertIsNone(identity(**change))
                self.assertIsNone(uplink.identity("Bearer local"))
                self.assertIsNone(uplink.identity("Basic YWRtaW46cA=="))

            with (
                patch.dict(os.environ, clear=True),
                patch.multiple(
                    uplink, DSN=None, ROOT=Path(d), MIRROR=Path(d) / "mirror"
                ),
            ):
                uplink.init()
                db = uplink.connect()
                self.addCleanup(db.close)
                with db:
                    uplink.providers.update(
                        db,
                        dict(
                            name="oauth",
                            enabled=True,
                            issuer=claims["iss"],
                            audience="uplink",
                            key=pem.read_text(),
                            revision=0,
                        ),
                    )
                self.assertIsNone(identity())
                with db:
                    uplink.policies.change_team(
                        db, dict(action="create", name="ops", members=["oauth/tester"])
                    )
                self.assertEqual(
                    identity(scope="uplink:admin"), ("oauth/tester", "reader")
                )
                self.assertIsNone(identity(aud="wrong"))
