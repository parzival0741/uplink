"""One-way, repository-scoped transfers between two Uplink installations."""

import base64
import hashlib
import json
import os
import re
import ssl
import time
import secrets
from contextlib import closing, contextmanager
from urllib.parse import quote, urlencode

from uplink import blobs, policies, transfers, upstream

SCHEMA = """
create table if not exists exports(repo text primary key,token_hash text,expires bigint);
create table if not exists peers(id text primary key,repo text,direction text,origin text,remote text,credential text,minutes integer,enabled integer,due bigint,state text,detail text,updated bigint,revision integer,unique(repo,direction,origin,remote));
"""
NAME = r"[a-z0-9][a-z0-9._-]{0,99}"


def cipher():
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    raw = bytes.fromhex(os.getenv("UPLINK_REPLICATION_KEY", ""))
    if len(raw) != 32:
        raise ValueError("Missing replication key")
    return AESGCM(raw)


def listing(db):
    repos = db.execute("""select f.repo,f.kind,f.revision,r.expires,e.expires from formats f join sources s using(repo)
        left join receivers r using(repo) left join exports e using(repo)
        where s.mode='hosted' and f.kind!='oci' order by f.repo""").fetchall()
    jobs = db.execute(
        """select id,repo,direction,origin,remote,minutes,enabled,due,state,detail,updated,revision from peers order by repo,origin,remote"""
    ).fetchall()
    return dict(
        repos=repos, jobs=jobs, configured=bool(os.getenv("UPLINK_REPLICATION_KEY"))
    )


def update(db, b):
    action = b["action"]
    if action in ("create", "edit"):
        repo, direction, origin, remote, key, minutes = (
            b[k] for k in ("repo", "direction", "origin", "remote", "key", "minutes")
        )
        origin = origin.rstrip("/")
        u = upstream.validate(origin)
        if (
            u.path
            or not re.fullmatch(r"https://[A-Za-z0-9.\[\]:-]+", origin)
            or not re.fullmatch(NAME, remote)
            or direction not in ("push", "pull")
            or not (
                action == "edit"
                and key == ""
                or re.fullmatch(r"[\w-]{43}", key, re.ASCII)
            )
            or type(minutes) != int
            or minutes not in (0, 5, 15, 60, 360, 1440)
        ):
            raise ValueError
        if not db.execute(
            "select 1 from formats join sources using(repo) where repo=? and mode='hosted' and kind!='oci'",
            (repo,),
        ).fetchone():
            raise ValueError
        job = secrets.token_hex(16) if action == "create" else b["id"]
        nonce = os.urandom(12)
        aad = json.dumps([job, repo, direction, origin, remote]).encode()
        credential = base64.b64encode(
            nonce + cipher().encrypt(nonce, key.encode(), aad)
        ).decode()
        if action == "edit":
            if not db.execute(
                """update peers set credential=coalesce(?,credential), minutes=?, revision=revision+1,
            enabled=1,state='queued',due=0,detail='' where id=? and revision=? and repo=? and direction=? and origin=? and remote=? and state!='running'""",
                (
                    credential if key else None,
                    minutes,
                    job,
                    b["revision"],
                    repo,
                    direction,
                    origin,
                    remote,
                ),
            ).rowcount:
                raise policies.Conflict
            return True
        if not db.execute(
            "insert into peers values(?,?,?,?,?,?,?,1,0,'queued','',0,0) on conflict do nothing",
            (job, repo, direction, origin, remote, credential, minutes),
        ).rowcount:
            raise policies.Conflict
        return True
    args = (b["id"], b["revision"])
    if action == "delete":
        sql = "delete from peers where id=? and revision=? and state!='running'"
    elif action in ("run", "pause", "resume"):
        enabled = int(action != "pause")
        state = "queued" if enabled else "paused"
        sql = f"update peers set state='{state}',enabled={enabled},due=0,revision=revision+1 where id=? and revision=? and state!='running'"
    else:
        raise ValueError
    if not db.execute(sql, args).rowcount:
        raise policies.Conflict
    return True


def manifest(db, repo, after):
    rows = db.execute(
        "select path,digest,metadata from files where repo=? and path>? order by path limit 100",
        (repo, after),
    ).fetchall()

    return [(path, digest, signature(digest, meta)) for path, digest, meta in rows]


def signature(digest, meta):
    return hashlib.sha256(
        (digest + json.dumps(json.loads(meta), sort_keys=True)).encode()
    ).hexdigest()


def preflight(db, repo, kind, query):
    if not db.execute(
        "select 1 from formats join sources using(repo) where repo=? and kind=? and mode='hosted'",
        (repo, kind),
    ).fetchone():
        raise policies.Conflict
    if "probe" in query:
        row = db.execute(
            "select digest,metadata from files where repo=? and path=?",
            (repo, query["probe"][0]),
        ).fetchone()
        return signature(*row) if row else None
    return {"kind": kind}


class Refused(Exception):
    pass


def sync(connect, root, job):
    job_id, repo, direction, origin, remote, credential, kind = job
    secret = base64.b64decode(credential)
    aad = json.dumps(list(job[:5])).encode()
    key = cipher().decrypt(secret[:12], secret[12:], aad).decode()
    url = upstream.validate(origin)
    context = ssl.create_default_context()
    if os.getenv("UPLINK_PEER_CA"):
        context.load_verify_locations(os.environ["UPLINK_PEER_CA"])
    push = direction == "push"

    @contextmanager
    def request(method, path="", params=None, body=None, headers=None):
        conn = upstream.PinnedConnection(
            url.hostname, url.port or 443, context=context, timeout=120
        )
        target = "/receive/" + remote
        if path:
            target += "/" + quote(path)
        else:
            target += "?" + urlencode(dict(kind=kind, **(params or {})))
        auth = ("Replica " if push else "Export ") + key
        try:
            conn.request(
                method, target, body, {"Authorization": auth, **(headers or {})}
            )
            response = conn.getresponse()
            if response.status != 200:
                raise Refused(f"Peer HTTP {response.status}")
            yield response
        finally:
            conn.close()

    def get(**params):
        with request("GET", params=params) as response:
            return json.loads(response.read(2 << 20))

    if get() != {"kind": kind}:
        raise Refused("Peer type or version mismatch")
    copied = skipped = 0
    after = ""
    while True:
        if push:
            with closing(connect()) as db:
                batch = manifest(db, repo, after)
        else:
            batch = get(list="1", after=after)
        if not isinstance(batch, list) or len(batch) > 100:
            raise ValueError
        for path, digest, proof in batch:
            if not path or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError
            with closing(connect()) as db:
                local = db.execute(
                    "select digest,metadata from files where repo=? and path=?",
                    (repo, path),
                ).fetchone()
            if push:
                if not local or local[0] != digest:
                    raise policies.Conflict
                match = get(probe=path)
                if match is not None:
                    if match != signature(*local):
                        raise policies.Conflict
                    skipped += 1
                    continue
                with (
                    blobs.materialize(root, digest) as source,
                    source.open("rb") as stream,
                ):
                    headers = {
                        "Content-Length": str(source.stat().st_size),
                        "X-SHA256": digest,
                        "X-Metadata": local[1],
                    }
                    with request("PUT", path, body=stream, headers=headers) as response:
                        if json.loads(response.read(4096)) != digest:
                            raise Refused("Digest mismatch")
            else:
                if local:
                    if signature(*local) != proof or local[0] != digest:
                        raise policies.Conflict
                    skipped += 1
                    continue
                with request("GET", path) as response:
                    size = int(response.getheader("Content-Length", "-1"))
                    if not 0 <= size <= 16 << 30:
                        raise ValueError
                    meta = response.getheader("X-Metadata")
                    if (
                        signature(digest, meta) != proof
                        or response.getheader("ETag") != '"' + digest + '"'
                    ):
                        raise policies.Conflict
                    transfers.store(
                        connect,
                        root,
                        repo,
                        path,
                        response,
                        size,
                        json.loads(meta),
                        expected=digest,
                    )
            copied += 1
        if len(batch) < 100:
            return f"{copied} copied · {skipped} unchanged"
        if batch[-1][0] <= after:
            raise ValueError
        after = batch[-1][0]


def run_one(connect, root):
    now = int(time.time())
    with closing(connect()) as db, db:
        job = db.execute(
            """select p.id,p.repo,p.direction,p.origin,p.remote,p.credential,f.kind,p.revision
            from peers p join formats f using(repo) where enabled=1 and due<=? and state!='running' order by due,id limit 1""",
            (now,),
        ).fetchone()
        if (
            not job
            or not db.execute(
                "update peers set state='running',detail='' where id=? and enabled=1 and state!='running' and due<=? and revision=?",
                (job[0], now, job[-1]),
            ).rowcount
        ):
            return False
    try:
        detail = sync(connect, root, job[:-1])
        state = "complete"
    except Exception as exc:
        state = "failed"
        if isinstance(exc, Refused):
            detail = str(exc)
        elif isinstance(exc, policies.Conflict):
            detail = (
                "Conflict. The destination already has different content or metadata."
            )
        elif isinstance(exc, (upstream.Unavailable, OSError)):
            detail = upstream.explain(exc)
        else:
            detail = type(exc).__name__
        if detail == "Peer HTTP 403":
            detail += " · Check the repository, key direction and expiration."
        elif detail == "Peer HTTP 409":
            detail += " · Check repository types and existing files."
    now = int(time.time())
    with closing(connect()) as db, db:
        db.execute(
            """update peers set state=?,detail=?,updated=?,revision=revision+1,
            due=case when minutes=0 then 0 else ?+minutes*60 end,
            enabled=case when minutes=0 then 0 else 1 end where id=?""",
            (state, detail, now, now, job[0]),
        )
    return True


def worker(connect, root):
    if not os.getenv("UPLINK_REPLICATION_KEY"):
        return
    with closing(connect()) as db, db:
        db.execute("update peers set state='queued' where state='running'")
    while True:
        try:
            if run_one(connect, root):
                continue
        except Exception as exc:
            print("Replication worker", type(exc).__name__, flush=True)
        time.sleep(3)
