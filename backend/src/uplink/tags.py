"""Reversible OCI tag controls. Distribution remains the only registry writer."""

import hashlib
import json
import os
import re
import time
from contextlib import closing
from urllib.parse import parse_qs, urlsplit, urlencode

from uplink import policies, sources, storage

SCHEMA = """
create table if not exists tag_rules(repo text primary key,days integer,keep_count integer,frozen integer,automatic integer,revision bigint);
create table if not exists tag_marks(repo text,image text,tag text,digest text,mark text,primary key(repo,image,tag));
"""
TAG = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}")
DIGEST = re.compile("sha256:[0-9a-f]{64}")


def base(root, repo):
    return root / "registry/docker/registry/v2/repositories" / repo


def rule(db, repo):
    row = db.execute(
        "select days,keep_count,frozen,automatic,revision from tag_rules where repo=?",
        (repo,),
    ).fetchone()
    return dict(
        zip(("days", "keep", "frozen", "automatic", "revision"), row or (0, 0, 0, 0, 0))
    )


def marks(db, repo):
    return {
        (image, tag): (digest, mark)
        for image, tag, digest, mark in db.execute(
            "select image,tag,digest,mark from tag_marks where repo=?", (repo,)
        )
    }


def check(db, root, repo, relative, method):
    # Digest pulls are independent of tags, including multi-platform child manifests.
    image, sep, tag = ("/" + relative.rstrip("/")).rpartition("/manifests/")
    if not sep or not TAG.fullmatch(tag):
        return
    image = image.lstrip("/") or "."
    row = db.execute(
        "select mark from tag_marks where repo=? and image=? and tag=?",
        (repo, image, tag),
    ).fetchone()
    if row and (row[0] == "retired" or method not in ("GET", "HEAD")):
        raise policies.Forbidden
    if (
        method == "PUT"
        and rule(db, repo)["frozen"]
        and (
            base(root, repo) / image / "_manifests/tags" / tag / "current/link"
        ).exists()
    ):
        raise policies.Forbidden


def listing(db, root, request, user, role):
    from uplink.registry import authorize

    authorize(db, "GET", request, user, role)
    uri = urlsplit(request)
    if not uri.path.endswith("/tags/list"):
        raise policies.Forbidden
    name = uri.path[4:-10]
    repo, _, image = name.partition("/")
    image = image or "."
    cfg = sources.config(db, repo)
    seen = set()
    visible = set()
    found = False
    from uplink import oci_cache

    members = cfg["members"] if cfg["mode"] == "virtual" else [repo]
    for member in sorted(
        members, key=lambda m: sources.config(db, m)["mode"] == "remote"
    ):
        policies.check(db, member, user, role)
        if sources.config(db, member)["mode"] == "remote":
            for key, _, _ in oci_cache.inventory(db, member):
                img, tag = key.rsplit(":", 1)
                if img == image and tag not in seen:
                    visible.add(tag)
                    found = True
            continue
        folder = base(root, member) / image / "_manifests/tags"
        if not folder.is_dir():
            continue
        found = True
        status = marks(db, member)
        for link in folder.glob("*/current/link"):
            tag = link.parents[1].name
            if tag in seen or not TAG.fullmatch(tag):
                continue
            seen.add(tag)
            if status.get((image, tag), ("", ""))[1] != "retired":
                visible.add(tag)
    if not found:
        raise LookupError
    q = parse_qs(uri.query)
    n = int(q.get("n", [1000])[0])
    if n < 1:
        raise ValueError
    n = min(n, 1000)
    page = sorted(t for t in visible if t > q.get("last", [""])[0])
    link = ""
    if len(page) > n:
        link = (
            "<"
            + uri.path
            + "?"
            + urlencode(dict(n=n, last=page[n - 1]))
            + '>; rel="next"'
        )
    return dict(name=name, tags=page[:n]), link


def scan(db, root, repo):
    folder = base(root, repo)
    status = marks(db, repo)
    rows = []
    for link in folder.glob("**/_manifests/tags/*/current/link"):
        image = str(link.parents[4].relative_to(folder))
        tag = link.parents[1].name
        try:
            with link.open() as f:
                digest = f.read(80).strip()
                updated = int(os.fstat(f.fileno()).st_mtime)
        except FileNotFoundError:
            continue
        if not DIGEST.fullmatch(digest) or not TAG.fullmatch(tag):
            continue
        saved, mark = status.get((image, tag), (digest, "active"))
        rows.append(
            dict(
                image=image,
                tag=tag,
                digest=digest,
                updated=updated,
                mark=mark,
                changed=saved != digest,
            )
        )
    return sorted(rows, key=lambda r: (r["image"], -r["updated"], r["tag"]))


def repositories(db):
    return [
        row[0]
        for row in db.execute(
            "select repo from formats join sources using(repo) where kind='oci' and mode='hosted' order by repo"
        )
    ]


def remotes(db):
    return [
        r[0]
        for r in db.execute(
            "select repo from formats join sources using(repo) where kind='oci' and mode='remote' order by repo"
        )
    ]


def state(db, root, q):
    from uplink import oci_index, oci_cache

    remote_names = remotes(db)
    names = repositories(db) + remote_names
    repo = q.get("repo", [names[0] if names else ""])[0]
    if not repo:
        return dict(names=names)
    if repo not in names:
        raise LookupError
    query = q.get("q", [""])[0].lower()
    offset = int(q.get("offset", [0])[0])
    if offset < 0:
        raise ValueError
    remote = repo in remote_names
    sampled = oci_index.sampled(db, repo)
    if not remote and sampled:
        return dict(
            names=names,
            repo=repo,
            rule=rule(db, repo),
            sampled=sampled,
            remote=False,
            **oci_index.page(db, repo, query, q.get("mark", ["all"])[0], offset),
        )
    if remote:
        rows = []
        for key, digest, _ in oci_cache.inventory(db, repo):
            image, tag = key.rsplit(":", 1)
            rows.append(
                dict(
                    image=image,
                    tag=tag,
                    digest="sha256:" + digest,
                    mark="active",
                    updated=0,
                )
            )
    else:
        rows = scan(db, root, repo)
    filtered = [
        r
        for r in rows
        if query in (r["image"] + ":" + r["tag"]).lower()
        and q.get("mark", ["all"])[0] in ("all", r["mark"])
    ]
    return dict(
        names=names,
        remote=remote,
        sampled=sampled,
        repo=repo,
        rule=rule(db, repo),
        counts={
            m: sum(r["mark"] == m for r in rows)
            for m in ("active", "protected", "retired")
        },
        total=len(filtered),
        rows=filtered[offset : offset + 100],
    )


def preview(db, root, repo):
    cfg = rule(db, repo)
    selected = []
    counts = {}
    if (cfg["days"] or cfg["keep"]) and not cfg["frozen"]:
        cutoff = int(time.time()) - 86400 * cfg["days"]
        for row in scan(db, root, repo):
            if row["mark"] == "retired":
                continue
            image = row["image"]
            counts[image] = counts.get(image, 0) + 1
            if (
                row["mark"] == "active"
                and counts[image] > cfg["keep"]
                and row["updated"] <= cutoff
            ):
                selected.append(row)
                if len(selected) == 500:
                    break
    token = hashlib.sha256(json.dumps([repo, cfg, selected]).encode()).hexdigest()
    return dict(rows=selected, token=token)


def mark_tag(db, repo, row, mark):
    if mark == "active":
        db.execute(
            "delete from tag_marks where repo=? and image=? and tag=?",
            (repo, row["image"], row["tag"]),
        )
        return
    db.execute(
        """insert into tag_marks values(?,?,?,?,?) on conflict(repo,image,tag)
              do update set digest=excluded.digest,mark=excluded.mark""",
        (repo, row["image"], row["tag"], row["digest"], mark),
    )


def change(db, root, b, actor):
    from uplink import oci_index

    repo = b["repo"]
    if b["action"] == "probe":
        if repo not in remotes(db):
            raise policies.Forbidden
        from uplink import registry_auth

        return registry_auth.probe(db, root, repo, b)
    if b["action"] == "inspect":
        remote = repo in remotes(db)
        if not remote and repo not in repositories(db):
            raise policies.Forbidden
        return oci_index.inspect(db, root, repo, b, remote)
    if b["action"] == "reindex":
        oci_index.refresh(db, root, repo, force=True)
        return True
    if repo not in repositories(db):
        raise policies.Forbidden
    storage.lock(db, repo)
    cfg = rule(db, repo)
    action = b["action"]
    if action == "settings":
        vals = [b[k] for k in ("days", "keep", "frozen", "automatic")]
        if any(
            type(v) != int or not 0 <= v <= limit
            for v, limit in zip(vals, (36500, 1000000, 1, 1))
        ):
            raise ValueError
        if vals[3] and (vals[2] or not any(vals[:2])):
            raise ValueError
        if cfg["revision"] != b["revision"]:
            raise policies.Conflict
        db.execute(
            """insert into tag_rules values(?,?,?,?,?,?) on conflict(repo) do update set days=excluded.days,
        keep_count=excluded.keep_count,frozen=excluded.frozen,automatic=excluded.automatic,revision=excluded.revision""",
            (repo, *vals, cfg["revision"] + 1),
        )
        detail = "Updated tag policy"
    elif action in ("preview", "apply"):
        result = preview(db, root, repo)
        if action == "preview":
            return result
        if result["token"] != b["token"]:
            raise policies.Conflict
        for row in result["rows"]:
            mark_tag(db, repo, row, "retired")
        detail = f"Retired {len(result['rows'])} tags by policy"
    else:
        transitions = {
            "protect": ("active", "protected"),
            "unprotect": ("protected", "active"),
            "retire": ("active", "retired"),
            "restore": ("retired", "protected"),
        }
        if action not in transitions:
            raise ValueError
        before, after = transitions[action]
        row = next(
            (
                r
                for r in scan(db, root, repo)
                if (r["image"], r["tag"]) == (b["image"], b["tag"])
            ),
            None,
        )
        if (
            not row
            or row["digest"] != b["digest"]
            or row["mark"] != before
            or (action == "retire" and cfg["frozen"])
        ):
            raise policies.Conflict
        mark_tag(db, repo, row, after)
        detail = f"{action} {row['image']}:{row['tag']} {row['digest']}"
    storage.audit(db, actor, repo, "OCI " + detail)
    return True


def tick(connect, root):
    with closing(connect()) as db:
        names = db.execute("select repo from tag_rules where automatic=1").fetchall()
    for (repo,) in names:
        with closing(connect()) as db, db:
            storage.lock(db, repo)
            if not rule(db, repo)["automatic"]:
                continue
            rows = preview(db, root, repo)["rows"]
            if rows:
                for row in rows:
                    mark_tag(db, repo, row, "retired")
                storage.audit(
                    db, "worker", repo, f"OCI retired {len(rows)} tags by policy"
                )
