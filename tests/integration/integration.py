"""Run from project root with a fresh disposable PostgreSQL database."""

import base64
import http.client
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from playwright.sync_api import sync_playwright

from readiness import wait_for_http, wait_until

if not os.getenv("DATABASE_URL"):
    raise RuntimeError("Set DATABASE_URL to a disposable test database")
servers = []
tmp = tempfile.TemporaryDirectory()


def start(role, port):
    p = subprocess.Popen(
        [sys.executable, "-m", "uplink"],
        cwd=tmp.name,
        env=dict(
            {
                k: v
                for k, v in os.environ.items()
                if k
                not in ("PASSWORD_FILE", "TOKEN_FILE", "UPLINK_TOKEN", "UPLINK_MIRROR")
            },
            UPLINK_ROLE=role,
            UPLINK_REGISTRY_KEY="12" * 32,
            PORT=str(port),
            UPLINK_PASSWORD="temporary",
            UPLINK_SECURE_COOKIE="false",
        ),
    )
    servers.append(p)
    return p


def request(
    port, path, method="GET", body=None, auth="admin:testpassword", expected=200
):
    c = http.client.HTTPConnection("127.0.0.1", port)
    c.request(
        method,
        path,
        body,
        {
            "Authorization": "Basic " + base64.b64encode(auth.encode()).decode(),
            "Content-Type": "application/json",
        },
    )
    r = c.getresponse()
    assert r.status == expected, (path, r.status)
    return r.read()


try:
    api = start("api", 18080)
    first = start("transfer", 18081)
    second = start("transfer", 18082)
    worker = start("worker", 18083)
    combined = start("all", 18084)
    for process, port in (
        (api, 18080),
        (first, 18081),
        (second, 18082),
        (combined, 18084),
    ):
        wait_for_http(process, port)
    c = http.client.HTTPConnection("127.0.0.1", 18080)
    c.request(
        "POST",
        "/session",
        json.dumps(
            dict(username="admin", password="temporary", replacement="testpassword")
        ),
        {"Content-Type": "application/json", "X-Uplink-Login": "1"},
    )
    assert json.loads(c.getresponse().read())["changed"]
    request(18080, "/repos", "POST", '{"action":"create","names":["west","east"]}')
    request(18080, "/repos", "POST", '{"action":"enable","names":["west","east"]}')
    request(
        18080,
        "/users",
        "POST",
        '{"action":"save","name":"qa","password":"testing-test","role":"reader"}',
    )
    api.terminate()
    api.wait()
    for name in ["west", "east"]:
        path = "/files/" + name + "/hello"
        request(18081, path, "PUT", b"abc")
        assert request(18082, path, auth="qa:testing-test") == b"abc"
        request(18082, path, "PUT", b"bad", auth="qa:testing-test", expected=403)
    wait_until(
        worker,
        "both mirrored manifests",
        lambda: len(list(Path(tmp.name).glob("data/mirror/*/*.json"))) == 2,
    )
    print("transfer OK")
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        page = b.new_page()
        page.set_default_timeout(4500)
        page.on("pageerror", lambda e: print(e))

        page.goto("http://127.0.0.1:18084/")

        page.fill("#user", "admin")
        page.fill("#pass", "testpassword")
        page.click("#submit")

        def click(label):
            page.get_by_role("button", name=label, exact=True).click()

        click("+ Create repositories")
        page.fill("#names", "demo")
        click("Create")
        page.get_by_role("button", name="demo", exact=True).wait_for()
        page.click("#groups")
        click("+ New group")
        page.fill("#team", "quality")
        click("+ Add member")
        page.fill("#people input", "qa")
        click("Save group")
        page.get_by_text("quality", exact=True).wait_for()
        page.click("#policies")
        page.locator("tr", has_text="demo").get_by_text("Edit policy").click()
        page.select_option("#scope", "restricted")
        click("+ Add permission")
        page.select_option("#grants select:first-child", "Group")
        page.fill("#grants input", "quality")
        click("Save policy")
        page.locator("tr", has_text="demo").get_by_text("Restricted").wait_for()
        page.locator("tr", has_text="demo").get_by_text("Edit policy").click()
        page.locator("#grants input").wait_for()
        assert page.input_value("#grants input") == "quality"
        page.get_by_text("Issue key", exact=True).first.click()
        page.click("#approveChange")
        page.locator("#editor code").wait_for()
        click("Done")
        click("+ New policy")
        page.fill("#policyName", "read-demo")
        page.select_option("#ruleKind", "generic")
        page.locator("#principals label", has_text="quality").click()
        page.fill("#repoQuery", "demo")
        click("Select matches")
        click("Save named policy")
        page.get_by_text("read-demo", exact=True).wait_for()
        page.get_by_text("Read only", exact=True).wait_for()
        page.click("#storage")
        page.get_by_role("button", name="Edit safeguards").wait_for()
        click("Registry tags")
        page.get_by_text("Create a hosted OCI repository", exact=False).or_(
            page.get_by_label("OCI repository")
        ).first.wait_for()
        page.click("#metrics")
        page.locator(".chart").first.wait_for()
        page.click("#backups")
        page.get_by_text("Storage required", exact=True).wait_for()
        page.click("#integrations")
        page.get_by_text("LDAP over TLS").wait_for()
        page.click("#repos")
        click("+ Create repositories")
        page.fill("#names", "registry-lab")
        page.select_option("#kind", "oci")
        page.select_option("#mode", "remote")
        page.fill("#origin", "https://example.org/team/")
        page.select_option("#credentialAction", "replace")
        page.fill("#registryUser", "test-reader")
        page.fill("#registrySecret", "test-only-token")
        page.check("#offline")
        click("Create")
        page.locator("tr", has_text="registry-lab").get_by_role(
            "button", name="Settings", exact=True
        ).click()
        assert page.input_value("#registrySecret") == ""
        assert page.input_value("#credentialAction") == "keep"
        click("Cancel")
        response = request(18084, "/sources?repo=registry-lab")
        assert (
            json.loads(response)["credentialSet"] and b"test-only-token" not in response
        )
        request(
            18081,
            "/registry-tags?repo=registry-lab",
            auth="qa:testing-test",
            expected=403,
        )
        click("+ Create repositories")
        page.fill("#names", "python-lab")
        page.select_option("#kind", "pypi")
        click("Create")
        page.locator("tr", has_text="python-lab").get_by_text("Python · pip").wait_for()
        click("demo")
        click("↑ Upload artifact")
        page.set_input_files(
            "#file",
            {"name": "alpha.txt", "mimeType": "text/plain", "buffer": b"file test"},
        )
        click("+ Add property")
        page.get_by_placeholder("Key", exact=True).fill("release")
        page.get_by_placeholder("Value", exact=True).fill("v1")
        click("Upload")
        page.get_by_text("release = v1").wait_for()
        with page.expect_download() as d:
            page.get_by_text("Download", exact=True).click()
        assert d.value.path().read_bytes() == b"file test"
        page.click("#users")
        click("+ New user")
        page.fill("#username", "demo-user")
        page.fill("#password", "sample-strong-test")
        click("Save")
        page.get_by_text("demo-user", exact=True).wait_for()
        page.locator("tr", has_text="demo-user").get_by_text("Disable").click()
        page.click("#approveChange")
        page.get_by_text("demo-user", exact=True).wait_for(state="hidden")
        print("browser OK")
finally:
    for p in servers:
        p.terminate()
        p.wait()
