"""Disposable scale16 PostgreSQL lab only. Run inside a test transfer pod."""

import argparse
import hashlib
import http.client
import json
import math
import os
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from uplink import server


def payload(i):
    return (f"fixture-{i:04d}".encode() * 100)[:1024]


def seed(db, count):
    # One physical blob per repository, many distinct logical records. This
    # fixture targets catalog overhead rather than measuring ingestion speed.
    old = db.execute("select count(*) from files").fetchone()[0]
    if old not in (0, 100000, 1000000) or old > count:
        raise ValueError("Unexpected fixture size")
    if not old and db.execute("select 1 from repos limit 1").fetchone():
        raise ValueError("Fresh catalog required")
    if old == count:
        return
    now = int(time.time())
    db.execute("create temporary table fixture(repo text,digest text) on commit drop")
    with db.cursor().copy("copy fixture from stdin") as rows:
        for i in range(1000):
            data = payload(i)
            digest = hashlib.sha256(data).hexdigest()
            path = Path("data") / digest
            if not path.exists():
                with path.open("xb") as f:
                    f.write(data)
            if path.read_bytes() != data:
                raise RuntimeError("Fixture digest mismatch")
            rows.write_row((f"scale-{i:04d}", digest))
    if not old:
        db.execute("insert into repos select repo,0 from fixture")
        db.execute("insert into formats(repo,kind) select repo,'generic' from fixture")
        db.execute(
            "insert into sources(repo,mode,origin,members) select repo,'hosted','','[]' from fixture"
        )
    db.execute(
        """insert into files select repo,'pkg-'||lpad(n::text,4,'0'),digest,
        '{"team":"scale"}',0 from fixture cross join generate_series(?::int,?::int) n""",
        (old // 1000, count // 1000 - 1),
    )
    db.execute(
        """insert into file_life select repo,path,digest,1024,?,?,0
        from files where path>=?""",
        (now, now, f"pkg-{old // 1000:04d}"),
    )
    db.commit()
    db.execute("analyze files")
    db.execute("analyze repos")
    db.execute("analyze file_life")
    db.commit()


def call(path, headers, body=None):
    conn = http.client.HTTPConnection("lab-web", 8080, timeout=15)
    try:
        conn.request("POST" if body else "GET", path, body, headers)
        reply = conn.getresponse()
        return (
            reply.status,
            reply.read(),
            reply.getheader("Set-Cookie", "").split(";")[0],
        )
    finally:
        conn.close()


def session():
    status, body, cookie = call(
        "/session",
        {"Content-Type": "application/json", "X-Uplink-Login": "1"},
        json.dumps(dict(username="admin", password=os.environ["SCALE_PASSWORD"])),
    )
    if status != 200 or not cookie:
        raise RuntimeError("Complete bootstrap rotation in the isolated lab first")
    return {"Cookie": cookie, "X-Uplink-Session": json.loads(body)["csrf"]}


def measure(n, headers):
    i = (n * 37) % 1000
    repo = f"scale-{i:04d}"
    kind = ("file", "file", "file", "browse", "denied")[n % 5]
    path = (
        "/artifacts?repo=" + repo + "&q=pkg-009"
        if kind == "browse"
        else "/files/" + repo + "/pkg-0000"
    )
    start = time.monotonic()
    try:
        status, data, _ = call(path, {} if kind == "denied" else headers)
        if kind == "denied":
            valid = status == 401
        elif kind == "file":
            valid = status == 200 and data == payload(i)
        else:
            valid = status == 200 and [r[0] for r in json.loads(data)] == [
                f"pkg-{x:04d}" for x in range(90, 100)
            ]
    except (OSError, http.client.HTTPException, ValueError):
        status, valid = 0, False
    return kind, status, valid, round((time.monotonic() - start) * 1000, 2)


def paced(seconds, rate, concurrency):
    """Issue fixed-rate attempts without building an unbounded client backlog."""
    from concurrent.futures import wait, FIRST_COMPLETED

    headers = session()
    start = time.monotonic()
    refresh = start + 3600
    pending = set()
    errors = skipped = 0

    def collect(done):
        nonlocal errors
        for future in done:
            row = future.result()
            print(json.dumps(row), flush=True)
            errors += int(not row[2])
            if not row[2] and (row[1] == 200 or row[0] == "denied"):
                raise RuntimeError("Unexpected content or anonymous access result")

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        for n in range(seconds * rate):
            due = start + n / rate
            time.sleep(max(0, due - time.monotonic()))
            if time.monotonic() >= refresh:
                headers = session()
                refresh = time.monotonic() + 3600
            done, pending = wait(pending, timeout=0, return_when=FIRST_COMPLETED)
            collect(done)
            if len(pending) >= concurrency or time.monotonic() - due > 1 / rate:
                skipped += 1
                continue
            pending.add(pool.submit(measure, n, headers))
        collect(pending)
    time.sleep(max(0, start + seconds - time.monotonic()))
    print(
        json.dumps(
            dict(
                seconds=seconds,
                rate=rate,
                errors=errors,
                skipped=skipped,
                elapsed=round(time.monotonic() - start, 2),
            )
        ),
        flush=True,
    )
    if errors or skipped:
        raise RuntimeError("Unexpected responses or missed scheduled attempts")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("count", type=int, choices=[100000, 1000000])
    parser.add_argument("--requests", type=int, default=200)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument(
        "--seconds",
        type=int,
        default=0,
        help="Use existing fixtures for a fixed-rate run",
    )
    parser.add_argument("--rate", type=int, default=2)
    args = parser.parse_args()
    if (
        os.getenv("UPLINK_DISPOSABLE_DB") != "1"
        or not 0 <= args.seconds <= 86400
        or not 1 <= args.rate <= 200
        or not 1 <= args.concurrency <= 32
        or not 10 <= args.requests <= 10000
    ):
        raise ValueError("Use a disposable lab and bounded load")
    with server.connect() as db:
        if db.info.dbname != "scale16" or server.ROLE != "transfer":
            raise ValueError("Expected scale16 transfer pod")
        if not args.seconds:
            seed(db, args.count)
        counts = [
            db.execute("select count(*) from " + table).fetchone()[0]
            for table in ("repos", "files", "file_life")
        ]
        if args.seconds:
            if counts[0] != 1000 or min(counts[1:]) < args.count:
                raise ValueError("Missing scale fixtures")
        else:
            assert counts == [1000, args.count, args.count], counts
    if args.seconds:
        return paced(args.seconds, args.rate, args.concurrency)
    headers = session()
    status, body, _ = call("/repos?q=scale-099", headers)
    assert status == 200 and len(json.loads(body)) == 10
    start = time.monotonic()
    with ThreadPoolExecutor(args.concurrency) as pool:
        rows = list(pool.map(lambda n: measure(n, headers), range(args.requests)))
    elapsed = time.monotonic() - start
    latencies = sorted(row[3] for row in rows if row[0] != "denied" and row[2])
    print(
        json.dumps(
            dict(
                records=args.count,
                repositories=1000,
                concurrency=args.concurrency,
                elapsed=round(elapsed, 3),
                offered_requests=len(rows),
                successes=len(latencies),
                expected_denials=sum(r[0] == "denied" and r[2] for r in rows),
                errors=sum(not r[2] for r in rows),
                validated_per_second=round(len(latencies) / elapsed, 2),
                latency_ms={
                    f"p{p}": latencies[math.ceil(p * len(latencies) / 100) - 1]
                    for p in [50, 95, 99]
                }
                if latencies
                else {},
                rows=rows,
            )
        )
    )
    if not all(r[2] for r in rows):
        raise RuntimeError("Unexpected status or content")


if __name__ == "__main__":
    main()
