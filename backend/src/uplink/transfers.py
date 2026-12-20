"""Artifact streams and receiver endpoint. No package bytes flow through the catalog service."""

import time
import hashlib
import json
import os
import re
import shutil
import tempfile
from contextlib import closing
from urllib.parse import parse_qs, unquote, urlsplit

from uplink import (
    storage,
    activity,
    blobs,
    indexes,
    packages,
    policies,
    sources,
    upstream,
)


def store(
    connect, root, repo, path, stream, length, metadata, guard=None, expected=None
):
    if (
        not isinstance(metadata, dict)
        or any(type(v) != str for v in metadata.values())
        or length < 0
    ):
        raise ValueError
    if (
        not path
        or any(part in ("", ".", "..") for part in path.split("/"))
        or len(path.encode()) > 2000
        or "\x00" in path
    ):
        raise ValueError
    with closing(connect()) as db:
        row = db.execute("select kind from formats where repo=?", (repo,)).fetchone()
        if not row:
            raise LookupError
        kind = row[0]
        storage.reserve(db, root, length)
        size = length
        generation = sources.config(db, repo)["generation"]
    sha = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=root) as tmp:
        while length:
            chunk = stream.read(min(length, 1048576))
            if not chunk:
                raise ValueError
            tmp.write(chunk)
            sha.update(chunk)
            length -= len(chunk)
        tmp.flush()
        digest = sha.hexdigest()
        if expected is not None and expected != digest:
            raise ValueError
        packages.validate(kind, path, tmp.name)
        with closing(connect()) as db, db:
            if guard:
                guard(db)
            storage.gc_lock(db)
            immutable = kind != "generic" or expected is not None
            if not storage.admission(db, repo, path, digest, size, metadata, immutable):
                return digest
            if generation != sources.config(db, repo)["generation"]:
                raise policies.Conflict
            blobs.publish(tmp.name, digest)
            if blobs.mode() == "filesystem":
                try:
                    os.link(tmp.name, root / digest)
                except FileExistsError:
                    pass
            clause = (
                "do nothing"
                if immutable
                else "do update set digest=excluded.digest,metadata=excluded.metadata,copied=0"
            )
            cursor = db.execute(
                "insert into files values (?,?,?,?,?) on conflict(repo,path) " + clause,
                (repo, path, digest, json.dumps(metadata), int(expected is not None)),
            )
            if not cursor.rowcount:
                old = db.execute(
                    "select digest,metadata from files where repo=? and path=?",
                    (repo, path),
                ).fetchone()
                if old[0] != digest or json.loads(old[1]) != metadata:
                    raise policies.Conflict
            storage.record(db, repo, path, digest, size, int(time.time()))
            if kind == "pypi":
                db.execute(
                    "insert into projects values (?,?,?) on conflict do nothing",
                    (repo, path, packages.project(path)),
                )
    return digest


def download(handler, file, row=None):
    with file.open("rb") as src:
        handler.send_response(200)
        handler.send_header("Content-Type", "application/octet-stream")
        if row:
            handler.send_header("Content-Disposition", "attachment")
            handler.send_header("X-Metadata", row[1])
            handler.send_header("ETag", '"' + row[0] + '"')
        handler.send_header("Content-Length", str(os.fstat(src.fileno()).st_size))
        handler.end_headers()
        if handler.command != "HEAD":
            shutil.copyfileobj(src, handler.wfile, 1048576)
            handler.sent_bytes = src.tell()


def serve(h, connect, root):
    path = unquote(urlsplit(h.path).path)
    match = re.fullmatch(
        "/(files|rpm|pypi|receive|maven|deb)/([a-z0-9][a-z0-9._-]{0,99})(?:/(.*))?",
        path,
    )
    if not match:
        raise LookupError
    protocol, repo, name = match.groups()
    receive = protocol == "receive"
    write = h.command == "PUT"
    exporting = receive and h.auth.startswith("Export ") and h.command == "GET"

    def authorize(db, commit=False):
        if commit:
            db.execute("update formats set revision=revision where repo=?", (repo,))
        if receive:
            policies.receiver(db, repo, h.auth, exporting)
            h.user = ("export/" if exporting else "receiver/") + repo
            return
        if getattr(h, "package_access", False) and not write:
            if not policies.package_client(db, repo, h.auth):
                raise policies.Forbidden
            return db.execute(
                "select kind from formats where repo=?", (repo,)
            ).fetchone()[0]
        if commit:
            h.guard(db)
        return policies.check(db, repo, h.user, h.role, write)

    with closing(connect()) as db:
        kind = authorize(db)
        if kind == "oci" or (
            receive
            and db.execute("select kind from formats where repo=?", (repo,)).fetchone()[
                0
            ]
            == "oci"
        ):
            raise policies.Forbidden
        mode = sources.config(db, repo)["mode"]
        if (receive or write) and mode != "hosted":
            raise policies.Forbidden
        if mode != "hosted":
            items = sources.members(db, repo, h)
        if receive:
            if h.command == "GET" and name is None:
                from uplink import peers

                query = parse_qs(urlsplit(h.path).query)
                if "kind" in query:
                    response = peers.preflight(db, repo, query["kind"][0], query)
                    if exporting and "list" in query:
                        response = peers.manifest(db, repo, query.get("after", [""])[0])
                    return h.reply(response)
                return h.reply(True)
            if not write and not exporting:
                raise policies.Forbidden
        if protocol in ("rpm", "pypi", "maven", "deb") and (protocol != kind or write):
            raise LookupError
        if not name:
            raise LookupError
        if protocol == "pypi":
            simple = re.fullmatch(r"simple(?:/([^/]+))?/?", name)
            if not simple:
                raise LookupError
            data = (
                packages.simple(db, repo, simple[1])
                if mode == "hosted"
                else indexes.simple(db, root, repo, items, simple[1])
            )
            h.send_response(200)
            h.send_header("Content-Type", "text/html; charset=utf-8")
            h.send_header("Content-Length", str(len(data)))
            h.end_headers()
            if h.command != "HEAD":
                h.wfile.write(data)
            return
        if protocol == "rpm" and name.startswith("repodata/"):
            file = (
                packages.rpm_index(db, root, repo, name[9:])
                if mode == "hosted"
                else indexes.rpm_index(db, root, repo, items, name[9:])
            )
            db.close()
            return download(h, file)
        if write:
            db.close()
            length = int(h.headers.get("Content-Length", -1))
            if length < 0 or "Transfer-Encoding" in h.headers:
                return h.send_error(411)
            expected = h.headers.get("X-SHA256", "") if receive else None
            if receive and not re.fullmatch("[a-f0-9]{64}", expected):
                raise ValueError
            return h.reply(
                store(
                    connect,
                    root,
                    repo,
                    name,
                    h.rfile,
                    length,
                    json.loads(h.headers.get("X-Metadata", "{}")),
                    lambda db: authorize(db, True),
                    expected,
                )
            )
        if h.command not in ("GET", "HEAD"):
            raise LookupError
        owner = repo
        if mode != "hosted":
            try:
                owner, digest, url = indexes.locate(db, root, items, kind, name)
            except LookupError:
                activity.note(
                    repo,
                    "miss",
                    "Package not found in local or available upstream indexes.",
                )
                raise
            existing = db.execute(
                "select digest from files where repo=? and path=?", (owner, name)
            ).fetchone()
            if not existing:
                if not url:
                    raise LookupError
                db.commit()

                def guard(tx):
                    tx.execute(
                        "update formats set revision=revision where repo=?", (owner,)
                    )
                    authorize(tx)
                    if items != sources.members(tx, repo, h):
                        raise policies.Conflict

                activity.note(
                    owner, "miss", "Package missing locally. Requesting upstream."
                )
                try:
                    upstream.cache(connect, root, owner, name, url, digest, guard)
                except Exception as exc:
                    reason = (
                        upstream.explain(exc)
                        if isinstance(exc, (upstream.Unavailable, OSError))
                        else type(exc).__name__
                    )
                    activity.note(
                        owner, "error", "Package fetch or storage failed. " + reason
                    )
                    raise
                activity.note(
                    owner,
                    "stored",
                    "SHA-256 verified. Package available in local cache.",
                )
            elif digest != existing[0]:
                activity.note(
                    owner,
                    "error",
                    "Stored package digest conflicts with requested version.",
                )
                raise policies.Conflict
            elif sources.config(db, owner)["mode"] == "remote":
                activity.note(
                    owner, "hit", "Package found in cache. No upstream request."
                )
        row = db.execute(
            "select digest,metadata from files where repo=? and path=?", (owner, name)
        ).fetchone()
        if not row:
            raise LookupError
        if mode != "hosted" and h.command == "GET":
            now = int(time.time())
            db.execute(
                "update file_life set touched=? where repo=? and path=? and digest=? and touched<?",
                (now, owner, name, row[0], now - 60),
            )
            db.commit()
    with blobs.materialize(root, row[0]) as source:
        return download(h, source, row)
