"""Single scheduler on the mirror worker. Online catalog snapshot and encrypted volumes."""

import json
import os
import re
import subprocess
import tarfile
import tempfile
import time
import uuid
from contextlib import closing
from pathlib import Path

from uplink import blobs
from uplink.policies import Conflict

SCHEMA = """
create table if not exists backup_config(id integer primary key,rev integer,settings text,slot bigint);
insert into backup_config values(1,0,'{}',0) on conflict do nothing;
create table if not exists backup_jobs(id text primary key,started bigint,finished bigint,status text,location text,size bigint,detail text);
"""
ROOT = Path("/backups")
KEY = "/run/backup/key"
DEFAULT = dict(enabled=False, location="daily", hour=2, minute=0, interval=24, keep=7)


def settings(db):
    rev, raw, slot = db.execute(
        "select rev,settings,slot from backup_config where id=1"
    ).fetchone()
    return dict(DEFAULT | json.loads(raw), revision=rev, slot=slot)


def state(db):
    return dict(
        available=os.getenv("UPLINK_BACKUP") == "1",
        settings=settings(db),
        jobs=db.execute(
            "select id,started,finished,status,location,size,detail from backup_jobs order by started desc limit 20"
        ).fetchall(),
    )


def queue(db, location):
    if db.execute(
        "select 1 from backup_jobs where status in ('running','queued')"
    ).fetchone():
        raise Conflict
    db.execute(
        "insert into backup_jobs values(?,?,0,'queued',?,0,'')",
        (uuid.uuid4().hex, int(time.time()), location),
    )


def update(db, body):
    if os.getenv("UPLINK_BACKUP") != "1":
        raise ValueError
    if not db.execute(
        "update backup_config set rev=rev where id=1 and rev=?", (body["revision"],)
    ).rowcount:
        raise Conflict
    if body["action"] == "run":
        queue(db, settings(db)["location"])
        return True
    if body["action"] != "save":
        raise ValueError
    cfg = {k: body[k] for k in DEFAULT}
    if (
        not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,62}", cfg["location"])
        or type(cfg["enabled"]) != bool
    ):
        raise ValueError
    for field, limits in (
        ("hour", range(24)),
        ("minute", range(60)),
        ("interval", (1, 6, 12, 24)),
        ("keep", range(1, 366)),
    ):
        if type(cfg[field]) != int or cfg[field] not in limits:
            raise ValueError
    if db.execute(
        "select 1 from backup_jobs where status in ('running','queued')"
    ).fetchone():
        raise Conflict
    db.execute(
        "update backup_config set rev=rev+1,settings=?,slot=? where id=1",
        (json.dumps(cfg), int(time.time()) - 1),
    )
    return True


def due(cfg, now):
    period = cfg["interval"] * 3600
    offset = cfg["hour"] * 3600 + cfg["minute"] * 60
    return now - (now - offset) % period


def add_tree(tar, folder, label):
    if not folder.is_dir():
        return
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "_uploads"]
        for name in files:
            path = Path(base, name)
            if (
                path.name.startswith(".blob-")
                or path.is_symlink()
                or not path.is_file()
            ):
                continue
            tar.add(
                path,
                arcname=str(Path(label) / path.relative_to(folder)),
                recursive=False,
            )


def links(root):
    return {
        p: p.read_bytes()
        for p in (root / "registry").glob("**/current/link")
        if "_uploads" not in p.parts
    }


def archive(connect, data, mirror, dest):
    # Export one MVCC snapshot for both pg_dump and the list of immutable blobs.
    with (
        tempfile.TemporaryDirectory(dir=dest.parent) as scratch,
        closing(connect()) as db,
        db,
    ):
        # Acquire a session lock before exporting the snapshot. Connection close releases it.
        db.execute("select pg_advisory_lock_shared(71023)")
        db.commit()
        db.execute("set transaction isolation level repeatable read, read only")
        snapshot = db.execute("select pg_export_snapshot()").fetchone()[0]
        dump = Path(scratch, "catalog.dump")
        exclusions = (
            "sessions",
            "clients",
            "receivers",
            "exports",
            "peers",
            "candidates",
            "oci_index",
            "oci_graph",
            "oci_scans",
            "backup_jobs",
            "observations",
            "samples",
        )
        from psycopg.conninfo import conninfo_to_dict, make_conninfo

        opts = conninfo_to_dict(os.environ["DATABASE_URL"])
        password = opts.pop("password", "")
        subprocess.run(
            [
                "pg_dump",
                "-d",
                make_conninfo(**opts),
                "-Fc",
                "--snapshot",
                snapshot,
                "-f",
                str(dump),
                *["--exclude-table-data=public." + k for k in exclusions],
            ],
            env=dict(os.environ, PGPASSWORD=password),
            check=True,
            timeout=3600,
        )
        previous = links(data)
        encrypted = Path(scratch, "snapshot.gpg")
        cmd = [
            "gpg",
            "--batch",
            "--homedir",
            scratch,
            "--no-symkey-cache",
            "--pinentry-mode",
            "loopback",
            "--passphrase-file",
            KEY,
            "--symmetric",
            "--cipher-algo",
            "AES256",
            "--compress-algo",
            "none",
            "-o",
            str(encrypted),
        ]
        with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
            with proc.stdin, tarfile.open(mode="w|", fileobj=proc.stdin) as tar:
                tar.add(dump, arcname="catalog.dump")
                with db.cursor(name="captured") as cur:
                    cur.execute(
                        "select digest from files union select digest from discarded_files"
                    )
                    for (digest,) in cur:
                        if not re.fullmatch("[0-9a-f]{64}", digest):
                            raise ValueError
                        with blobs.materialize(
                            data, digest, scratch=dest.parent
                        ) as source:
                            tar.add(source, arcname="data/" + digest)
                for folder in ("origins", "registry"):
                    add_tree(tar, data / folder, "data/" + folder)
                add_tree(tar, mirror, "mirror")
            if proc.wait() != 0:
                raise RuntimeError("encryption")
        if links(data) != previous:
            raise RuntimeError("registry changed")
        with encrypted.open("rb") as f:
            os.fsync(f.fileno())
        encrypted.rename(dest)


def tick(connect, data, mirror):
    now = int(time.time())
    with closing(connect()) as db, db:
        db.execute("select id from backup_config where id=1 for update")
        cfg = settings(db)
        slot = due(cfg, now)
        job = db.execute(
            "select id,location from backup_jobs where status='queued'"
        ).fetchone()
        if cfg["enabled"] and slot > cfg["slot"]:
            if not job:
                queue(db, cfg["location"])
            db.execute("update backup_config set slot=? where id=1", (slot,))
        if not job:
            return
        uid, location = job
        db.execute(
            "update backup_jobs set status='running',started=? where id=?", (now, uid)
        )
    status, detail, size = "failed", "", 0
    try:
        folder = ROOT / location
        if folder.resolve().parent != ROOT or folder.is_symlink():
            raise ValueError
        folder.mkdir(mode=0o700, exist_ok=True)
        dest = folder / f"uplink-{now}-{uid}.gpg"
        archive(connect, data, mirror, dest)
        size = dest.stat().st_size
        detail = dest.name
        status = "complete"
        completed = []
        with closing(connect()) as db:
            completed = db.execute(
                "select id,detail from backup_jobs where location=? and status='complete' order by started desc",
                (location,),
            ).fetchall()
        for key, name in completed[cfg["keep"] - 1 :]:
            if re.fullmatch(r"uplink-[0-9]+-[a-f0-9]{32}\.gpg", name):
                (folder / name).unlink(missing_ok=True)
                with closing(connect()) as db, db:
                    db.execute(
                        "update backup_jobs set status='expired' where id=?", (key,)
                    )
    except Exception as exc:
        detail = type(exc).__name__ + " — check worker logs"
        print("Backup failed", type(exc).__name__, flush=True)
    with closing(connect()) as db, db:
        db.execute(
            "update backup_jobs set status=?,detail=?,size=?,finished=? where id=?",
            (status, detail, size, int(time.time()), uid),
        )


def run(connect, data, mirror):
    with closing(connect()) as db, db:
        db.execute(
            "update backup_jobs set status='failed',detail='Worker restarted' where status='running'"
        )
    while True:
        try:
            tick(connect, data, mirror)
        except Exception as exc:
            print("Scheduler error", type(exc).__name__, flush=True)
        time.sleep(5)
