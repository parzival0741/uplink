"""Disposable PostgreSQL service only. Exercise the same archive path as the worker."""

import os
import secrets
import tempfile
from pathlib import Path

import psycopg
from psycopg.conninfo import make_conninfo

if os.environ.get("UPLINK_DISPOSABLE_DB") != "1":
    raise RuntimeError("Use a disposable database service")

suffix = secrets.token_hex(6)
source = "online_" + suffix
target = "restore_" + suffix
role = "recover_" + suffix
password = secrets.token_hex(32)
with psycopg.connect(dbname="postgres", autocommit=True) as admin:
    admin.execute(f"CREATE DATABASE {source}")
    admin.execute(f"CREATE ROLE {role} LOGIN NOSUPERUSER PASSWORD '{password}'")
    admin.execute(f"CREATE DATABASE {target} OWNER {role}")
with psycopg.connect(dbname=source) as db:
    db.execute("CREATE EXTENSION pg_stat_statements")
os.environ["DATABASE_URL"] = make_conninfo(
    dbname=source, password=os.environ["PGPASSWORD"]
)
from uplink import server, restore, backup

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    server.ROOT = base / "source"
    server.init()
    server.configure(["fixture"], "create")
    for label in ("mirror", "restored", "copy"):
        (base / label).mkdir()
    key = base / "key"
    key.write_text(secrets.token_hex(32))
    backup.KEY = restore.KEY = str(key)
    archive = base / "snapshot.gpg"
    backup.archive(server.connect, server.ROOT, base / "mirror", archive)
    os.environ["DATABASE_URL"] = make_conninfo(
        dbname=target, user=role, password=password
    )
    restore.restore(archive, base / "restored", base / "copy")
    with psycopg.connect(os.environ["DATABASE_URL"]) as db:
        assert db.execute("select name from repos").fetchall() == [("fixture",)]
        assert not db.execute(
            "select 1 from pg_extension where extname='pg_stat_statements'"
        ).fetchone()
        assert not db.execute(
            "select rolsuper from pg_roles where rolname=current_user"
        ).fetchone()[0]
print("PASS restricted online restore without infrastructure extensions")
