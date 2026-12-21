"""Read-only registry inventory. The live gateway always checks Distribution links."""

import hashlib
import json
import time
from contextlib import closing

from uplink import blobs, policies, tags, upstream
from uplink.oci_upstream import IMAGE

SCHEMA = """
create table if not exists oci_index(repo text,image text,tag text,digest text,updated bigint,primary key(repo,image,tag));
create index if not exists oci_order on oci_index(repo,image,updated desc,tag);
create index if not exists oci_roots on oci_index(repo,digest);
create table if not exists oci_graph(repo text,manifest text,digest text,kind text,bytes bigint,status text,primary key(repo,manifest,digest));
create index if not exists oci_shared on oci_graph(digest);
create table if not exists oci_scans(repo text primary key,sampled bigint);
"""
MAX_NODES = 2048
MAX_MANIFEST = 8 << 20


def graph(digest, read):
    """Walk each descriptor once, even when multiple platforms reuse a layer."""
    queue = [(digest, "manifest", None)]
    found = {}
    total = 0
    while queue:
        ref, kind, expected = queue.pop()
        if ref in found:
            continue
        if len(found) >= MAX_NODES:
            found[digest]["status"] = "inspection limit"
            break
        item = dict(digest=ref, kind=kind, size=0, status="missing")
        found[ref] = item
        try:
            size, data = read(ref, kind)
            item["size"] = size
            if expected is not None and size != expected:
                raise ValueError
            if kind == "manifest":
                total += size
                if total > 32 << 20:
                    item["status"] = "inspection limit"
                    break
                if not data or "sha256:" + hashlib.sha256(data).hexdigest() != ref:
                    raise ValueError
                doc = json.loads(data)
                if doc.get("schemaVersion") != 2:
                    raise ValueError
                if "manifests" in doc:
                    children = [(child, "manifest") for child in doc["manifests"]]
                    if not children:
                        raise ValueError
                    item["kind"] = "index"
                else:
                    children = [(doc["config"], "config")]
                    children.extend((layer, "layer") for layer in doc["layers"])
                if len(queue) + len(children) > MAX_NODES * 2:
                    item["status"] = "inspection limit"
                    break
                for child, role in children:
                    if (
                        not tags.DIGEST.fullmatch(child["digest"])
                        or type(child["size"]) != int
                        or child["size"] < 0
                    ):
                        raise ValueError
                    queue.append((child["digest"], role, child["size"]))
            item["status"] = "present"
        except FileNotFoundError:
            pass
        except (OSError, upstream.Unavailable):
            item["status"] = "unavailable"
        except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
            item["status"] = "invalid"
    return list(found.values())


def hosted(root, digest, kind):
    h = digest[7:]
    path = root / "registry/docker/registry/v2/blobs/sha256" / h[:2] / h / "data"
    size = path.stat().st_size
    if kind == "manifest" and size > MAX_MANIFEST:
        raise ValueError
    return size, path.read_bytes() if kind == "manifest" else None


def batch(db, statement, rows):
    if hasattr(db, "pgconn"):
        with db.cursor() as cur:
            cur.executemany(statement.replace("?", "%s"), rows)
    else:
        db.executemany(statement, rows)


def refresh(db, root, repo, force=False):
    if repo not in tags.repositories(db):
        raise policies.Forbidden
    # A per-namespace row serializes manual scans with the worker.
    db.execute("insert into oci_scans values(?,0) on conflict do nothing", (repo,))
    db.execute("update oci_scans set sampled=sampled where repo=?", (repo,))
    rows = tags.scan(db, root, repo)
    previous = {
        r[0]
        for r in db.execute(
            "select distinct digest from oci_index where repo=?", (repo,)
        )
    }
    current = {r["digest"] for r in rows}
    retry = {
        r[0]
        for r in db.execute(
            "select distinct manifest from oci_graph where repo=? and status!='present'",
            (repo,),
        )
    }
    if force:
        retry.update(current)
    batch(
        db,
        "delete from oci_graph where repo=? and manifest=?",
        ((repo, d) for d in (previous - current) | retry),
    )
    for digest in sorted((current - previous) | (retry & current)):
        nodes = graph(digest, lambda h, k: hosted(root, h, k))
        batch(
            db,
            "insert into oci_graph values(?,?,?,?,?,?)",
            (
                (repo, digest, n["digest"], n["kind"], n["size"], n["status"])
                for n in nodes
            ),
        )
    old = {
        (i, t): (d, u)
        for i, t, d, u in db.execute(
            "select image,tag,digest,updated from oci_index where repo=?", (repo,)
        )
    }
    new = {(r["image"], r["tag"]): (r["digest"], r["updated"]) for r in rows}
    batch(
        db,
        "delete from oci_index where repo=? and image=? and tag=?",
        ((repo, i, t) for i, t in old.keys() - new.keys()),
    )
    batch(
        db,
        """insert into oci_index values(?,?,?,?,?) on conflict(repo,image,tag)
        do update set digest=excluded.digest,updated=excluded.updated""",
        (
            (repo, i, t, d, u)
            for (i, t), (d, u) in new.items()
            if old.get((i, t)) != (d, u)
        ),
    )
    db.execute("update oci_scans set sampled=? where repo=?", (int(time.time()), repo))


def tick(connect, root):
    with closing(connect()) as db:
        names = tags.repositories(db)
    for repo in names:
        try:
            with closing(connect()) as db, db:
                refresh(db, root, repo)
        except Exception as exc:
            print("OCI index", repo, type(exc).__name__, flush=True)


def sampled(db, repo):
    row = db.execute("select sampled from oci_scans where repo=?", (repo,)).fetchone()
    return row[0] if row else 0


def page(db, repo, query, mark, offset):
    source = """ from oci_index i left join tag_marks m using(repo,image,tag) where i.repo=?"""
    counts = dict(active=0, protected=0, retired=0)
    counts.update(
        db.execute(
            "select coalesce(mark,'active'),count(*)" + source + " group by mark",
            (repo,),
        ).fetchall()
    )
    args = [repo]
    if query:
        source += " and lower(image||':'||tag) like ? escape '!'"
        args.append(
            "%" + query.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        )
    if mark != "all":
        source += " and coalesce(mark,'active')=?"
        args.append(mark)
    total = db.execute("select count(*)" + source, args).fetchone()[0]
    rows = db.execute(
        """select image,tag,i.digest,updated,coalesce(mark,'active'),m.digest"""
        + source
        + " order by image,updated desc,tag limit 100 offset ?",
        args + [offset],
    )
    return dict(
        counts=counts,
        total=total,
        rows=[
            dict(
                image=i,
                tag=t,
                digest=d,
                updated=u,
                mark=m,
                changed=bool(saved and saved != d),
            )
            for i, t, d, u, m, saved in rows
        ],
    )


def inspect(db, root, repo, b, remote):
    image, tag, digest = b["image"], b["tag"], b["digest"]
    if (
        not (image == "." or IMAGE.fullmatch(image))
        or not tags.TAG.fullmatch(tag)
        or not tags.DIGEST.fullmatch(digest)
    ):
        raise ValueError
    if remote:
        from uplink.oci_cache import cached

        prefix = image + "/manifests/"
        record = cached(db, repo, prefix + tag, "manifests", tag)
        if not record or "sha256:" + record[0] != digest:
            raise policies.Conflict

        def read(ref, kind):
            key = prefix + ref if kind == "manifest" else image + "/blobs/" + ref
            hit = cached(
                db, repo, key, "manifests" if kind == "manifest" else "blobs", ref
            )
            if not hit or hit[0] != ref[7:]:
                raise FileNotFoundError
            if kind != "manifest" and blobs.mode() != "filesystem":
                raise upstream.Unavailable("Cloud layer inspection unsupported")
            with blobs.materialize(root, hit[0]) as path:
                size = path.stat().st_size
                if kind == "manifest" and size > MAX_MANIFEST:
                    raise ValueError
                return size, path.read_bytes() if kind == "manifest" else None

        rows = graph(digest, read)
    else:
        if not db.execute(
            "select 1 from oci_index where repo=? and image=? and tag=? and digest=?",
            (repo, image, tag, digest),
        ).fetchone():
            raise policies.Conflict
        rows = [
            dict(digest=d, kind=k, size=s, status=status, refs=count)
            for d, k, s, status, count in db.execute(
                """
          select g.digest,g.kind,g.bytes,g.status,count(i.tag)
          from oci_graph g join oci_graph x on x.digest=g.digest
          join oci_index i on i.repo=x.repo and i.digest=x.manifest
          where g.repo=? and g.manifest=? group by g.digest,g.kind,g.bytes,g.status order by g.kind,g.digest""",
                (repo, digest),
            )
        ]
    return dict(
        rows=rows,
        complete=bool(rows) and all(n["status"] == "present" for n in rows),
        size=sum(n["size"] for n in rows if n["status"] == "present"),
        shared=sum(
            n["size"] for n in rows if n.get("refs", 0) > 1 and n["status"] == "present"
        ),
    )


def browse(db, repo, search, after):
    pattern = (
        "%" + search.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    )
    return [
        [key, digest[7:], {}]
        for key, digest in db.execute(
            """
        select image||':'||tag as key,i.digest from oci_index i
        left join tag_marks m using(repo,image,tag)
        where i.repo=? and coalesce(mark,'active')!='retired' and image||':'||tag>?
        and image||':'||tag like ? escape '!' order by key limit 101
    """,
            (repo, after, pattern),
        )
    ]
