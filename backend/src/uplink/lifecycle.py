"""Administrator lifecycle operations. Preview and execution share one selector."""

import hashlib
import json
import secrets
import time
from contextlib import closing

from uplink import packages, policies, sources, storage


def repo_info(db, repo):
    row = db.execute(
        "select kind,mode,enabled from formats join sources using(repo) join repos on repo=name where repo=?",
        (repo,),
    ).fetchone()
    if not row:
        raise LookupError
    if row[0] == "oci" and row[1] != "remote":
        raise policies.Forbidden
    return row


def state(db, query):
    repo = query.get("repo", [""])[0]
    overview = db.execute("""select s.repo,kind,mode,count(f.path),cast(coalesce(sum(l.bytes),0) as bigint),count(f.path)-count(l.bytes),coalesce(max(q.quota),0)
        from sources s join formats using(repo) left join files f using(repo) left join file_life l using(repo,path,digest)
        left join limits q using(repo) where (kind!='oci' or mode='remote') group by s.repo,kind,mode order by s.repo""").fetchall()
    space = db.execute(
        "select total,free,sampled,reserve,warning,grace,purge,revision,collector,provider from space"
    ).fetchone()
    offset = int(query.get("offset", ["0"])[0])
    if not 0 <= offset <= 100000000:
        raise ValueError
    trash = db.execute(
        """select d.id,d.repo,d.description,d.removed,d.expires,count(t.path),cast(coalesce(sum(t.bytes),0) as bigint) from discarded d
      left join discarded_files t on t.id=d.id group by d.id,d.repo,d.description,d.removed,d.expires order by d.removed desc,d.id limit 101 offset ?""",
        (offset,),
    ).fetchall()
    data = dict(
        repos=overview,
        space=space,
        trash=trash,
        trashed=db.execute(
            "select count(*),cast(coalesce(sum(bytes),0) as bigint) from discarded_files"
        ).fetchone(),
        pending=db.execute(
            "select count(*),cast(coalesce(sum(bytes),0) as bigint) from candidates"
        ).fetchone(),
        events=db.execute(
            "select ts,actor,repo,detail from storage_events order by ts desc limit 50"
        ).fetchall(),
    )
    if repo:
        repo_info(db, repo)
        data["settings"] = storage.config(db, repo)
        data["files"] = db.execute(
            """select f.path,f.digest,l.bytes,l.created,l.touched,l.pinned from files f
           left join file_life l using(repo,path,digest) where f.repo=? and f.path>? and f.path like ? order by f.path limit 101""",
            (repo, query.get("after", [""])[0], "%" + query.get("q", [""])[0] + "%"),
        ).fetchall()
    return data


def number(b, key, low, high):
    n = b[key]
    if type(n) != int or not low <= n <= high:
        raise ValueError
    return n


def settings(db, repo, b):
    if repo_info(db, repo)[1] == "virtual":
        raise ValueError
    quota = number(b, "quota", 0, 1 << 50)
    days = number(b, "days", 0, 36500)
    keep = number(b, "keep", 0, 10000000)
    immutable = number(b, "immutable", 0, 1)
    automatic = number(b, "automatic", 0, 1)
    if automatic and (not (days or keep) or immutable):
        raise ValueError
    if quota:
        _, used, missing = storage.usage(db, repo)
        if missing or used > quota:
            raise storage.Capacity("Below current usage or inventory incomplete")
    if storage.config(db, repo)["revision"] != b["revision"]:
        raise policies.Conflict
    db.execute(
        """insert into limits values(?,?,?,?,?,?,?) on conflict(repo) do update set quota=excluded.quota,
        days=excluded.days,keep_count=excluded.keep_count,immutable=excluded.immutable,automatic=excluded.automatic,revision=excluded.revision""",
        (repo, quota, days, keep, immutable, automatic, b["revision"] + 1),
    )


def candidates(db, repo, mode, cfg):
    if not (cfg["days"] or cfg["keep"]) or cfg["immutable"]:
        return []
    field = "touched" if mode == "remote" else "created"
    return db.execute(
        f"""select path,digest,bytes from (
       select path,digest,bytes,pinned,{field} as age_stamp,row_number() over(order by created desc,path desc) as position
       from file_life join files using(repo,path,digest) where repo=?
       ) ranked where pinned=0 and age_stamp<=? and position>? order by age_stamp,path limit 500""",
        (repo, int(time.time()) - cfg["days"] * 86400, cfg["keep"]),
    ).fetchall()


def preview(db, repo):
    kind, mode, _ = repo_info(db, repo)
    cfg = storage.config(db, repo)
    rows = candidates(db, repo, mode, cfg)
    token = hashlib.sha256(json.dumps([repo, cfg, rows]).encode()).hexdigest()
    return dict(rows=rows, token=token)


def batch(db, repo, label, definition=None):
    uid = secrets.token_hex(16)
    now = int(time.time())
    grace = db.execute("select grace from space").fetchone()[0]
    db.execute(
        "insert into discarded values(?,?,?,?,?,?,?)",
        (
            uid,
            repo,
            label,
            definition,
            sources.config(db, repo)["generation"],
            now,
            now + grace * 86400,
        ),
    )
    return uid


def move(db, repo, rows, label):
    if not rows:
        return
    if storage.config(db, repo)["immutable"]:
        raise policies.Conflict
    uid = batch(db, repo, label)
    for path, digest, _ in rows:
        if not db.execute(
            """insert into discarded_files select ?,path,digest,metadata,bytes from files join file_life using(repo,path,digest)
              where repo=? and path=? and digest=? and pinned=0""",
            (uid, repo, path, digest),
        ).rowcount:
            raise policies.Conflict
        for table in ("projects", "file_life", "files"):
            db.execute(f"delete from {table} where repo=? and path=?", (repo, path))


def blockers(db, repo):
    issues = []
    if db.execute("select 1 from repos where name=? and enabled=1", (repo,)).fetchone():
        issues.append("Disable the local mirror.")
    if db.execute("select 1 from peers where repo=?", (repo,)).fetchone():
        issues.append("Remove peer rules.")
    if storage.config(db, repo)["immutable"]:
        issues.append("Turn off immutability.")
    if db.execute(
        "select 1 from file_life where repo=? and pinned=1", (repo,)
    ).fetchone():
        issues.append("Unprotect files in Storage.")
    return issues


def archive_repo(db, repo, b):
    kind, mode, _ = repo_info(db, repo)
    cfg = sources.config(db, repo)
    refs = sources.dependencies(db, repo)
    limits = storage.config(db, repo)
    if (
        blockers(db, repo)
        or storage.usage(db, repo)[2]
        or refs["virtual"]
        or refs["rules"]
        or b["confirmation"] != repo
        or b["generation"] != cfg["generation"]
        or b["revision"] != cfg["revision"]
        or refs["count"] != b["count"]
    ):
        raise policies.Conflict
    definition = json.dumps(dict(kind=kind, config=cfg, limits=limits))
    uid = batch(db, repo, "Repository · " + mode, definition)
    db.execute(
        """insert into discarded_files select ?,path,digest,metadata,coalesce(bytes,0)
        from files left join file_life using(repo,path,digest) where repo=?""",
        (uid, repo),
    )
    for table in (
        "registry_credentials",
        "projects",
        "files",
        "clients",
        "team_grants",
        "grants",
        "receivers",
        "exports",
        "file_life",
        "limits",
        "sources",
        "formats",
    ):
        db.execute(f"delete from {table} where repo=?", (repo,))
    db.execute("delete from repos where name=?", (repo,))
    db.execute(
        "insert into generations values(?,?) on conflict(repo) do update set nonce=excluded.nonce",
        (repo, secrets.token_hex(16)),
    )


def finish(db, uid, restore, actor):
    row = db.execute(
        "select repo,definition,generation from discarded where id=?", (uid,)
    ).fetchone()
    if not row:
        raise LookupError
    repo, definition, generation = row
    if restore:
        if definition:
            d = json.loads(definition)
            if db.execute("select 1 from repos where name=?", (repo,)).fetchone():
                raise policies.Conflict
            db.execute("insert into repos(name) values(?)", (repo,))
            db.execute(
                "insert into formats(repo,kind,restricted) values(?,?,1)",
                (repo, d["kind"]),
            )
            sources.save(db, repo, d["kind"], d["config"], True)
            db.execute(
                "insert into generations values(?,?) on conflict(repo) do update set nonce=excluded.nonce",
                (repo, generation),
            )
            if d["config"]["mode"] != "virtual":
                settings(db, repo, d["limits"] | dict(automatic=0, revision=0))
        storage.lock(db, repo)
        kind, mode, _ = repo_info(db, repo)
        if (
            sources.config(db, repo)["generation"] != generation
            or db.execute(
                "select 1 from files join discarded_files using(path) where repo=? and id=?",
                (repo, uid),
            ).fetchone()
        ):
            raise policies.Conflict
        size = db.execute(
            "select cast(coalesce(sum(bytes),0) as bigint) from discarded_files where id=?",
            (uid,),
        ).fetchone()[0]
        storage.check_quota(db, repo, size)
        now = int(time.time())
        db.execute(
            "insert into files select ?,path,digest,metadata,0 from discarded_files where id=?",
            (repo, uid),
        )
        db.execute(
            "insert into file_life select ?,path,digest,bytes,?,?,0 from discarded_files where id=?",
            (repo, now, now, uid),
        )
        if kind == "pypi":
            for (path,) in db.execute(
                "select path from discarded_files where id=?", (uid,)
            ):
                db.execute(
                    "insert into projects values(?,?,?)",
                    (repo, path, packages.project(path)),
                )
    else:
        db.execute(
            """insert into candidates select digest,max(bytes),? from discarded_files where id=?
             group by digest on conflict do nothing""",
            (int(time.time()), uid),
        )
    db.execute("delete from discarded_files where id=?", (uid,))
    db.execute("delete from discarded where id=?", (uid,))
    storage.audit(db, actor, repo, ("Restored " if restore else "Purged ") + uid)


def serialize(db):
    if hasattr(db, "pgconn"):
        db.execute("select pg_advisory_xact_lock(71022)")
    elif not db.in_transaction:
        db.execute("begin immediate")


def change(db, b, actor):
    serialize(db)
    action = b["action"]
    if action == "global":
        if not db.execute(
            "update space set reserve=?,warning=?,grace=?,purge=?,revision=revision+1 where revision=?",
            (
                number(b, "reserve", 0, 1 << 50),
                number(b, "warning", 1, 100),
                number(b, "grace", 1, 365),
                number(b, "purge", 0, 1),
                b["revision"],
            ),
        ).rowcount:
            raise policies.Conflict
        storage.audit(db, actor, "", "Updated volume safeguards and trash expiry")
        return True
    if action in ("restore", "purge"):
        if action == "purge" and b["confirmation"] != "PURGE":
            raise ValueError
        finish(db, b["id"], action == "restore", actor)
        return True
    repo = b["repo"]
    storage.lock(db, repo)
    _, mode, _ = repo_info(db, repo)
    if action == "settings":
        settings(db, repo, b)
    elif action == "archive":
        archive_repo(db, repo, b)
    elif action in ("preview", "apply"):
        result = preview(db, repo)
        if action == "preview":
            return result
        if b["token"] != result["token"]:
            raise policies.Conflict
        move(
            db,
            repo,
            result["rows"],
            "Retention · " + str(len(result["rows"])) + " files",
        )
    elif action in ("pin", "unpin", "trash"):
        if mode == "virtual":
            raise ValueError
        if action == "trash":
            move(db, repo, [(b["path"], b["digest"], 0)], b["path"])
        elif not db.execute(
            "update file_life set pinned=? where repo=? and path=? and digest=?",
            (int(action == "pin"), repo, b["path"], b["digest"]),
        ).rowcount:
            raise policies.Conflict
    else:
        raise ValueError
    storage.audit(
        db,
        actor,
        repo,
        action
        + " "
        + (str(b["path"])[:256] if action in ("pin", "unpin", "trash") else ""),
    )
    return True


def tick(connect, root):
    count = storage.inventory(connect, root)
    with closing(connect()) as db:
        repos = db.execute("select repo from limits where automatic=1").fetchall()
        expired = db.execute(
            "select id from discarded where expires<=? and (select purge from space)=1 limit 50",
            (int(time.time()),),
        ).fetchall()
    for (repo,) in repos:
        with closing(connect()) as db, db:
            serialize(db)
            storage.lock(db, repo)
            if (
                storage.config(db, repo)["automatic"]
                and not sources.config(db, repo)["offline"]
            ):
                rows = preview(db, repo)["rows"]
                if rows:
                    move(db, repo, rows, "Automatic retention")
                    storage.audit(
                        db, "worker", repo, f"Moved {len(rows)} files to trash"
                    )
    for (uid,) in expired:
        with closing(connect()) as db, db:
            serialize(db)
            if db.execute(
                "select 1 from discarded where id=? and (select purge from space)=1",
                (uid,),
            ).fetchone():
                finish(db, uid, False, "worker")
    storage.collect(connect, root)
    from uplink import tags

    tags.tick(connect, root)
    from uplink import oci_index

    oci_index.tick(connect, root)
    return count


def worker(connect, root):
    while True:
        try:
            delay = 5 if tick(connect, root) == 500 else 60
        except Exception as exc:
            print("Lifecycle worker", type(exc).__name__, flush=True)
            delay = 60
        time.sleep(delay)
