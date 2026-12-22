"""Run against an isolated local SQLite catalog. Requires Playwright Chromium."""

import base64
import http.client
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from playwright.sync_api import sync_playwright
from readiness import wait_for_http


def run():
    port = 18767
    base = f"http://127.0.0.1:{port}"

    def basic(password):
        c = http.client.HTTPConnection("127.0.0.1", port)
        c.request(
            "GET",
            "/repos",
            headers={
                "Authorization": "Basic "
                + base64.b64encode(("admin:" + password).encode()).decode()
            },
        )
        return c.getresponse().status

    with tempfile.TemporaryDirectory() as tmp, sync_playwright() as pw:
        proc = subprocess.Popen(
            [sys.executable, "-m", "uplink"],
            cwd=tmp,
            env={
                "PYTHONPATH": str(Path("backend/src").resolve()),
                "UPLINK_PASSWORD": "password",
                "PORT": str(port),
                "UPLINK_SECURE_COOKIE": "false",
            },
        )
        try:
            browser = pw.chromium.launch()
            wait_for_http(proc, port)
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(5000)

            def login(p, secret):
                p.fill("#user", "admin")
                p.fill("#pass", secret)
                p.click("#submit")

            page.goto(base + "/console?next=https://invalid.example")
            assert page.url == base + "/sign-in"
            page.select_option("#theme", "dark")
            page.reload()
            assert page.input_value("#theme") == "dark"
            assert basic("password") == 401
            # No credential replay or authenticated state on a broken route.
            attempts = []

            def session_failure(status):
                def intercept(route):
                    attempts.append(route.request.method)
                    if status:
                        route.fulfill(status=status, body="")
                    else:
                        route.abort()

                return intercept

            for status, message in [
                (503, "service unavailable"),
                (429, "Too many attempts"),
                (401, "Check your credentials"),
                (0, "service unavailable"),
            ]:
                intercept = session_failure(status)
                page.route("**/session", intercept)
                login(page, "password")
                page.get_by_text(message, exact=False).wait_for()
                assert attempts == ["POST"]
                assert not context.cookies()
                assert page.url == base + "/sign-in"
                assert page.locator("#submit").is_enabled()
                page.unroute("**/session", intercept)
                attempts.clear()
            login(page, "password")
            page.locator("#fresh").wait_for()
            assert not context.cookies()
            page.fill("#fresh", "new-test-password")
            page.fill("#confirm", "new-test-password")
            intercept = session_failure(0)
            page.route("**/session", intercept)
            page.click("#submit")
            page.get_by_text("Update unconfirmed", exact=False).wait_for()
            assert attempts == ["POST"]
            assert not context.cookies()
            page.unroute("**/session", intercept)
            page.click("#submit")
            page.get_by_text("Password updated.", exact=False).wait_for()
            assert basic("password") == 401
            assert basic("new-test-password") == 200
            login(page, "new-test-password")
            page.wait_for_url(base + "/console")
            assert page.input_value("#theme") == "dark"
            page.locator("#release").wait_for()
            assert page.inner_text("#release").startswith("Uplink v")
            with sqlite3.connect(Path(tmp) / "data/index.db") as db:
                now = int(time.time())
                db.execute(
                    "insert into backup_jobs values ('fixture',?,?,'failed','daily',0,'Insufficient backup space')",
                    (now - 31, now),
                )
                db.execute(
                    "insert into observations values(?,?,?,?,?,?,?,?,?)",
                    (now, "admin", "web", "GET", "/repos", 200, 45, 512, None),
                )
            page.click("#metrics")
            page.locator(".chartHit").first.hover()
            assert page.locator(".chart rect.highlight").count() == 1
            page.get_by_role("button", name="View 5xx logs").click()
            assert page.get_by_label("Activity", exact=True).input_value() == "5xx"
            page.click("#backups")
            page.get_by_role("button", name="View backup logs").click()
            page.locator(".backupEvent summary").click()
            page.locator(".backupEvent").get_by_text(
                "Insufficient backup space"
            ).wait_for()
            page.get_by_role("button", name="Reset filters").click()
            page.locator(".logrow:not(.backupEvent) summary").first.click()
            page.locator(".logrow[open]").get_by_text("Request", exact=True).wait_for()
            page.get_by_label("Search logs").fill("Insufficient backup")
            page.get_by_label("Search logs").press("Enter")
            page.get_by_text("1 event", exact=True).wait_for()
            assert page.locator(".backupEvent").count() == 1
            page.click("#repos")
            page.select_option("#theme", "light")
            page.click("#add")
            page.fill("#names", "forbidden")
            other = context.new_page()
            other.goto(base + "/")
            assert other.input_value("#theme") == "light"
            login(other, "new-test-password")
            other.wait_for_url(base + "/console")
            page.click("#editor .primary")
            page.wait_for_url(base + "/sign-in")
            with sqlite3.connect(Path(tmp) / "data/index.db") as db:
                assert not db.execute("select * from repos").fetchall()
                db.execute("update sessions set touched=0")
            other.click("#add")
            other.fill("#names", "expired")
            other.click("#editor .primary")
            other.wait_for_url(base + "/sign-in")
            with sqlite3.connect(Path(tmp) / "data/index.db") as db:
                assert not db.execute("select * from repos").fetchall()
            login(other, "new-test-password")
            other.click("#logout")
            other.wait_for_url(base + "/sign-in")
            other.goto(base + "/console")
            assert other.url == base + "/sign-in"
            print(
                "PASS rotation, fixed redirects, session replacement, expiration and logout"
            )
        finally:
            proc.terminate()
            proc.wait()


if __name__ == "__main__":
    run()
