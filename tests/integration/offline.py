"""End-to-end packages test with a disposable TLS upstream and cold clients."""

import base64
import hashlib
import http.client
import json
import os
import shutil
import ssl
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from playwright.sync_api import sync_playwright

os.environ.update(UPLINK_SECURE_COOKIE="false", UPLINK_PASSWORD="temporary")
from uplink import indexes, telemetry
from uplink import server as u


def tls(root):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(x509.NameOID.COMMON_NAME, "localhost")])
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
    os.environ["SSL_CERT_FILE"] = str(public)
    return context


external, internal, wheel, private = map(Path, sys.argv[1:])
assert (not u.DSN or os.getenv("UPLINK_DISPOSABLE_DB") == "1") and u.LOCAL
with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    upstream = root / "origin"
    remote = upstream / "rpm"
    remote.mkdir(parents=True)
    shutil.copy(external, remote)
    subprocess.run(["createrepo_c", "--no-database", str(remote)], check=True)
    project = upstream / "simple" / "packaging"
    project.mkdir(parents=True)
    shutil.copy(wheel, project)
    sha = hashlib.sha256(wheel.read_bytes()).hexdigest()
    (project / "index.html").write_text(
        f'<a href="{wheel.name}#sha256={sha}">{wheel.name}</a>'
    )
    origin = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(SimpleHTTPRequestHandler, directory=str(upstream))
    )
    origin.socket = tls(root).wrap_socket(origin.socket, server_side=True)
    thread = threading.Thread(target=origin.serve_forever, daemon=True)
    thread.start()
    site = f"localhost:{origin.server_port}"
    os.environ["UPLINK_PRIVATE_ORIGINS"] = site
    u.ROOT = root / "catalog"
    u.init()
    telemetry.start(u.connect, "all")
    server = u.LimitedServer(("127.0.0.1", 0), u.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = f"127.0.0.1:{server.server_port}"

    def req(path, body=None, status=200):
        c = http.client.HTTPConnection(host)
        c.request(
            "POST" if isinstance(body, dict) else "PUT" if body else "GET",
            path,
            json.dumps(body) if isinstance(body, dict) else body,
            {
                "Authorization": "Basic "
                + base64.b64encode(b"admin:test-password").decode(),
                "Content-Type": "application/json",
                "X-Uplink-Login": "1",
            },
        )
        r = c.getresponse()
        data = r.read()
        assert r.status == status, (r.status, path, data[:200])
        return data

    req(
        "/session",
        dict(username="admin", password="temporary", replacement="test-password"),
    )
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(6000)
        page.on("pageerror", lambda err: print(err))
        page.goto("http://" + host + "/")
        page.fill("#user", "admin")
        page.fill("#pass", "test-password")
        page.click("#submit")
        for kind in ["rpm", "pypi"]:
            for mode in ["hosted", "remote", "virtual"]:
                name = kind + "-" + mode
                page.click("#add")
                page.fill("#names", name)
                page.select_option("#kind", kind)
                page.select_option("#mode", mode)
                if mode == "remote":
                    page.fill(
                        "#origin",
                        "https://" + site + ("/rpm/" if kind == "rpm" else "/simple/"),
                    )
                if mode == "virtual":
                    page.get_by_text(
                        "+ " + kind + "-remote · remote", exact=True
                    ).click()
                    page.get_by_text(
                        "+ " + kind + "-hosted · hosted", exact=True
                    ).click()
                page.click("#editor .primary")
                page.get_by_role("button", name=name, exact=True).wait_for()
        page.locator("tr", has_text="rpm-virtual").get_by_text("Settings").click()
        assert "rpm-hosted" in page.input_value("#members")
        page.get_by_text("Save settings", exact=True).click()
        page.locator("#modal").wait_for(state="hidden")
        page.wait_for_load_state("networkidle")
        if os.getenv("UPLINK_TEST_CAPTURE"):
            page.screenshot(path=os.environ["UPLINK_TEST_CAPTURE"], full_page=True)
        page.click("#metrics")
        page.get_by_role("button", name="Logs", exact=True).click()
        page.get_by_label("Repository", exact=True).select_option("rpm-remote")
        page.locator(".loginfo > summary").click()
        page.get_by_text("Check RPM metadata", exact=True).click()
        page.locator(".logrow", has_text="Metadata downloaded").first.locator(
            "summary"
        ).click(timeout=12000)
        page.locator(".decision", has_text="Metadata downloaded").first.wait_for(
            timeout=12000
        )
        page.get_by_text("Overview", exact=True).click()
        browser.close()
    req("/files/rpm-hosted/" + internal.name, internal.read_bytes())
    req("/files/pypi-hosted/" + private.name, private.read_bytes())
    req("/files/pypi-remote/" + private.name, private.read_bytes(), 403)
    req("/files/rpm-virtual/" + external.name, external.read_bytes(), 403)
    req(
        "/repos",
        dict(
            action="create",
            kind="rpm",
            mode="virtual",
            names=["mix"],
            members=["pypi-remote"],
        ),
        400,
    )
    req(
        "/repos",
        dict(
            action="create",
            kind="pypi",
            mode="remote",
            names=["bad"],
            origin="http://invalid.example/",
        ),
        400,
    )
    req(
        "/repos",
        dict(
            action="create",
            kind="pypi",
            mode="remote",
            names=["bad"],
            origin="https://user:pass@invalid.example/",
        ),
        400,
    )
    req(
        "/repos",
        dict(
            action="settings",
            names=["rpm-virtual"],
            mode="virtual",
            members=["rpm-hosted"],
            revision=0,
        ),
        409,
    )
    # Verify that a corrupt response cannot poison a cache path.
    (project / wheel.name).write_bytes(b"corrupt")
    req("/files/pypi-virtual/" + wheel.name, status=502)
    assert not json.loads(req("/artifacts?repo=pypi-remote"))
    shutil.copy(wheel, project)
    netrc = root / "auth"
    netrc.write_text("machine 127.0.0.1 login admin password test-password\n")
    netrc.chmod(0o600)
    for phase in ("online", "offline"):
        dest = root / phase
        dest.mkdir()
        if phase == "offline":
            origin.shutdown()
            origin.server_close()
            thread.join()
            indexes.TTL = 0
            # Start a fresh HTTP listener over the same catalog and storage.
            server.shutdown()
            server.server_close()
            server = u.LimitedServer(("127.0.0.1", int(host.split(":")[1])), u.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
        print("Running", phase, flush=True)
        subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "download",
                "--no-deps",
                "--no-input",
                "--disable-pip-version-check",
                "--no-cache-dir",
                "--index-url",
                f"http://{host}/pypi/pypi-virtual/simple/",
                "-d",
                str(dest),
                "packaging==25.0",
                "idna==3.10",
            ],
            env=dict(
                os.environ,
                NETRC=str(netrc),
                PIP_CONFIG_FILE=os.devnull,
                PIP_EXTRA_INDEX_URL="",
            ),
            check=True,
        )
        conf = dest / "dnf.conf"
        conf.write_text(
            f"[main]\nreposdir={dest}\ncachedir={dest}/cache\nlogdir={dest}\n[lab]\nname=lab\nbaseurl=http://{host}/rpm/rpm-virtual/\nusername=admin\npassword=test-password\n"
        )
        subprocess.run(
            [
                "dnf",
                "-c",
                str(conf),
                "--repo=lab",
                "--refresh",
                "download",
                "--destdir=" + str(dest),
                "liburing",
                "libbpf",
            ],
            check=True,
        )
        for f in (external, internal, wheel, private):
            assert (dest / f.name).read_bytes() == f.read_bytes()
            print(phase, f.name, hashlib.sha256(f.read_bytes()).hexdigest())
    assert len(json.loads(req("/artifacts?repo=rpm-virtual"))) == 2
    req(
        "/repos",
        dict(
            action="settings",
            names=["rpm-remote"],
            mode="remote",
            origin="https://" + site + "/rpm/",
            offline=True,
            revision=0,
        ),
    )
    req(
        "/policies",
        dict(
            action="policy", repo="rpm-hosted", restricted=True, grants={}, revision=0
        ),
    )
    req(
        "/users",
        dict(action="save", name="reader", role="reader", password="reader-password"),
    )
    c = http.client.HTTPConnection(host)
    c.request(
        "GET",
        "/rpm/rpm-virtual/repodata/repomd.xml",
        headers={
            "Authorization": "Basic "
            + base64.b64encode(b"reader:reader-password").decode()
        },
    )
    assert c.getresponse().status == 403
    import time

    for _ in range(12):
        rows = json.loads(req("/metrics?view=logs&filter=cache&repo=rpm-remote"))[
            "rows"
        ]
        events = {e[1] for row in rows for e in row[8]}
        if {"miss", "stored", "hit", "fallback"} <= events:
            break
        time.sleep(0.5)
    assert {"miss", "stored", "hit", "fallback"} <= events, events
    server.shutdown()
    print("PASS virtual clients, cold caches, member access")
