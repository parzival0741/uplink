"""Logical usage accounting and physical reclamation for package blobs only."""

import os
import re
import shutil
import time
from contextlib import closing

from uplink import blobs, policies

SCHEMA = """
create table if not exists file_life(repo text,path text,digest text,bytes bigint,created bigint,touched bigint,pinned integer,primary key(repo,path));
create index if not exists files_digest on files(digest);
create index if not exists life_age on file_life(repo,created);
create table if not exists limits(repo text primary key,quota bigint,days integer,keep_count integer,immutable integer,automatic integer,revision bigint);
create table if not exists discarded(id text primary key,repo text,description text,definition text,generation text,removed bigint,expires bigint);
create table if not exists discarded_files(id text,path text,digest text,metadata text,bytes bigint,primary key(id,path));
create index if not exists trash_digest on discarded_files(digest);
create table if not exists candidates(digest text primary key,bytes bigint,queued bigint);
create table if not exists storage_events(id text primary key,ts bigint,actor text,repo text,detail text);
create table if not exists space(id integer primary key,total bigint,free bigint,sampled bigint,reserve bigint,warning integer,grace integer,purge integer,revision bigint,collector integer,provider text);
insert into space values(1,0,0,0,0,85,30,0,0,0,'') on conflict do nothing;
"""
MiB = 1 << 20


class Capacity(Exception):
    pass


def audit(db, actor, repo, detail):
    import secrets

    db.execute(
        "insert into storage_events values(?,?,?,?,?)",
        (secrets.token_hex(12), int(time.time()), actor, repo, detail),
    )


def config(db, repo):
    row = db.execute(
        "select quota,days,keep_count,immutable,automatic,revision from limits where repo=?",
        (repo,),
    ).fetchone()
    return dict(
        zip(
            ("quota", "days", "keep", "immutable", "automatic", "revision"),
            row or (0, 0, 0, 0, 0, 0),
        )
    )


def usage(db, repo):
    return db.execute(
        """select count(*),cast(coalesce(sum(l.bytes),0) as bigint),count(*)-count(l.bytes)
        from files f left join file_life l using(repo,path,digest) where f.repo=?""",
        (repo,),
    ).fetchone()


def lock(db, repo):
    # Serializes quota decisions for a single repository, including concurrent pods.
    if not db.execute(
        "update formats set revision=revision where repo=?", (repo,)
    ).rowcount:
        raise LookupError


def reserve(db, root, length):
    minimum = db.execute("select reserve from space where id=1").fetchone()[0]
    if shutil.disk_usage(root).free < minimum + length:
        raise Capacity("Insufficient free space on the data volume")


def check_quota(db, repo, additional):
    quota = config(db, repo)["quota"]
    if quota:
        _, used, missing = usage(db, repo)
        if missing or additional > 0 and used + additional > quota:
            raise Capacity("Repository quota reached or inventory incomplete")


def record(db, repo, path, digest, size, now):
    db.execute(
        """insert into file_life values(?,?,?,?,?,?,0)
      on conflict(repo,path) do update set digest=excluded.digest,bytes=excluded.bytes,created=excluded.created,touched=excluded.touched,pinned=0""",
        (repo, path, digest, size, now, now),
    )
    db.execute("delete from candidates where digest=?", (digest,))


def retire(db, digest, size):
    db.execute(
        "insert into candidates values(?,?,?) on conflict do nothing",
        (digest, size, int(time.time())),
    )


def admission(db, repo, path, digest, size, metadata, immutable):
    import json

    lock(db, repo)
    old = db.execute(
        """select f.digest,f.metadata,l.bytes,l.pinned from files f left join file_life l using(repo,path,digest) where f.repo=? and f.path=?""",
        (repo, path),
    ).fetchone()
    if old and old[0] == digest and json.loads(old[1]) == metadata:
        return False
    if old and (immutable or old[3] or config(db, repo)["immutable"]):
        raise policies.Conflict
    check_quota(db, repo, size - ((old[2] or 0) if old else 0))
    if old and old[0] != digest:
        retire(db, old[0], old[2] or 0)
    return True


def inventory(connect, root):
    """Measure legacy objects without downloading them or inventing historical dates."""
    now = int(time.time())
    with closing(connect()) as db, db:
        disk = shutil.disk_usage(root)
        db.execute(
            "update space set total=?,free=?,sampled=?,collector=?,provider=? where id=1",
            (disk.total, disk.free, now, int(enabled()), blobs.mode()),
        )
        rows = db.execute("""select f.repo,f.path,f.digest from files f left join file_life l using(repo,path,digest)
        where l.digest is null limit 500""").fetchall()
    for repo, path, digest in rows:
        try:
            name = blobs.key(digest)
            if blobs.mode() == "filesystem":
                size = (root / digest).stat().st_size
            elif blobs.mode() == "s3":
                size = blobs.client().head_object(
                    Bucket=os.environ["UPLINK_CONTAINER"], Key=name
                )["ContentLength"]
            else:
                size = blobs.client().get_blob_client(name).get_blob_properties().size
            with closing(connect()) as db, db:
                lock(db, repo)
                db.execute(
                    """insert into file_life select repo,path,digest,?,?,?,0 from files
                    where repo=? and path=? and digest=? on conflict do nothing""",
                    (size, now, now, repo, path, digest),
                )
        except Exception as exc:
            print("Inventory incomplete", repo, type(exc).__name__, flush=True)
    return len(rows)


def enabled():
    return os.getenv("UPLINK_COLLECT") == "1"


def gc_lock(db, exclusive=False):
    # PostgreSQL advisory locks also protect the entire backup snapshot. SQLite
    # has a single writer and does not support the online archive worker.
    if hasattr(db, "pgconn"):
        if exclusive:
            return db.execute("select pg_try_advisory_xact_lock(71023)").fetchone()[0]
        db.execute("select pg_advisory_xact_lock_shared(71023)")
    elif not db.in_transaction:
        db.execute("begin immediate")
    return True


def collect(connect, root):
    """Only process explicitly retired hashes. Never traverse a bucket or registry."""
    if not enabled():
        return
    with closing(connect()) as db:
        rows = db.execute(
            "select digest from candidates where queued<=? order by queued limit 100",
            (int(time.time()) - 3600,),
        ).fetchall()
    freed = 0
    for (digest,) in rows:
        with closing(connect()) as db, db:
            if not gc_lock(db, True):
                break
            if not re.fullmatch("[0-9a-f]{64}", digest):
                raise ValueError
            if not db.execute(
                "delete from candidates where digest=? and queued<=?",
                (digest, int(time.time()) - 3600),
            ).rowcount:
                continue
            if db.execute(
                "select 1 from files where digest=? union all select 1 from discarded_files where digest=? limit 1",
                (digest, digest),
            ).fetchone():
                continue
            if blobs.mode() == "filesystem":
                path = root / digest
                if path.is_symlink():
                    raise ValueError
                path.unlink(missing_ok=True)
            elif blobs.mode() == "s3":
                blobs.client().delete_object(
                    Bucket=os.environ["UPLINK_CONTAINER"], Key=blobs.key(digest)
                )
            else:
                from azure.core.exceptions import ResourceNotFoundError

                try:
                    blobs.client().delete_blob(blobs.key(digest))
                except ResourceNotFoundError:
                    pass
            freed += 1
    if freed:
        with closing(connect()) as db, db:
            audit(db, "worker", "", "Collected " + str(freed) + " unreferenced blobs")
