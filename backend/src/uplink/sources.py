"""Repository definitions and member permissions. No nested virtual repositories."""

import json

from uplink import policies, upstream

SCHEMA = """
create table if not exists generations(repo text primary key,nonce text);
create table if not exists sources(repo text primary key, mode text, origin text, members text,offline integer default 0,revision integer default 0);
insert into sources(repo,mode,origin,members) select name,'hosted','','[]' from repos where true on conflict do nothing;
"""


def config(db, repo):
    row = db.execute(
        "select mode,origin,members,offline,revision,coalesce(nonce,'') from sources left join generations using(repo) where repo=?",
        (repo,),
    ).fetchone()
    if not row:
        raise LookupError
    return dict(
        mode=row[0],
        origin=row[1],
        members=json.loads(row[2]),
        offline=bool(row[3]),
        revision=row[4],
        generation=row[5],
    )


def save(db, repo, kind, body, new):
    mode = body.get("mode", "hosted")
    members = []
    url = ""
    if (
        mode != "hosted"
        and kind not in ("rpm", "pypi")
        and not (kind == "oci" and mode == "virtual")
    ):
        raise ValueError
    if mode == "virtual":
        members = body["members"]
        if (
            not isinstance(members, list)
            or not 1 <= len(members) <= 16
            or len(set(members)) != len(members)
            or repo in members
        ):
            raise ValueError
        for member in members:
            if not db.execute(
                "select 1 from sources join formats on formats.repo=sources.repo where sources.repo=? and kind=? and mode!='virtual'",
                (member, kind),
            ).fetchone():
                raise ValueError
    elif mode == "remote":
        if not isinstance(body["origin"], str):
            raise ValueError
        url = body["origin"].strip().rstrip("/") + "/"
        upstream.validate(url)
    elif mode != "hosted":
        raise ValueError
    offline = body.get("offline", False)
    if type(offline) != bool:
        raise ValueError
    if new:
        db.execute(
            "insert into sources(repo,mode,origin,members,offline) values(?,?,?,?,?)",
            (repo, mode, url, json.dumps(members), int(offline)),
        )
    else:
        old = config(db, repo)
        # An origin's cached artifacts must never silently switch publisher.
        if old["mode"] != mode or old["origin"] != url:
            raise policies.Conflict
        if "revision" not in body:
            if old["members"] != members:
                raise policies.Conflict
            return
        if not db.execute(
            "update sources set members=?,offline=?,revision=revision+1 where repo=? and revision=?",
            (json.dumps(members), int(offline), repo, body["revision"]),
        ).rowcount:
            raise policies.Conflict


def members(db, repo, h):
    definition = config(db, repo)
    if definition["mode"] != "virtual":
        return [(repo, definition)]
    items = []
    for member in definition["members"]:
        if getattr(h, "package_access", False):
            if db.execute(
                "select (f.restricted+t.restricted+ (select count(*) from rule_targets where repo=f.repo)) from formats f join type_rules t on t.kind=f.kind where repo=?",
                (member,),
            ).fetchone()[0]:
                raise policies.Forbidden
        else:
            policies.check(db, member, h.user, h.role)
        items.append((member, config(db, member)))
    return sorted(items, key=lambda item: item[1]["mode"] != "hosted")


def artifacts(db, items, after, search):
    result = {}
    for repo, _ in items:
        for path, digest, metadata in db.execute(
            "select path,digest,metadata from files where repo=? and path>? and path like ? order by path limit 101",
            (repo, after, "%" + search + "%"),
        ):
            result.setdefault(path, [path, digest, json.loads(metadata)])
    return [result[k] for k in sorted(result)[:101]]


def dependencies(db, repo):
    virtual = [
        name
        for name, raw in db.execute(
            "select repo,members from sources where mode='virtual' order by repo"
        )
        if repo in json.loads(raw)
    ]
    rules = [
        r[0]
        for r in db.execute(
            "select name from rule_targets where repo=? order by name", (repo,)
        )
    ]
    count = db.execute("select count(*) from files where repo=?", (repo,)).fetchone()[0]
    return dict(virtual=virtual, rules=rules, count=count)


def delete_remote(db, repo, body):
    """Only remove this registration. Content-addressed objects may be shared."""
    import secrets

    current = config(db, repo)
    if current["mode"] != "remote":
        raise policies.Forbidden
    if (
        body["confirmation"] != repo
        or body["revision"] != current["revision"]
        or body["generation"] != current["generation"]
    ):
        raise policies.Conflict
    # Serialize against a concurrent cache commit and policy edits.
    db.execute("update formats set revision=revision where repo=?", (repo,))
    refs = dependencies(db, repo)
    if refs["virtual"] or refs["rules"] or refs["count"] != body["count"]:
        raise policies.Conflict
    for table in (
        "projects",
        "files",
        "clients",
        "team_grants",
        "grants",
        "receivers",
        "sources",
        "formats",
    ):
        db.execute(f"delete from {table} where repo=?", (repo,))
    db.execute("delete from repos where name=?", (repo,))
    # Never reuse an old disk snapshot when the same name is created again.
    db.execute(
        "insert into generations values(?,?) on conflict(repo) do update set nonce=excluded.nonce",
        (repo, secrets.token_hex(16)),
    )
