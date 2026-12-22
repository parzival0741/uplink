"""Real browser, two TLS origins and a disposable authorization-code issuer."""

import base64
import hashlib
import ipaddress
import json
import os
import secrets
import ssl
import threading
import time
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode, urlsplit

import jwt
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from playwright.sync_api import sync_playwright
from uplink import oidc
from uplink import server as app


def fixture_tls(root):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(hours=1))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            False,
        )
        .sign(key, hashes.SHA256())
    )
    pem = serialization.Encoding.PEM
    crt = root / "localhost.crt"
    crt.write_bytes(cert.public_bytes(pem))
    private = root / "localhost.key"
    private.write_bytes(
        key.private_bytes(
            pem, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(crt, private)
    os.environ["SSL_CERT_FILE"] = str(crt)
    spki = key.public_key().public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return context, base64.b64encode(hashlib.sha256(spki).digest()).decode()


class Issuer(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        if self.server.outage:
            return self.send_error(503)
        origin = self.server.origin
        path = urlsplit(self.path)
        if path.path == "/.well-known/openid-configuration":
            return self.reply(
                {
                    "issuer": origin,
                    "authorization_endpoint": origin + "/authorize",
                    "token_endpoint": origin + "/token",
                    "jwks_uri": origin + "/keys",
                }
            )
        if path.path == "/keys":
            return self.reply(
                {
                    "keys": [
                        jwt.algorithms.RSAAlgorithm.to_jwk(
                            self.server.key.public_key(), as_dict=True
                        )
                        | {"kid": "current"}
                    ]
                }
            )
        if path.path != "/authorize":
            return self.send_error(404)
        p = parse_qs(path.query)
        assert p["redirect_uri"] == [self.server.redirect]
        assert p["code_challenge_method"] == ["S256"]
        assert p["response_mode"] == ["fragment"]
        code = secrets.token_urlsafe()
        self.server.codes[code] = p
        state = p["state"][0] if not self.server.bad_state else "incorrect"
        self.send_response(302)
        self.send_header(
            "Location",
            self.server.redirect
            + "#"
            + urlencode({"code": code, "state": state, "iss": origin}),
        )
        self.end_headers()

    def do_POST(self):
        assert self.path == "/token"
        params = parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())
        flow = self.server.codes.pop(params["code"][0])
        assert flow["code_challenge"] == [oidc.challenge(params["code_verifier"][0])]
        assert flow["client_id"] == params["client_id"] == ["demo"]
        assert flow["redirect_uri"] == params["redirect_uri"]
        now = int(time.time())
        claims = {
            "sub": "alice",
            "iss": self.server.origin,
            "nonce": flow["nonce"][0],
            "aud": "demo",
            "iat": now,
            "exp": now + 120,
            "scope": "uplink:admin",
        }
        token = jwt.encode(
            claims, self.server.key, algorithm="RS256", headers={"kid": "current"}
        )
        self.reply({"id_token": token})


def run():
    with ExitStack() as stack:
        root = Path(stack.enter_context(TemporaryDirectory()))
        stack.enter_context(
            patch.dict(
                os.environ,
                UPLINK_PASSWORD="password",
                UPLINK_AUTH="local",
                UPLINK_SECURE_COOKIE="true",
            )
        )
        stack.enter_context(
            patch.multiple(
                app, ROOT=root / "data", MIRROR=root / "mirror", DSN=None, ROLE="all"
            )
        )
        tls, pin = fixture_tls(root)
        server = stack.enter_context(app.LimitedServer(("127.0.0.1", 0), app.Handler))
        server.tls = tls
        issuer = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Issuer))
        issuer.socket = tls.wrap_socket(issuer.socket, server_side=True)
        issuer.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        issuer.codes = {}
        issuer.outage = True
        issuer.bad_state = True
        issuer.origin = f"https://localhost:{issuer.server_port}"
        base = f"https://127.0.0.1:{server.server_port}"
        issuer.redirect = base + "/sign-in"
        os.environ.update(
            UPLINK_OIDC_ISSUER=issuer.origin,
            UPLINK_OIDC_ORIGIN=base,
            UPLINK_PRIVATE_ORIGINS=f"localhost:{issuer.server_port}",
        )
        app.init()
        for service in (issuer, server):
            threading.Thread(target=service.serve_forever, daemon=True).start()
            stack.callback(service.shutdown)
        pw = stack.enter_context(sync_playwright())
        browser = pw.chromium.launch(
            args=["--ignore-certificate-errors-spki-list=" + pin]
        )
        stack.callback(browser.close)
        admin = browser.new_page()
        admin.set_default_timeout(6000)
        admin.goto(issuer.redirect)
        assert admin.locator("#oidc").is_hidden()
        admin.fill("#user", "admin")
        admin.fill("#pass", "password")
        admin.click("#submit")
        password = secrets.token_urlsafe()
        admin.fill("#fresh", password)
        admin.fill("#confirm", password)
        admin.click("#submit")
        admin.fill("#user", "admin")
        admin.fill("#pass", password)
        admin.click("#submit")
        admin.click("#integrations")
        card = admin.locator(".admincard").filter(has_text="OpenID Connect")
        card.get_by_text("Configure").click()
        admin.fill("#clientId", "demo")
        admin.check("#oidcEnabled")
        admin.click("#editor .primary")
        card.get_by_text("Enabled").wait_for()
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.goto(issuer.redirect)
        page.click("#oidc")
        page.get_by_text("OpenID Connect unavailable", exact=False).wait_for()
        assert not page.context.cookies()
        issuer.outage = False
        page.click("#oidc")
        page.get_by_text("Invalid sign-in response", exact=False).wait_for()
        assert page.url == issuer.redirect and not page.context.cookies()
        issuer.bad_state = False
        page.click("#oidc")
        page.get_by_text("Sign-in denied", exact=False).wait_for()
        assert not page.context.cookies()
        admin.click("#groups")
        admin.get_by_text("+ New group").click()
        admin.fill("#team", "readers")

        def enroll():
            admin.get_by_text("+ Add OpenID subject").click()
            admin.get_by_label("OpenID subject", exact=True).fill("alice")
            admin.click("#editor .primary")
            admin.get_by_text(
                oidc.deployment()["prefix"] + "alice", exact=True
            ).wait_for()

        enroll()
        for _ in range(2):
            issuer.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
            page.goto(issuer.redirect)
            page.click("#oidc")
            page.wait_for_url(base + "/console")
            page.locator("#logout").wait_for()
            with closing(app.connect()) as db:
                assert db.execute(
                    "select role from sessions where name like 'oidc/%'"
                ).fetchall() == [("reader",)]
        admin.get_by_role("button", name="Edit members", exact=True).click()
        admin.get_by_label("Remove row").click()
        admin.click("#editor .primary")
        admin.get_by_text("No members", exact=True).wait_for()
        admin.get_by_role("button", name="Edit members", exact=True).click()
        enroll()
        page.reload()
        page.wait_for_url(issuer.redirect)
        admin.click("#integrations")
        page.click("#oidc")
        page.wait_for_url(base + "/console")
        card.get_by_text("Configure").click()
        admin.uncheck("#oidcEnabled")
        admin.click("#editor .primary")
        card.get_by_text("Off", exact=True).wait_for()
        page.reload()
        page.wait_for_url(issuer.redirect)
        assert page.locator("#oidc").is_hidden()
        print(
            "PASS OIDC setup, state rejection, enrollment, PKCE, rotating JWKS and session revocation"
        )


if __name__ == "__main__":
    run()
