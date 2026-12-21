"""Batch completed HTTP observations. Telemetry loss must not stop transfers."""

from uplink import activity
import os
import queue
import threading
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

SCHEMA = """
create table if not exists observations(ts bigint,actor text,client text,method text,path text,status integer,ms integer,bytes bigint);
create index if not exists observations_ts on observations(ts);
create table if not exists samples(ts bigint,pod text,role text,used bigint,capacity bigint,cpu bigint,drops bigint);
create index if not exists samples_ts on samples(ts);
"""
pending = queue.Queue(5000)
lost = 0


def observe(h, started):
    global lost
    try:
        decisions = activity.finish()
        path = urlsplit(h.path).path
        if path in ("/ready", "/metrics"):
            return
        method = h.command
        if path == "/registry-check":
            path = urlsplit(h.headers.get("X-Registry-Path", "")).path
            method = "OCI " + h.headers.get("X-Registry-Method", "")[:8]
        agent = h.headers.get("User-Agent", "").lower()
        client = next(
            (
                x
                for x in (
                    "pip",
                    "podman",
                    "docker",
                    "helm",
                    "containerd",
                    "apt",
                    "java",
                    "maven",
                    "dnf",
                    "curl",
                    "mozilla",
                )
                if x in agent
            ),
            "other",
        )
        pending.put_nowait(
            (
                int(time.time()),
                getattr(h, "user", "anonymous"),
                client,
                method,
                path[:1024],
                getattr(h, "status", 500),
                int((time.monotonic() - started) * 1000),
                getattr(h, "sent_bytes", 0),
                decisions,
            )
        )
    except (ValueError, queue.Full, AttributeError):
        lost += 1


def resource(name):
    try:
        return Path("/sys/fs/cgroup", name).read_text().strip()
    except OSError:
        return "0"


def sample(db, role):
    def number(s):
        return int(s) if s.isdigit() else 0

    used = number(resource("memory.current"))
    mem = dict(
        row.split()
        for row in resource("memory.stat").splitlines()
        if len(row.split()) == 2
    )
    cpu = dict(
        row.split()
        for row in resource("cpu.stat").splitlines()
        if len(row.split()) == 2
    )
    db.execute(
        "insert into samples values(?,?,?,?,?,?,?)",
        (
            int(time.time()),
            os.getenv("HOSTNAME", "local"),
            role,
            max(0, used - int(mem.get("inactive_file", 0))),
            number(resource("memory.max")),
            int(cpu.get("usage_usec", 0)),
            lost,
        ),
    )


def flush(connect, role):
    global lost
    last = pruned = 0
    while True:
        time.sleep(3)
        batch = []
        while not pending.empty() and len(batch) < 2000:
            batch.append(pending.get_nowait())
        now = int(time.time())
        if not batch and now - last < 15:
            continue
        try:
            with closing(connect()) as db, db:
                if batch:
                    mark = "%s" if hasattr(db, "pgconn") else "?"
                    db.cursor().executemany(
                        "insert into observations values(" + ",".join([mark] * 9) + ")",
                        batch,
                    )
                if now - last >= 15:
                    sample(db, role)
                    last = now
                if role in ("all", "worker", "maintenance") and now - pruned > 300:
                    db.execute("delete from observations where ts<?", (now - 86400,))
                    db.execute("delete from samples where ts<?", (now - 86400,))
                    pruned = now
        except Exception as exc:
            lost += len(batch)
            print("Telemetry unavailable", type(exc).__name__, flush=True)


def start(connect, role):
    threading.Thread(target=flush, args=(connect, role), daemon=True).start()


def dashboard(db, hours):
    if hours not in (1, 3, 6, 24):
        raise ValueError
    step = hours * 60
    since = int(time.time()) - 3600 * hours
    series = db.execute(
        """select ts/? as bucket,count(*),sum(case when status>=400 then 1 else 0 end),
      cast(sum(bytes) as bigint),sum(ms),max(ms),sum(case when status>=500 then 1 else 0 end) from observations where ts>=? group by bucket order by bucket""",
        (step, since),
    ).fetchall()
    resources = db.execute(
        """select ts/? as bucket,pod,role,max(used),max(capacity),max(cpu),max(drops) from samples where ts>=? group by bucket,pod,role order by bucket""",
        (step, since),
    ).fetchall()
    downloads = db.execute(
        """select actor,client,path,method,count(*) as hits,cast(sum(bytes) as bigint),max(ts) from observations
       where ts>=? and ((status=200 and method='GET' and bytes>0) or (status=204 and method='OCI GET'))
       group by actor,client,path,method order by hits desc,path limit 50""",
        (since,),
    ).fetchall()
    heat = db.execute(
        """select actor,ts/3600 as bucket,count(*) from observations
       where ts>=? and status=200 and method='GET' and bytes>0 group by actor,bucket order by bucket desc limit 1000""",
        (int(time.time()) - 86400,),
    ).fetchall()
    return dict(
        step=step,
        since=since,
        series=series,
        resources=resources,
        downloads=downloads,
        heat=heat,
    )


def prometheus(db):
    """Short-window gauges avoid exposing actor, package and user-agent labels."""
    now = int(time.time())
    total, client, server, amount, latency = db.execute(
        """
      select count(*),sum(case when status between 400 and 499 then 1 else 0 end),
      sum(case when status>=500 then 1 else 0 end),sum(bytes),sum(ms)
      from observations where ts>=?""",
        (now - 300,),
    ).fetchone()
    lines = []
    for name, value in (
        ("requests_5m", total),
        ("responses_4xx_5m", client),
        ("responses_5xx_5m", server),
        ("download_bytes_5m", amount),
        ("mean_latency_seconds_5m", float(latency or 0) / max(1, total) / 1000),
        (
            "pending_mirror_files",
            db.execute(
                "select count(*) from files join repos on name=repo where enabled=1 and copied=0"
            ).fetchone()[0],
        ),
        (
            "last_backup_success_seconds",
            db.execute(
                "select max(finished) from backup_jobs where status='complete'"
            ).fetchone()[0],
        ),
        (
            "telemetry_samples_1m",
            db.execute(
                "select count(*) from samples where ts>=?", (now - 60,)
            ).fetchone()[0],
        ),
    ):
        lines.extend([f"# TYPE uplink_{name} gauge", f"uplink_{name} {value or 0}"])
    lines.append("# TYPE uplink_peak_memory_bytes_5m gauge")
    for role, peak in db.execute(
        "select role,max(used) from samples where ts>=? group by role", (now - 300,)
    ):
        if role in (
            "api",
            "transfer",
            "worker",
            "all",
            "backup",
            "maintenance",
            "replication",
        ):
            lines.append(f'uplink_peak_memory_bytes_5m{{role="{role}"}} {peak}')
    return ("\n".join(lines) + "\n").encode()
