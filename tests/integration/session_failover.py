"""Run inside a disposable cluster while a peer disappears. No POST retries."""

import http.client
import json
import os
import sys
import time


def probe(host, password):
    headers = {"Content-Type": "application/json", "X-Uplink-Login": "1"}
    body = json.dumps({"username": "admin", "password": password})
    started = time.monotonic()
    conn = http.client.HTTPConnection(host, 8080, timeout=10)
    try:
        conn.connect()
        connected = time.monotonic()
        conn.request("POST", "/session", body, headers)
        response = conn.getresponse()
        assert response.status == 200, response.status
        cookie = response.getheader("Set-Cookie", "").split(";")[0]
        csrf = json.loads(response.read())["csrf"]
        assert cookie and csrf
    finally:
        conn.close()
    elapsed = time.monotonic() - started
    print("login", round(connected - started, 3), round(elapsed, 3), flush=True)
    assert elapsed < 10
    for auth, expected in [
        ({"Cookie": cookie, "X-Uplink-Session": csrf}, 200),
        ({}, 401),
    ]:
        conn = http.client.HTTPConnection(host, 8080, timeout=10)
        try:
            conn.request("GET", "/repos", headers=auth)
            response = conn.getresponse()
            response.read()
            assert response.status == expected, response.status
        finally:
            conn.close()


if __name__ == "__main__":
    if os.getenv("UPLINK_DISPOSABLE_DB") != "1" or not __debug__:
        sys.exit("Requires disposable HTTP lab and enabled assertions")
    errors = 0
    for index in range(16):
        start = time.monotonic()
        try:
            probe(sys.argv[1], os.environ["SCALE_PASSWORD"])
        except (
            OSError,
            http.client.HTTPException,
            AssertionError,
            ValueError,
            KeyError,
        ) as exc:
            print(
                "failed",
                index,
                type(exc).__name__,
                exc.args if isinstance(exc, AssertionError) else "",
                flush=True,
            )
            errors += 1
        time.sleep(max(0, 7 - (time.monotonic() - start)))
    print("errors", errors)
    sys.exit(bool(errors))
