"""Named allowlists. Scope restrictions and the global role remain hard ceilings."""

import re

SCHEMA = """
create table if not exists rules(name text primary key, kind text, level integer, revision integer);
create table if not exists rule_targets(name text references rules(name) on delete cascade, repo text, primary key(name,repo));
create table if not exists principals(name text references rules(name) on delete cascade, category text, subject text, primary key(name,category,subject));
create index if not exists by_principal on principals(category,subject);
create index if not exists by_target on rule_targets(repo);
"""


def listing(db):
    rows = {
        n: dict(
            name=n,
            kind=k,
            permission="read" if l == 1 else "publish",
            revision=r,
            users=[],
            groups=[],
            repos=[],
        )
        for n, k, l, r in db.execute(
            "select name,kind,level,revision from rules order by name"
        )
    }
    for n, c, s in db.execute(
        "select name,category,subject from principals order by subject"
    ):
        rows[n][c].append(s)
    for n, repo in db.execute("select name,repo from rule_targets order by repo"):
        rows[n]["repos"].append(repo)
    return list(rows.values())


def save(db, b):
    from uplink.policies import KINDS, Conflict

    n, rev = b["name"], b["revision"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,99}", n) or type(rev) != int:
        raise ValueError
    if b["action"] == "delete":
        if not db.execute(
            "delete from rules where name=? and revision=?", (n, rev)
        ).rowcount:
            raise Conflict
        for table in ("principals", "rule_targets"):
            db.execute(f"delete from {table} where name=?", (n,))
        return True
    if (
        b["action"] != "save"
        or b["kind"] not in KINDS
        or b["permission"] not in ("read", "publish")
    ):
        raise ValueError
    if not b["repos"] or not (b["groups"] or b["users"]):
        raise ValueError
    for key in ("repos", "groups", "users"):
        if (
            not isinstance(b[key], list)
            or any(
                not isinstance(x, str) or not x.strip() or len(x) > 256 for x in b[key]
            )
            or len(set(b[key])) != len(b[key])
        ):
            raise ValueError
    level = 1 if b["permission"] == "read" else 2
    if rev == 0:
        cur = db.execute(
            "insert into rules values(?,?,?,1) on conflict do nothing",
            (n, b["kind"], level),
        )
    else:
        cur = db.execute(
            "update rules set kind=?,level=?,revision=revision+1 where name=? and revision=?",
            (b["kind"], level, n, rev),
        )
    if not cur.rowcount:
        raise Conflict
    db.execute("delete from rule_targets where name=?", (n,))
    db.execute("delete from principals where name=?", (n,))
    for repo in b["repos"]:
        row = db.execute(
            "select kind,mode from formats join sources using(repo) where repo=?",
            (repo,),
        ).fetchone()
        if not row or row[0] != b["kind"] or (level == 2 and row[1] != "hosted"):
            raise ValueError
        db.execute("insert into rule_targets values(?,?)", (n, repo))
    for category in ("groups", "users"):
        for subject in b[category]:
            if (
                category == "groups"
                and not db.execute(
                    "update teams set revision=revision where team=?", (subject,)
                ).rowcount
            ):
                raise ValueError
            db.execute("insert into principals values(?,?,?)", (n, category, subject))
    return True
