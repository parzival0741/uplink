"""Offline target only. Restore one trusted online archive into an isolated release."""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from uplink import blobs
from uplink.backup import KEY


def extract(stream, data, mirror, scratch):
    """Allow only regular entries under the two volume roots and catalog dump."""
    with tarfile.open(fileobj=stream, mode="r|") as archive:
        for item in archive:
            root, *parts = Path(item.name).parts
            if not item.isfile() or ".." in parts:
                raise ValueError("Unexpected archive member")
            if root == "mirror-copy":
                if (
                    len(parts) != 2
                    or item.size
                    or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,99}", parts[0])
                    or not re.fullmatch("[a-f0-9]{64}", parts[1])
                ):
                    raise ValueError("Invalid mirror copy reference")
                source = data / parts[1]
                dest = mirror.joinpath(*parts)
                dest.parent.mkdir(parents=True, exist_ok=True)
                with source.open("rb") as src, dest.open("xb") as out:
                    shutil.copyfileobj(src, out, 1024 * 1024)
                verify(dest, parts[1])
                continue
            if item.name == "catalog.dump":
                dest = scratch / item.name
            elif root in ("data", "mirror") and parts:
                dest = (data if root == "data" else mirror).joinpath(*parts)
            else:
                raise ValueError("Invalid archive prefix")
            dest.parent.mkdir(parents=True, exist_ok=True)
            with archive.extractfile(item) as src, dest.open("xb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)


def verify(path, digest):
    if not re.fullmatch("[a-f0-9]{64}", digest):
        raise ValueError("Invalid SHA-256")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != digest:
            raise ValueError("Digest mismatch")


def restore(source, data, mirror):
    import psycopg
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    dsn = os.environ["DATABASE_URL"]
    opts = conninfo_to_dict(dsn)
    pw = opts.pop("password", "")
    if not opts.get("dbname", "").startswith("restore"):
        raise ValueError("Use a dedicated restore database")
    with psycopg.connect(dsn) as db:
        version = db.info.server_version
        if db.execute(
            "select 1 from pg_class where relnamespace='public'::regnamespace limit 1"
        ).fetchone():
            raise ValueError("Target database must be empty")
    if data.resolve() == mirror.resolve() or any(
        any(p.iterdir()) for p in (data, mirror)
    ):
        raise ValueError("Provide separate empty volume directories")
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir=data) as tmp:
        scratch = Path(tmp)
        cmd = [
            "gpg",
            "--batch",
            "--homedir",
            tmp,
            "--no-symkey-cache",
            "--pinentry-mode",
            "loopback",
            "--passphrase-file",
            KEY,
            "--decrypt",
            str(source),
        ]
        with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
            with proc.stdout:
                extract(proc.stdout, data, mirror, scratch)
                while proc.stdout.read(1048576):
                    pass
            if proc.wait() != 0:
                raise ValueError("Backup integrity check failed")
        for blob in (data / "registry").glob("**/blobs/sha256/*/*/data"):
            verify(blob, blob.parent.name)
        # PostgreSQL 17 clients emit a SET unknown to earlier servers.
        # Translate only that precise preamble line, before any schema or COPY data.
        sql = scratch / "catalog.sql"
        subprocess.run(
            [
                "pg_restore",
                # Uplink owns the public catalog. Infrastructure extensions
                # such as pg_stat_statements belong to the database operator.
                "--schema=public",
                "--no-owner",
                "--no-privileges",
                "-f",
                str(sql),
                str(scratch / "catalog.dump"),
            ],
            check=True,
        )
        if version < 170000:
            with sql.open("r+b") as f:
                for _ in range(32):
                    pos = f.tell()
                    line = f.readline()
                    if not line or line.startswith((b"CREATE ", b"COPY ")):
                        break
                    if line == b"SET transaction_timeout = 0;\n":
                        f.seek(pos)
                        f.write(b"-- ")
                        break
        subprocess.run(
            [
                "psql",
                "-X",
                "-v",
                "ON_ERROR_STOP=1",
                "--single-transaction",
                "-d",
                make_conninfo(**opts),
                "-f",
                str(sql),
            ],
            env=dict(os.environ, PGPASSWORD=pw),
            check=True,
        )
    count = 0
    with psycopg.connect(dsn) as db:
        with db.cursor(name="digests") as cur:
            actual = db.execute(
                "select to_regclass('public.discarded_files')"
            ).fetchone()[0]
            cur.execute(
                "select digest from files union select digest from discarded_files"
                if actual
                else "select distinct digest from files"
            )
            for (digest,) in cur:
                verify(data / digest, digest)
                blobs.publish(data / digest, digest)
                count += 1
        if db.execute("select to_regclass('public.oidc_flows')").fetchone()[0]:
            db.execute("delete from oidc_flows")
        for table in ("sessions", "receivers", "clients"):
            if db.execute(f"select 1 from {table} limit 1").fetchone():
                raise ValueError("Unexpected live credentials")
        if db.execute("select to_regclass('public.tag_rules')").fetchone()[0]:
            db.execute("update tag_rules set automatic=0")
        if actual:
            db.execute("update limits set automatic=0")
            db.execute("update space set purge=0,sampled=0,collector=0")
        # New target has no retention history. Require explicit schedule re-enrollment.
        settings = json.loads(
            db.execute("select settings from backup_config").fetchone()[0]
        )
        settings["enabled"] = False
        db.execute(
            "update backup_config set settings=%s,rev=rev+1", (json.dumps(settings),)
        )
        # Reconcile mirrored manifests against the catalog snapshot on restart.
        db.execute(
            "update files set copied=0 where repo in (select name from repos where enabled=1)"
        )
    print("Restore verified", count, "distinct file digests. Schedule disabled.")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("archive", type=Path)
    p.add_argument("--data", type=Path, default=Path("/app/data"))
    p.add_argument("--mirror", type=Path, default=Path("/mirror"))
    args = p.parse_args()
    restore(args.archive, args.data, args.mirror)
