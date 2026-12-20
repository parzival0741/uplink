"""Use a temporary TLS listener and a real mirror manifest."""

import io
import json
import os
import ssl
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

from uplink import server as u
from uplink.replicate import push

try:
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
except ImportError:
    x509 = None


@unittest.skipUnless(
    x509 and not u.DSN, "Requires cryptography and disposable SQLite storage"
)
class ReplicaTest(unittest.TestCase):
    def test_peer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            name = x509.Name(
                [x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")]
            )
            now = datetime.now(timezone.utc)
            cert = (
                x509.CertificateBuilder()
                .issuer_name(name)
                .subject_name(name)
                .public_key(key.public_key())
                .serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(minutes=1))
                .not_valid_after(now + timedelta(minutes=30))
                .add_extension(
                    x509.SubjectAlternativeName([x509.DNSName("localhost")]),
                    critical=False,
                )
                .sign(key, hashes.SHA256())
            )
            public = root / "cert.pem"
            private = root / "key.pem"
            public.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
            private.write_bytes(
                key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                )
            )
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.load_cert_chain(public, private)
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.multiple(u, ROOT=root / "src", MIRROR=root / "mirror"),
            ):
                u.init()
                u.configure(["src"], "create")
                u.configure(["src"], "enable")
                digest = u.store(
                    "src", "folder/test.bin", io.BytesIO(b"demo"), 4, {"version": "1"}
                )
                u.replicate()
                folder = u.MIRROR / "src"
            with (
                patch.dict(os.environ, {}, clear=True),
                patch.multiple(u, ROOT=root / "dst", MIRROR=root / "downstream"),
            ):
                u.init()
                u.configure(["dst"], "create")
                u.configure(["dst"], "enable")
                with u.connect() as db:
                    token = u.policies.change(
                        db, dict(action="rotate", repo="dst", revision=0)
                    )
                secret = root / "secret"
                secret.write_text(token["key"])
                with u.LimitedServer(("127.0.0.1", 0), u.Handler) as server:
                    server.socket = context.wrap_socket(server.socket, server_side=True)
                    threading.Thread(target=server.serve_forever, daemon=True).start()
                    url = f"https://localhost:{server.server_port}/receive/dst"
                    try:
                        with self.assertRaises(ssl.SSLCertVerificationError):
                            push(folder, url, secret)
                        push(folder, url, secret, public)
                        push(folder, url, secret, public)
                        self.exercise_jobs(server, public, token["key"])
                        self.assertEqual((u.ROOT / digest).read_bytes(), b"demo")
                        self.assertEqual(u.replicate(), 0)
                        with u.connect() as db:
                            u.policies.change(
                                db, dict(action="revoke", repo="dst", revision=2)
                            )
                        with self.assertRaises(RuntimeError):
                            push(folder, url, secret, public)
                    finally:
                        server.shutdown()

    def exercise_jobs(self, server, ca, receive):
        peer = f"localhost:{server.server_port}"
        os.environ.update(
            UPLINK_REPLICATION_KEY="aa" * 32,
            UPLINK_PRIVATE_ORIGINS=peer,
            UPLINK_PEER_CA=str(ca),
        )
        u.configure(["sending", "pulled"], "create")
        u.store("sending", "space here", io.BytesIO(b"data"), 4, {"test": "value"})
        with u.connect() as db:
            export = u.policies.change(
                db,
                dict(action="rotate", purpose="export", repo="dst", revision=1, days=7),
            )["key"]
            self.assertRaises(
                u.policies.Forbidden,
                u.policies.receiver,
                db,
                "dst",
                "Replica " + export,
            )
            self.assertRaises(
                u.policies.Forbidden,
                u.policies.receiver,
                db,
                "dst",
                "Export " + receive,
                True,
            )
            for direction, repo, key in (
                ("push", "sending", receive),
                ("pull", "pulled", export),
            ):
                data = dict(
                    action="create",
                    repo=repo,
                    direction=direction,
                    origin="https://" + peer,
                    remote="dst",
                    minutes=15,
                    key=key,
                )
                with self.assertRaises(ValueError):
                    u.peers.update(db, data | {"origin": "http://" + peer})
                u.peers.update(db, data)
                db.commit()
                self.assertNotIn(key, json.dumps(u.peers.listing(db)))
                self.assertTrue(u.peers.run_one(u.connect, u.ROOT))
                job = db.execute(
                    "select id,state,detail,revision from peers where repo=?", (repo,)
                ).fetchone()
                self.assertEqual(job[1], "complete", job)
                u.peers.update(db, dict(action="run", id=job[0], revision=job[3]))
                db.commit()
                self.assertTrue(u.peers.run_one(u.connect, u.ROOT))
                detail, revision = db.execute(
                    "select detail,revision from peers where repo=?", (repo,)
                ).fetchone()
                self.assertTrue(detail.startswith("0 copied"), detail)
                u.peers.update(db, dict(action="delete", id=job[0], revision=revision))
                db.commit()
            self.assertEqual(
                db.execute("select count(*) from files where repo='pulled'").fetchone()[
                    0
                ],
                2,
            )
