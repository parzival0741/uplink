"""Request-local cache decisions, persisted with the existing HTTP observation."""

from contextvars import ContextVar
import json
import re
import time
from urllib.parse import urlsplit

_trace = ContextVar("cache_trace", default=None)


def begin():
    _trace.set([])


def note(repo, event, message):
    # Only pass validated member names and application-authored descriptions.
    events = _trace.get()
    if events is None:
        return
    if len(events) < 64:
        events.append([repo, event, message])
    elif len(events) == 64:
        events.append(["", "limit", "Additional decisions omitted"])


def finish():
    events = _trace.get()
    _trace.set(None)
    return json.dumps(events, separators=(",", ":")) if events else None


def migrate(db):
    # Keep old PostgreSQL writers compatible during a rolling upgrade.
    if hasattr(db, "pgconn"):
        db.execute("alter table observations add column if not exists decisions text")
    elif "decisions" not in {
        r[1] for r in db.execute("pragma table_info(observations)")
    }:
        db.execute("alter table observations add column decisions text")


def logs(db, query):
    def option(key, default=""):
        return query.get(key, [default])[0]

    hours = int(option("hours", "24"))
    repo = option("repo")
    category = option("filter")
    term = option("q").strip().lower()
    if (
        hours not in (1, 3, 6, 24)
        or len(term) > 100
        or (repo and not re.fullmatch("[a-z0-9][a-z0-9._-]{0,99}", repo))
    ):
        raise ValueError
    args = [int(time.time()) - hours * 3600]
    where = ["ts>=?"]

    def literal(value):
        return value.replace("!", "!!").replace("_", "!_").replace("%", "!%")

    if repo:
        prefixes = ("files", "rpm", "pypi", "deb", "maven", "receive", "v2")
        where.append(
            "("
            + " or ".join(
                ["path like ? escape '!'"] * len(prefixes)
                + ["decisions like ? escape '!'"]
            )
            + ")"
        )
        args.extend(
            ["/" + prefix + "/" + literal(repo) + "/%" for prefix in prefixes]
            + ['%["' + literal(repo) + '",%']
        )
    if category == "errors":
        where.append("(status>=400 or decisions like ? or decisions like ?)")
        args.extend(['%,"error",%', '%,"fallback",%'])
    elif category == "4xx":
        where.append("status between 400 and 499")
    elif category == "5xx":
        where.append("status>=500")
    elif category == "backups":
        where.append("1=0")
    elif category == "cache":
        where.append("decisions is not null")
    elif category:
        raise ValueError
    if term:
        where.append(
            """(lower(path) like ? escape '!' or lower(actor) like ? escape '!' or lower(decisions) like ? escape '!')"""
        )
        args.extend(["%" + literal(term) + "%"] * 3)
    rows = db.execute(
        "select ts,actor,client,method,path,status,ms,bytes,decisions from observations where "
        + " and ".join(where)
        + " order by ts desc limit 201",
        tuple(args),
    ).fetchall()
    jobs = []
    if category in ("", "errors", "backups") and (not repo or category == "backups"):
        query_sql = """select j.id,started,finished,status,location,size,detail,coalesce(actor,'unknown')
         from backup_jobs j left join backup_triggers using(id)
         where (started>=? or finished>=? or status in ('running','queued'))"""
        params = [args[0], args[0]]
        if category == "errors":
            query_sql += " and status='failed'"
        if term:
            query_sql += " and lower(j.id||' '||location||' '||status||' '||detail||' '||coalesce(actor,'')) like ? escape '!'"
            params.append("%" + literal(term) + "%")
        jobs = db.execute(
            query_sql + " order by started desc limit 201", params
        ).fetchall()
    remotes = []
    for name, kind, origin, offline in db.execute(
        "select repo,kind,origin,offline from sources join formats using(repo) where mode='remote' order by repo"
    ):
        count = None
        if name == repo:
            count = db.execute(
                "select count(*) from files where repo=?", (name,)
            ).fetchone()[0]
        remotes.append(
            dict(
                name=name,
                kind=kind,
                host=urlsplit(origin).hostname,
                offline=bool(offline),
                count=count,
            )
        )
    return dict(
        repos=[row[0] for row in db.execute("select repo from sources order by repo")],
        remotes=remotes,
        jobs=jobs[:200],
        more=len(rows) > 200 or len(jobs) > 200,
        rows=[[*row[:8], json.loads(row[8] or "[]")] for row in rows[:200]],
    )
