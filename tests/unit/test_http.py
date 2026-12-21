"""A real loopback listener and disposable catalog exercise each Python route."""

import base64
import http.client
import io
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from uplink import http_policy, sessions
from uplink import server as app

PUBLIC = (
    "/theme.js",
    "/tags.js",
    "/storage.js",
    "/replication.js",
    "/policy-editor.js",
    "/backups.js",
    "/monitoring.js",
    "/manage.js",
    "/",
    "/sign-in",
    "/console",
    "/index.css",
    "/signin.css",
    "/index.js",
    "/signin.js",
    "/admin.js",
    "/ready",
)
ADMIN = (
    "/storage",
    "/registry-tags",
    "/replication",
    "/backups",
    "/metrics",
    "/rules",
    "/users",
    "/sources?repo=demo",
    "/policies?repo=demo",
    "/groups",
    "/integrations",
    "/access",
)
READ = (
    "/me",
    "/repos",
    "/artifacts?repo=demo",
    "/inventory?repo=images",
    "/files/demo/readme",
    "/pypi/python/simple/",
)
WRITE = (
    "/storage",
    "/registry-tags",
    "/replication",
    "/backups",
    "/rules",
    "/repos",
    "/users",
    "/policies",
    "/groups",
    "/integrations",
)
PACKAGE = (
    "/maven/java/app.jar",
    "/deb/ubuntu/InRelease",
    "/files/demo/readme",
    "/rpm/os/repodata/repomd.xml",
    "/pypi/python/simple/",
)


class EndpointTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        root = Path(cls.enterClassContext(tempfile.TemporaryDirectory()))
        cls.enterClassContext(
            patch.dict(os.environ, {"UPLINK_TOKEN": "test-only"}, clear=True)
        )
        cls.enterClassContext(
            patch.multiple(
                app, ROOT=root, MIRROR=root / "backup", DSN=None, ROLE="all", LOCAL=True
            )
        )
        app.init()
        for name, kind in (
            ("demo", "generic"),
            ("images", "oci"),
            ("python", "pypi"),
            ("os", "rpm"),
        ):
            app.configure([name], "create", kind=kind)
        app.store("demo", "readme", io.BytesIO(b"original"), 8, {})
        for role in ("reader", "writer"):
            sessions.account(
                app.connect,
                dict(action="save", name=role, role=role, password="test-examples"),
            )
        cls.http = cls.enterClassContext(
            app.LimitedServer(("127.0.0.1", 0), app.Handler)
        )
        thread = threading.Thread(target=cls.http.serve_forever, daemon=True)
        thread.start()
        cls.addClassCleanup(cls.http.shutdown)

    def check(self, method, path, status, role=None, body=None, **headers):
        if role == "admin":
            headers["Authorization"] = "Bearer test-only"
        elif role:
            headers["Authorization"] = (
                "Basic " + base64.b64encode(f"{role}:test-examples".encode()).decode()
            )
        if isinstance(body, dict):
            headers["Content-Type"] = "application/json"
            body = json.dumps(body)
        with self.subTest(method=method, path=path, role=role):
            conn = http.client.HTTPConnection(*self.http.server_address, timeout=5)
            try:
                conn.request(method, path, body, headers)
                response = conn.getresponse()
                data = response.read()
                self.assertEqual(response.status, status)
                self.assertEqual(
                    response.getheader("X-Content-Type-Options"), "nosniff"
                )
                self.assertEqual(response.getheader("Cache-Control"), "no-store")
                self.assertIn(
                    "frame-ancestors", response.getheader("Content-Security-Policy")
                )
                if method == "HEAD":
                    self.assertEqual(data, b"")
                return data
            finally:
                conn.close()

    def test_route_inventory(self):
        # A new route must have an explicit expectation in this test module.
        covered = set(
            PUBLIC
            + ADMIN
            + READ
            + WRITE
            + PACKAGE
            + ("/receive/demo", "/session", "/logout", "/registry-check")
        )
        self.assertEqual(
            {
                url.split("?")[0]
                for url in covered
                if not url.startswith(tuple(http_policy.PREFIXES))
            },
            set(http_policy.ROUTES),
        )
        self.assertEqual(
            {"/" + p.split("/")[1] + "/" for p in PACKAGE + ("/receive/demo",)},
            set(http_policy.PREFIXES),
        )
        for url in covered:
            self.check("DELETE", url, 405)
        self.check("GET", "/unknown", 404)

    def test_anonymous(self):
        for url in PUBLIC:
            self.check("GET", url, 303 if url in ("/", "/console") else 200)
        for url in set(ADMIN + READ + PACKAGE + ("/registry-check",)):
            self.check("GET", url, 401)
        self.check("HEAD", "/registry-check", 401)
        for url in PACKAGE:
            self.check("HEAD", url, 401)
        for url in WRITE + ("/logout",):
            self.check("POST", url, 401, body={})
        self.check("POST", "/session", 400, body={})
        self.check("PUT", "/files/demo/readme", 401, body=b"new")
        self.check("GET", "/receive/demo", 403)
        self.check("PUT", "/receive/demo/file", 403, body=b"bad")

    def test_privileges(self):
        for url in ADMIN:
            self.check("GET", url, 200, "admin")
            for role in ("reader", "writer"):
                self.check("GET", url, 403, role)
        for url in WRITE:
            for role in ("reader", "writer"):
                self.check("POST", url, 403, role, {})
        for url in READ:
            self.check("GET", url, 200, "reader")
        self.check("PUT", "/files/demo/readme", 403, "reader", b"new")
        self.assertEqual(
            self.check("GET", "/files/demo/readme", 200, "reader"), b"original"
        )
        self.check("PUT", "/files/demo/other", 200, "writer", b"ok")
        self.check("HEAD", "/files/demo/other", 200, "reader")
        self.check(
            "POST", "/repos", 403, "admin", {}, **{"Sec-Fetch-Site": "cross-site"}
        )
        self.check(
            "POST",
            "/repos",
            400,
            "admin",
            b"[]",
            **{"Content-Type": "application/json"},
        )
        self.check(
            "GET",
            "/registry-check",
            403,
            "reader",
            **{
                "X-Registry-Method": "PUT",
                "X-Registry-Path": "/v2/images/app/manifests/latest",
            },
        )

    def test_request_boundaries(self):
        for header in ("Authorization", "Content-Length", "Cookie", "X-Uplink-Session"):
            with self.subTest(header=header):
                conn = http.client.HTTPConnection(*self.http.server_address, timeout=5)
                try:
                    conn.putrequest("GET", "/ready")
                    conn.putheader(header, "0")
                    conn.putheader(header, "0")
                    conn.endheaders()
                    self.assertEqual(conn.getresponse().status, 400)
                finally:
                    conn.close()
        self.check("GET", "/ready", 400, **{"Transfer-Encoding": "chunked"})
        self.check("GET", "/ready", 400, **{"Content-Length": "-1"})
        self.check(
            "POST",
            "/groups",
            400,
            "admin",
            b"x" * 65537,
            **{"Content-Type": "application/json"},
        )

    def test_connection_limit(self):
        # Reserve the only slot deterministically instead of racing a slow client.
        with app.LimitedServer(("127.0.0.1", 0), app.Handler, limit=1) as server:
            with server.slots:
                conn = http.client.HTTPConnection(*server.server_address, timeout=5)
                try:
                    conn.request("GET", "/ready")
                    server.handle_request()
                    self.assertEqual(conn.getresponse().status, 503)
                finally:
                    conn.close()

    def test_monitoring_logs(self):
        url = "/metrics?view=logs&filter=cache&repo=demo"
        for role in ("writer", "reader"):
            self.check("GET", url, 403, role)
        self.check("GET", url, 401)
        body = json.loads(self.check("GET", url, 200, "admin"))
        self.assertIn("rows", body)
        self.check("GET", url + "&hours=99", 400, "admin")

    def test_exporter_scope(self):
        with patch.dict(os.environ, {"UPLINK_SCRAPE_TOKEN": "fixture-secret"}):
            auth = {"Authorization": "Bearer fixture-secret"}
            data = self.check("GET", "/metrics?format=prometheus", 200, **auth)
            self.assertIn(b"uplink_requests_5m", data)
            self.assertNotIn(b"readme", data)
            self.check("GET", "/metrics", 401, **auth)
            self.check("GET", "/metrics?view=logs", 401, **auth)
            self.check("GET", "/repos", 401, **auth)
            self.check("GET", "/metrics?format=prometheus", 401)
