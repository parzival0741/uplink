"""Repository scopes narrow the user's global role. Administrators retain recovery access."""

import base64
import hashlib
import hmac
import secrets
import time

SCHEMA = """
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


def check(db, repo, user, role, write=False):
    row = db.execute(
        """select kind,restricted,level from formats left join grants
       on grants.repo=formats.repo and subject=? where formats.repo=?""",
        (user, repo),
    ).fetchone()
    if not row:
        raise LookupError
    kind, restricted, level = row
    if role != "admin":
        if restricted and not level:
            raise Forbidden
        if write and (role != "writer" or (restricted and level != "writer")):
            raise Forbidden
    return kind


def repositories(db, user, role, after, search):
    return db.execute(
        """select name,enabled,
        (select count(*) from files where repo=name and copied=0),kind,restricted,
        case when ?='admin' or (?='writer' and (restricted=0 or level='writer')) then 1 else 0 end,mode
        from repos join sources on sources.repo=name join formats on formats.repo=name left join grants on grants.repo=name and subject=?
        where name>? and name like ? and (?='admin' or restricted=0 or level is not null)
        order by name limit 101""",
        (role, role, user, after, "%" + search + "%", role),
    ).fetchall()


def describe(db, repo):
    row = db.execute(
        "select restricted,revision from formats where repo=?", (repo,)
    ).fetchone()
    if not row:
        raise LookupError
    grant = db.execute("select expires from receivers where repo=?", (repo,)).fetchone()
    return dict(
        restricted=bool(row[0]),
        revision=row[1],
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
    if not db.execute(
        "update formats set revision=revision+1 where repo=? and revision=?",
        (repo, body["revision"]),
    ).rowcount:
        raise Conflict
    if body["action"] == "policy":
        grants = body["grants"]
        if type(body["restricted"]) != bool or not isinstance(grants, dict):
            raise ValueError
        db.execute(
            "update formats set restricted=? where repo=?",
            (int(body["restricted"]), repo),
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
        return True
    if body["action"] not in ("rotate", "revoke"):
        raise ValueError
    table = "clients" if body.get("purpose") == "download" else "receivers"
    db.execute(f"delete from {table} where repo=?", (repo,))
    if body["action"] == "rotate":
        if (
            table == "receivers"
            and not db.execute(
                "select 1 from sources where repo=? and mode='hosted'", (repo,)
            ).fetchone()
        ):
            raise ValueError
        key = secrets.token_urlsafe(32)
        expires = int(time.time()) + 86400
        db.execute(
            f"insert into {table} values (?,?,?)",
            (repo, hashlib.sha256(key.encode()).hexdigest(), expires),
        )
        return dict(key=key, expires=expires)
    return True


def receiver(db, repo, header):
    if not header.startswith("Replica "):
        raise Forbidden
    row = db.execute(
        "select token_hash,expires from receivers where repo=?", (repo,)
    ).fetchone()
    if (
        not row
        or row[1] <= time.time()
        or not hmac.compare_digest(
            row[0], hashlib.sha256(header[8:].encode()).hexdigest()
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
