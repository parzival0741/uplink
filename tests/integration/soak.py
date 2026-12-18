"""Bounded lab-only TLS workload with defensive access assertions.

Use disposable repositories and accounts as described in docs/VERIFICATION.md.
"""

import argparse
import base64
import concurrent.futures
import hashlib
import http.client
import json
import os
import ssl
import time
from collections import Counter
from pathlib import Path


def payload(n):
    return hashlib.sha256(str(n).encode()).digest() * (1 + n % 128)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--seconds", type=int, default=7200)
    p.add_argument("--seed", action="store_true")
    p.add_argument("--verify", action="store_true")
    args = p.parse_args()
    host = os.environ.get("UPLINK_TEST_HOST", "localhost")
    port = int(os.environ.get("UPLINK_TEST_PORT", "19443"))
    ctx = ssl.create_default_context(cafile=os.environ["UPLINK_TEST_CA"])
    credentials = Path(os.environ["UPLINK_TEST_PASSWORD_FILE"]).read_text().strip()

    def request(method, path, user="consumer", body=None, expect=200, compare=None):
        conn = http.client.HTTPSConnection(host, port, context=ctx, timeout=15)
        try:
            headers = {"User-Agent": "Uplink verification"}
            if user:
                headers["Authorization"] = (
                    "Basic "
                    + base64.b64encode(f"{user}:{credentials}".encode()).decode()
                )
            conn.request(method, path, body, headers)
            response = conn.getresponse()
            raw = response.read()
            if response.status != expect:
                raise RuntimeError(str(response.status))
            if compare is not None and raw != compare:
                raise RuntimeError("mismatch")
            if path == "/repos" and {r[0] for r in json.loads(raw)} != {
                "prod-docker",
                "prod-docker-internal",
                "prod-docker-external",
            }:
                raise RuntimeError("unexpected repos")
        finally:
            conn.close()

    def seed(n):
        for attempt in range(4):
            try:
                return write_and_verify(n)
            except (ConnectionError, TimeoutError):
                if attempt == 3:
                    raise
                time.sleep(1)

    def write_and_verify(n):
        path = f"/files/load/fixture/{n:04d}.bin"
        if args.seed:
            request("PUT", path, "publisher", payload(n))
        request("GET", path, compare=payload(n))

    with concurrent.futures.ThreadPoolExecutor(4) as pool:
        if args.seed or args.verify:
            list(pool.map(seed, range(1000)))
            print(json.dumps({"verified": 1000, "seeded": args.seed}), flush=True)
        start = time.monotonic()

        def task(n):
            kind = n % 25
            idx = n * 107 % 1000
            path = f"/files/load/fixture/{idx:04d}.bin"
            before = time.monotonic()
            label = "read"
            try:
                if kind == 0:
                    label = "anonymous"
                    request("GET", path, None, expect=401)
                elif kind == 1:
                    label = "restricted"
                    request("GET", path, "scanner", expect=403)
                elif kind == 2:
                    label = "reader"
                    request("PUT", "/files/load/forbidden", "consumer", b"denied", 403)
                elif kind == 3:
                    label = "policy"
                    request("GET", "/repos", "scanner")
                elif kind == 4:
                    label = "write"
                    request(
                        "PUT",
                        f"/files/load/churn/{n % 67}.bin",
                        "publisher",
                        payload(n),
                    )
                elif kind == 5:
                    label = "metadata"
                    request("GET", "/artifacts?repo=load")
                elif kind == 6:
                    label = "registry"
                    request("GET", "/v2/hidden/demo/tags/list", "scanner", expect=403)
                elif kind == 7:
                    label = "package"
                    request("GET", "/pypi/python/simple/")
                else:
                    request("GET", path, compare=payload(idx))
                return label, round((time.monotonic() - before) * 1000), None
            except Exception as e:
                return label, 0, type(e).__name__ + ":" + str(e)[:64]

        n = 0
        while time.monotonic() - start < args.seconds:
            t = time.monotonic()
            latency = []
            errors = Counter()
            counts = Counter()
            width = 1 + int((t - start) // 600) % 4
            while time.monotonic() - t < 60 and time.monotonic() - start < args.seconds:
                cycle = time.monotonic()
                for name, ms, error in pool.map(task, range(n, n + width)):
                    counts[name] += 1
                    if error:
                        errors[name + " " + error] += 1
                    else:
                        latency.append(ms)
                n += width
                time.sleep(max(0, 0.32 - (time.monotonic() - cycle)))
            latency.sort()

            def pct(x):
                return latency[int(x * (len(latency) - 1))] if latency else None

            print(
                json.dumps(
                    dict(
                        utc=int(time.time()),
                        elapsed=round(time.monotonic() - start, 2),
                        seconds=round(time.monotonic() - t, 2),
                        concurrency=width,
                        counts=counts,
                        errors=errors,
                        p50=pct(0.5),
                        p95=pct(0.95),
                        p99=pct(0.99),
                    )
                ),
                flush=True,
            )


if __name__ == "__main__":
    main()
