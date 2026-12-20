"""Repository scopes narrow the user's global role. Administrators retain recovery access."""

import base64
import hashlib
import hmac
import re
import secrets
import time

KINDS = ("generic", "pypi", "rpm", "oci", "maven", "deb")

SCHEMA = """
create table if not exists teams(team text primary key,revision integer default 0);
create table if not exists members(team text,subject text,primary key(team,subject));
create index if not exists memberships on members(subject,team);
create table if not exists team_grants(repo text,team text,level text,primary key(repo,team));
create table if not exists type_rules(kind text primary key,restricted integer default 0,revision integer default 0);
insert into type_rules(kind) values ('generic'),('pypi'),('rpm'),('oci'),('deb'),('maven') on conflict do nothing;
create table if not exists formats(repo text primary key,kind text not null,restricted integer default 0,revision bigint default 0);
create table if not exists grants(repo text,subject text,level text,primary key(repo,subject));
create index if not exists by_subject on grants(subject,repo);
create table if not exists clients(repo text primary key,token_hash text,expires bigint);
create table if not exists receivers(repo text primary key,token_hash text,expires bigint);
insert into formats(repo,kind) select name,'generic' from repos where true on conflict do nothing;
"""


class Forbidden(Exception):
    pass


class Conflict(Exception):
    pass


def teams(db):
    result = {}
    for team, revision, subject in db.execute(
        "select teams.team,revision,subject from teams left join members on teams.team=members.team order by teams.team,subject"
    ):
        group = result.setdefault(team, dict(name=team, revision=revision, members=[]))
        if subject is not None:
            group["members"].append(subject)
    return list(result.values())


def change_team(db, body):
    name = body["name"]
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", name):
        raise ValueError
    if body["action"] == "create":
        if not db.execute(
            "insert into teams(team) values (?) on conflict do nothing", (name,)
        ).rowcount:
            raise Conflict
    elif body["action"] in ("save", "delete"):
        if not db.execute(
            "update teams set revision=revision+1 where team=? and revision=?",
            (name, body["revision"]),
        ).rowcount:
            raise Conflict
    else:
        raise ValueError
    db.execute("delete from members where team=?", (name,))
    if body["action"] == "delete":
        if db.execute(
            "select 1 from team_grants where team=? union all select 1 from principals where category='groups' and subject=?",
            (name, name),
        ).fetchone():
            raise Conflict
        db.execute("delete from teams where team=?", (name,))
        return True
    if not isinstance(body["members"], list):
        raise ValueError
    for user in set(body["members"]):
        if not isinstance(user, str) or not user.strip() or len(user) > 256:
            raise ValueError
        db.execute("insert into members values (?,?)", (name, user))
    return True


# A level is 0 (no access), 1 (read) or 2 (publish). Combine grants
# within a scope by maximum, then require BOTH applicable scopes.
EFFECTIVE = """
with assigned as (
 select distinct name from principals where (category='users' and subject=?)
 or (category='groups' and subject in (select team from members where subject=?))
), targets as (
 select repo,max(case when a.name is not null then r.level else 0 end) as permitted
 from rule_targets join rules r using(name) left join assigned a using(name) group by repo
), rights as (
 select repo,max(case when level='writer' then 2 else 1 end) as rank_value from (
  select repo,level from grants where subject=?
  union all
  select repo,level from team_grants join members using(team) where subject=?
 ) as combined group by repo
), effective as (
 select f.repo,f.kind,case when t.restricted=1 or x.repo is not null then 1 else f.restricted end as restricted,
 coalesce(x.permitted,case when exists(select 1 from assigned) then 0 else 2 end) as policy_right,
 case when f.restricted=0 then 2 else coalesce(r.rank_value,0) end as repo_right,
 case when t.restricted=0 then 2 else coalesce(k.rank_value,0) end as type_right
 from formats f left join targets x on x.repo=f.repo join type_rules t on f.kind=t.kind
 left join rights r on r.repo=f.repo left join rights k on k.repo='@'||f.kind
)
"""


def check(db, repo, user, role, write=False):
    row = db.execute(
        EFFECTIVE
        + "select kind,repo_right,type_right,policy_right from effective where repo=?",
        (user, user, user, user, repo),
    ).fetchone()
    if not row:
        raise LookupError
    if role != "admin" and (
        min(row[1:]) < (2 if write else 1) or (write and role != "writer")
    ):
        raise Forbidden
    return row[0]


def repositories(db, user, role, after, search):
    return db.execute(
        EFFECTIVE
        + """select name,enabled,
    (select count(*) from files where repo=name and copied=0),kind,restricted,
    case when ?='admin' or (?='writer' and repo_right=2 and policy_right=2 and type_right=2) then 1 else 0 end,mode
    from repos join sources on sources.repo=name join effective on effective.repo=name
    where name>? and name like ? and (?='admin' or (repo_right>0 and policy_right>0 and type_right>0))
    order by name limit 101""",
        (user, user, user, user, role, role, after, "%" + search + "%", role),
    ).fetchall()


def scope(repo):
    if repo.startswith("@"):
        if repo[1:] not in KINDS:
            raise ValueError
        return "type_rules", "kind", repo[1:]
    return "formats", "repo", repo


def describe(db, repo):
    table, column, target = scope(repo)
    row = db.execute(
        f"select restricted,revision from {table} where {column}=?", (target,)
    ).fetchone()
    if not row:
        raise LookupError
    grant = db.execute("select expires from receivers where repo=?", (repo,)).fetchone()
    return dict(
        restricted=bool(row[0]),
        revision=row[1],
        groups=dict(
            db.execute(
                "select team,level from team_grants where repo=?", (repo,)
            ).fetchall()
        ),
        grants=dict(
            db.execute(
                "select subject,level from grants where repo=?", (repo,)
            ).fetchall()
        ),
        clientExpires=db.execute(
            "select max(expires) from clients where repo=?", (repo,)
        ).fetchone()[0],
        expires=grant[0] if grant else None,
    )


def change(db, body):
    repo = body["repo"]
    table, column, target = scope(repo)
    if repo.startswith("@") and body["action"] != "policy":
        raise ValueError
    if not db.execute(
        f"update {table} set revision=revision+1 where {column}=? and revision=?",
        (target, body["revision"]),
    ).rowcount:
        raise Conflict
    if body["action"] == "policy":
        grants = body["grants"]
        if type(body["restricted"]) != bool or not isinstance(grants, dict):
            raise ValueError
        db.execute(
            f"update {table} set restricted=? where {column}=?",
            (int(body["restricted"]), target),
        )
        db.execute("delete from grants where repo=?", (repo,))
        for subject, level in grants.items():
            if (
                not subject.strip()
                or len(subject) > 256
                or level not in ("reader", "writer")
            ):
                raise ValueError
            db.execute("insert into grants values (?,?,?)", (repo, subject, level))
        if "groups" in body:
            if not isinstance(body["groups"], dict):
                raise ValueError
            db.execute("delete from team_grants where repo=?", (repo,))
            for team, level in body["groups"].items():
                if (
                    level not in ("reader", "writer")
                    or not db.execute(
                        "update teams set revision=revision where team=?", (team,)
                    ).rowcount
                ):
                    raise ValueError
                db.execute(
                    "insert into team_grants values (?,?,?)", (repo, team, level)
                )
        return True
    if body["action"] not in ("rotate", "revoke"):
        raise ValueError
    table = {"download": "clients", "receive": "receivers", "export": "exports"}.get(
        body.get("purpose", "receive")
    )
    if not table:
        raise ValueError
    db.execute(f"delete from {table} where repo=?", (repo,))
    if body["action"] == "rotate":
        if (
            db.execute("select kind from formats where repo=?", (repo,)).fetchone()[0]
            == "oci"
        ):
            raise ValueError
        if (
            table in ("receivers", "exports")
            and not db.execute(
                "select 1 from sources where repo=? and mode='hosted'", (repo,)
            ).fetchone()
        ):
            raise ValueError
        key = secrets.token_urlsafe(32)
        days = body.get("days", 1)
        if type(days) != int or days not in (
            (1,) if table == "clients" else (1, 7, 30)
        ):
            raise ValueError
        expires = int(time.time()) + days * 86400
        db.execute(
            f"insert into {table} values (?,?,?)",
            (repo, hashlib.sha256(key.encode()).hexdigest(), expires),
        )
        return dict(key=key, expires=expires)
    return True


def receiver(db, repo, header, export=False):
    prefix = "Export " if export else "Replica "
    table = "exports" if export else "receivers"
    if not header.startswith(prefix):
        raise Forbidden
    row = db.execute(
        f"select token_hash,expires from {table} where repo=?", (repo,)
    ).fetchone()
    if (
        not row
        or row[1] <= time.time()
        or not hmac.compare_digest(
            row[0], hashlib.sha256(header[len(prefix) :].encode()).hexdigest()
        )
    ):
        raise Forbidden


def package_client(db, repo, header):
    if not header.startswith("Basic "):
        return False
    try:
        credential = base64.b64decode(header[6:], validate=True)
    except ValueError:
        return False
    if not credential.startswith(b"__token__:"):
        return False
    row = db.execute(
        "select token_hash,expires from clients where repo=?", (repo,)
    ).fetchone()
    if (
        not row
        or row[1] <= time.time()
        or not hmac.compare_digest(row[0], hashlib.sha256(credential[10:]).hexdigest())
    ):
        raise Forbidden
    return True
