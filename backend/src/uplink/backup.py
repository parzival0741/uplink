"""Single scheduler for online backups. Online catalog snapshot and encrypted volumes."""

import json
import errno
import hashlib
import shutil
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
create table if not exists backup_triggers(id text primary key,actor text);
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


def queue(db, location, actor="scheduler"):
    if db.execute(
        "select 1 from backup_jobs where status in ('running','queued')"
    ).fetchone():
        raise Conflict
    uid = uuid.uuid4().hex
    db.execute("insert into backup_triggers values(?,?)", (uid, actor))
    db.execute(
        "insert into backup_jobs values(?,?,0,'queued',?,0,'')",
        (uid, int(time.time()), location),
    )


def update(db, body, actor="admin"):
    if os.getenv("UPLINK_BACKUP") != "1":
        raise ValueError
    if not db.execute(
        "update backup_config set rev=rev where id=1 and rev=?", (body["revision"],)
    ).rowcount:
        raise Conflict
    if body["action"] == "run":
        queue(db, settings(db)["location"], actor)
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


class BackupError(Exception):
    """Only application-authored, credential-free descriptions may reach the UI."""


def failure(exc):
    if isinstance(exc, BackupError):
        return str(exc)
    if isinstance(exc, OSError):
        if exc.errno in (errno.ENOSPC, errno.EDQUOT):
            return (
                "Backup volume is full or its quota was reached. Increase free space."
            )
        if exc.errno in (errno.EACCES, errno.EROFS, errno.EPERM):
            return "Storage permissions prevented backup. Check worker access to volumes and key."
        if exc.errno == errno.ENOENT:
            return (
                "Required file missing. Check package storage, mirror and backup key."
            )
    if isinstance(exc, subprocess.CalledProcessError):
        return f"Catalog export failed (pg_dump exit {exc.returncode}). Check PostgreSQL connectivity and permissions."
    if isinstance(exc, subprocess.TimeoutExpired):
        return "Catalog export timed out."
    return type(exc).__name__ + " during backup. Check worker diagnostics."


def tree(folder):
    if not folder.is_dir():
        return
    for base, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d != "_uploads"]
        for name in files:
            path = Path(base, name)
            if (
                not name.startswith(".blob-")
                and not path.is_symlink()
                and path.is_file()
            ):
                yield path


def add_tree(tar, folder, label, copies=None):
    for path in tree(folder):
        rel = path.relative_to(folder)
        if copies and rel in copies:
            # Emit a zero-byte reference, never a link to the live filesystem.
            tar.addfile(tarfile.TarInfo(str(Path("mirror-copy") / rel)))
        else:
            tar.add(path, arcname=str(Path(label) / rel), recursive=False)


def required_space(db, data, mirror, dump):
    # Every digest in the catalog snapshot is archived once before mirror entries.
    total, largest, count = (
        db.execute("""select cast(coalesce(sum(n),0) as bigint),coalesce(max(n),0),count(*) from (
        select digest,max(bytes) as n from (
          select digest,bytes from file_life union all select digest,bytes from discarded_files
        ) objects group by digest
    ) sizes""").fetchone()
    )
    total += dump.stat().st_size + 2048 * (count + 1)
    if blobs.mode() != "filesystem":
        total += largest
    for sub in ("registry", "origins"):
        total += sum(p.stat().st_size + 2048 for p in tree(data / sub))
    copies = set()
    for path in tree(mirror):
        rel = path.relative_to(mirror)
        total += 2048
        if (
            len(rel.parts) == 2
            and re.fullmatch("[0-9a-f]{64}", path.name)
            and db.execute(
                "select 1 from files where digest=? union all select 1 from discarded_files where digest=? limit 1",
                (path.name, path.name),
            ).fetchone()
        ):
            with path.open("rb") as f:
                if hashlib.file_digest(f, "sha256").hexdigest() != path.name:
                    raise BackupError(
                        "Mirror checksum mismatch. Verify the local mirror before retrying."
                    )
            copies.add(rel)
        else:
            total += path.stat().st_size
    return total + (16 << 20), copies


def preflight(required, free):
    if required > free:
        raise BackupError(
            f"Insufficient backup space. Estimated {required / 2**30:.2f} GiB required, {free / 2**30:.2f} GiB free. Previous backups are retained until the new snapshot succeeds."
        )


def encryption_error(code, log):
    log.seek(0)
    message = log.read(65536).lower()
    if b"no space left" in message or b"quota exceeded" in message:
        return BackupError(
            "Encryption stopped because backup storage is full or over quota."
        )
    if b"permission denied" in message or b"passphrase" in message:
        return BackupError(
            "Encryption failed. Check access to the backup key and destination."
        )
    return BackupError(
        f"Encryption process stopped (GPG exit {code}). Check backup capacity, key and worker memory."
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
            "oidc_flows",
            "clients",
            "receivers",
            "exports",
            "peers",
            "candidates",
            "oci_index",
            "oci_graph",
            "oci_scans",
            "backup_jobs",
            "backup_triggers",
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
        required, copies = required_space(db, data, mirror, dump)
        preflight(required, shutil.disk_usage(dest.parent).free)
        mirrored = {p.name for p in copies}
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
        with (
            tempfile.TemporaryFile(dir=scratch) as errors,
            subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stderr=errors,
                env=dict(os.environ, LC_ALL="C"),
            ) as proc,
        ):
            try:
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
                                if digest in mirrored:
                                    with source.open("rb") as f:
                                        if (
                                            hashlib.file_digest(f, "sha256").hexdigest()
                                            != digest
                                        ):
                                            raise BackupError(
                                                "Stored blob checksum mismatch. Mirror retained independently. Verify storage before retrying."
                                            )
                                tar.add(source, arcname="data/" + digest)
                    for folder in ("origins", "registry"):
                        add_tree(tar, data / folder, "data/" + folder)
                    add_tree(tar, mirror, "mirror", copies)
            except BrokenPipeError:
                raise encryption_error(proc.wait(), errors) from None
            if proc.wait() != 0:
                raise encryption_error(proc.returncode, errors)
        if links(data) != previous:
            raise BackupError(
                "Registry tags changed during the snapshot. Retry during a quiet period."
            )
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
        detail = failure(exc)
        print("Backup", uid, "failed", detail, flush=True)
    with closing(connect()) as db, db:
        db.execute(
            "update backup_jobs set status=?,detail=?,size=?,finished=? where id=?",
            (status, detail, size, int(time.time()), uid),
        )


def run(connect, data, mirror):
    with closing(connect()) as db, db:
        db.execute(
            "update backup_jobs set status='failed',finished=?,detail='Worker restarted' where status='running'",
            (int(time.time()),),
        )
    while True:
        try:
            tick(connect, data, mirror)
        except Exception as exc:
            print("Scheduler error", type(exc).__name__, flush=True)
        time.sleep(5)
