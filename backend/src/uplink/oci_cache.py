"""Read-through OCI cache using package storage, quota checks and online backup."""

import hashlib
import json
import os
import shutil
import tempfile
import time
from urllib.parse import urlsplit

from uplink import (
    registry_auth,
    activity,
    blobs,
    policies,
    sources,
    storage,
    tags,
    upstream,
)
from uplink import oci_upstream as origin

TTL = 300


def read_request(request):
    repo, relative = urlsplit(request).path[4:].split("/", 1)
    pieces = relative.rsplit("/", 2)
    if len(pieces) != 3:
        raise policies.Forbidden
    image, kind, ref = pieces
    if (
        not origin.IMAGE.fullmatch(image)
        or kind not in ("manifests", "blobs")
        or not (
            tags.DIGEST.fullmatch(ref)
            or kind == "manifests"
            and tags.TAG.fullmatch(ref)
        )
    ):
        raise policies.Forbidden
    return repo, image, kind, ref


def cached(db, repo, path, kind, ref):
    row = db.execute(
        """select digest,metadata,created from files join file_life using(repo,path,digest)
       where repo=? and path=?""",
        (repo, path),
    ).fetchone()
    if not row and kind == "manifests" and ref.startswith("sha256:"):
        prefix = path.rsplit("/", 1)[0] + "/"
        row = db.execute(
            """select digest,metadata,created from files join file_life using(repo,path,digest)
         where repo=? and digest=? and substr(path,1,?)=? limit 1""",
            (repo, ref[7:], len(prefix), prefix),
        ).fetchone()
    return row


def stage(db, root, tmp, response, kind, ref):
    length = response.getheader("Content-Length")
    length = int(length) if length is not None else None
    storage.reserve(db, root, length or 0)
    h = hashlib.sha256()
    while chunk := response.read(1 << 20):
        if kind == "manifests" and tmp.tell() + len(chunk) > 8 << 20:
            raise origin.Invalid("Oversized manifest")
        if length is None:
            storage.reserve(db, root, len(chunk))
        h.update(chunk)
        tmp.write(chunk)
    size = tmp.tell()
    tmp.flush()
    digest = h.hexdigest()
    if length is not None and length != size or not size:
        raise origin.Invalid("Incomplete OCI response")
    expected = "sha256:" + digest
    if (ref.startswith("sha256:") and ref != expected) or response.getheader(
        "Docker-Content-Digest", expected
    ) != expected:
        raise origin.Invalid("OCI digest mismatch")
    media = "application/octet-stream"
    if kind == "manifests":
        tmp.seek(0)
        try:
            doc = json.load(tmp)
            media = (
                doc.get("mediaType")
                or response.getheader("Content-Type", "").split(";")[0]
            )
            if doc.get("schemaVersion") != 2 or media not in origin.TYPES:
                raise ValueError
        except (AttributeError, ValueError, RecursionError):
            raise origin.Invalid("Unsupported OCI manifest")
    return digest, dict(media=media), size


def lookup(db, root, repo, cfg, image, kind, ref):
    path = "/".join((image, kind, ref))
    row = cached(db, repo, path, kind, ref)
    if row and (
        cfg["offline"] or ref.startswith("sha256:") or row[2] + TTL > time.time()
    ):
        activity.note(repo, "hit", "Verified OCI object cached")
        return row
    if cfg["offline"]:
        activity.note(repo, "miss", "Cache-only mode. OCI object missing")
        return
    activity.note(repo, "miss", "Fetching OCI " + kind)
    try:
        with tempfile.NamedTemporaryFile(dir=root) as tmp:
            auth = registry_auth.authorization(db, repo, cfg["origin"])
            with origin.fetch(cfg["origin"], image, kind, ref, auth) as response:
                digest, meta, size = stage(db, root, tmp, response, kind, ref)
            storage.gc_lock(db)
            storage.lock(db, repo)
            if sources.config(db, repo) != cfg:
                raise policies.Conflict
            now = int(time.time())
            if storage.admission(db, repo, path, digest, size, meta, False):
                blobs.publish(tmp.name, digest)
                if blobs.mode() == "filesystem":
                    try:
                        os.link(tmp.name, root / digest)
                    except FileExistsError:
                        pass
                db.execute(
                    """insert into files values(?,?,?,?,1) on conflict(repo,path)
                  do update set digest=excluded.digest,metadata=excluded.metadata""",
                    (repo, path, digest, json.dumps(meta)),
                )
                storage.record(db, repo, path, digest, size, now)
            else:
                db.execute(
                    "update file_life set created=? where repo=? and path=?",
                    (now, repo, path),
                )
            db.commit()
            activity.note(repo, "stored", "Verified and cached OCI " + kind)
            return digest, json.dumps(meta), now
    except origin.Missing:
        activity.note(repo, "miss", "Upstream registry returned 404")
    except upstream.Unavailable as exc:
        activity.note(repo, "error", upstream.explain(exc))
        if not row or isinstance(exc, origin.Invalid):
            raise
        activity.note(repo, "hit", "Upstream unavailable. Serving previous manifest")
        return row


def serve(h, db, root, request, method, user):
    from uplink import registry

    if (
        method not in ("GET", "HEAD")
        or registry.resolve(db, root, method, request, *user) != "cache"
    ):
        raise policies.Forbidden
    repo, image, kind, ref = read_request(request)
    cfg = sources.config(db, repo)
    for member in cfg["members"] if cfg["mode"] == "virtual" else [repo]:
        source = sources.config(db, member)
        if source["mode"] != "remote":
            continue
        row = lookup(db, root, member, source, image, kind, ref)
        if row:
            if (
                sources.config(db, repo) != cfg
                or registry.resolve(db, root, method, request, *user) != "cache"
            ):
                raise policies.Conflict
            digest, metadata, _ = row
            db.execute(
                "update file_life set touched=? where repo=? and path=? and digest=? and touched<?",
                (
                    int(time.time()),
                    member,
                    "/".join((image, kind, ref)),
                    digest,
                    int(time.time()) - 60,
                ),
            )
            db.commit()
            with blobs.materialize(root, digest) as path, path.open("rb") as src:
                h.send_response(200)
                h.send_header("Content-Type", json.loads(metadata)["media"])
                h.send_header("Docker-Content-Digest", "sha256:" + digest)
                h.send_header("Docker-Distribution-Api-Version", "registry/2.0")
                h.send_header("Content-Length", str(os.fstat(src.fileno()).st_size))
                h.end_headers()
                if method == "GET":
                    shutil.copyfileobj(src, h.wfile, 1 << 20)
            return
    h.send_error(404)


def inventory(db, repo, search="", after=""):
    result = []
    for path, digest in db.execute(
        "select path,digest from files where repo=? and path like ?",
        (repo, "%/manifests/%"),
    ):
        image, tag = path.rsplit("/manifests/", 1)
        key = image + ":" + tag
        if tags.TAG.fullmatch(tag) and key > after and search in key:
            result.append([key, digest, {"source": "cached"}])
    return sorted(result)
