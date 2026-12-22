"""Uplink artifact services."""

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import sqlite3
import ssl
import tempfile
import threading
import time
from contextlib import closing
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from uplink import (
    oidc,
    workers,
    assignments,
    backup,
    blobs,
    policies,
    peers,
    providers,
    registry,
    registry_auth,
    oci_index,
    tags,
    sessions,
    sources,
    telemetry,
    activity,
    storage,
    lifecycle,
    transfers,
    upstream,
)
from uplink.connections import Budget, Busy
from uplink.volume_health import VolumeHealth
from uplink.http_policy import LimitedServer, allowed
from uplink.sessions import (
    COOKIE,
    LOCAL,
    admin_secret,
    derive,
)
from uplink.sessions import authorized as authorized

ROOT = Path("data")
volume_health = VolumeHealth(ROOT)
MIRROR = Path(os.getenv("UPLINK_MIRROR", "data/mirror"))


ROLE = os.getenv("UPLINK_ROLE", "all")
DSN = os.getenv("DATABASE_URL")
if ROLE != "all" and not DSN:
    raise RuntimeError("Split services require DATABASE_URL")

if DSN:
    budget = Budget(int(os.getenv("UPLINK_DB_CONNECTIONS", "12")))


def connect():
    if DSN:
        return budget.open(DSN)
    return sqlite3.connect(ROOT / "index.db", timeout=30)


def init():
    ROOT.mkdir(exist_ok=True)
    with closing(connect()) as db, db:
        if DSN:
            db.execute("select pg_advisory_xact_lock(71021)")
        else:
            db.execute("pragma journal_mode=wal")
        schema = """
        create table if not exists sessions(id text primary key, name text, role text, proof text, csrf text, created bigint, touched bigint);
        create index if not exists session_owner on sessions(name);
        create table if not exists accounts(name text primary key, role text, salt text, verifier text);
        create table if not exists repos(name text primary key, enabled integer default 0);
        create table if not exists files(repo text, path text, digest text, metadata text,
            copied integer default 0, primary key(repo,path));
        create index if not exists pending on files(repo,copied);
        """
        schema += (
            assignments.SCHEMA
            + backup.SCHEMA
            + telemetry.SCHEMA
            + providers.SCHEMA
            + policies.SCHEMA
            + peers.SCHEMA
            + storage.SCHEMA
            + tags.SCHEMA
            + registry_auth.SCHEMA
            + oci_index.SCHEMA
            + sources.SCHEMA
            + """
        create table if not exists projects(repo text,path text,project text,primary key(repo,path));
        create index if not exists by_project on projects(repo,project);
        """
        )
        for statement in schema.strip().rstrip(";").split(";"):
            db.execute(statement)
        activity.migrate(db)
        if (
            LOCAL
            and admin_secret()
            and not db.execute("select 1 from accounts where name='admin'").fetchone()
        ):
            salt = secrets.token_hex(16)
            db.execute(
                "insert into accounts values ('admin','pending',?,?) on conflict do nothing",
                (salt, derive(admin_secret(), salt)),
            )


def configure(names, action, guard=None, kind="generic", options=None):
    if kind not in policies.KINDS:
        raise ValueError
    if not names or any(
        not re.fullmatch("[a-z0-9][a-z0-9._-]{0,99}", n) for n in names
    ):
        raise ValueError
    with closing(connect()) as db, db:
        if guard:
            guard(db)
        if DSN:
            db.execute("select pg_advisory_xact_lock(71022)")
        elif not db.in_transaction:
            db.execute("begin immediate")
        credentials = (options or {}).get("credentialAction", "keep") != "keep"
        if credentials and (len(names) != 1 or action not in ("create", "settings")):
            raise ValueError
        if action == "delete_remote" and len(names) == 1:
            if sources.config(db, names[0])["mode"] != "remote":
                raise policies.Forbidden
            storage.lock(db, names[0])
            lifecycle.archive_repo(db, names[0], options or {})
            storage.audit(
                db,
                getattr(getattr(guard, "__self__", None), "user", "admin"),
                names[0],
                "archive",
            )
        elif action == "create":
            for name in names:
                created = db.execute(
                    "insert into repos(name) values (?) on conflict do nothing", (name,)
                )
                if created.rowcount:
                    db.execute(
                        "insert into formats(repo,kind) values (?,?)", (name, kind)
                    )
                elif (
                    db.execute(
                        "select kind from formats where repo=?", (name,)
                    ).fetchone()[0]
                    != kind
                ):
                    raise policies.Conflict
                if credentials and not created.rowcount:
                    raise policies.Conflict
                sources.save(db, name, kind, options or {}, bool(created.rowcount))
        elif action == "settings" and len(names) == 1:
            row = db.execute(
                "select kind from formats where repo=?", (names[0],)
            ).fetchone()
            if not row:
                raise LookupError
            if credentials and (
                options.get("generation") != sources.config(db, names[0])["generation"]
                or "revision" not in options
            ):
                raise policies.Conflict
            sources.save(db, names[0], row[0], options, False)
        else:
            if action not in ("enable", "remove"):
                raise ValueError
            for name in names:
                if (
                    sources.config(db, name)["mode"] != "hosted"
                    or db.execute(
                        "select kind from formats where repo=?", (name,)
                    ).fetchone()[0]
                    == "oci"
                ):
                    raise ValueError
                if not db.execute(
                    "update repos set enabled=? where name=?",
                    (int(action == "enable"), name),
                ).rowcount:
                    raise ValueError
        if credentials:
            registry_auth.update(
                db,
                names[0],
                options,
                getattr(getattr(guard, "__self__", None), "user", "admin"),
            )


def store(repo, path, stream, length, metadata, guard=None):
    return transfers.store(connect, ROOT, repo, path, stream, length, metadata, guard)


def replicate():
    with closing(connect()) as db:
        jobs = db.execute("""select repo,path,digest,metadata from repos join files
            on name=repo where enabled=1 and copied=0 limit 32""").fetchall()
        db.commit()
        for repo, path, digest, metadata in jobs:
            dest = MIRROR / repo
            dest.mkdir(parents=True, exist_ok=True)
            if not (dest / digest).exists():
                with tempfile.NamedTemporaryFile(dir=dest, delete=False) as tmp:
                    with (
                        blobs.materialize(ROOT, digest, scratch=MIRROR) as source,
                        source.open("rb") as src,
                    ):
                        shutil.copyfileobj(src, tmp, 1048576)
                os.replace(tmp.name, dest / digest)
            with db.transaction() if DSN else db:
                if not DSN:
                    db.execute("begin immediate")
                if db.execute(
                    """update files set copied=1 where repo=? and path=? and digest=?
                    and metadata=? and repo in (select name from repos where enabled=1)""",
                    (repo, path, digest, metadata),
                ).rowcount:
                    key = hashlib.sha256(path.encode()).hexdigest()
                    manifest = dest / (key + ".tmp")
                    manifest.write_text(
                        json.dumps(
                            dict(
                                path=path, sha256=digest, metadata=json.loads(metadata)
                            )
                        )
                    )
                    manifest.replace(dest / (key + ".json"))
        return len(jobs)


def worker():
    while True:
        try:
            if replicate():
                continue
        except Exception as error:
            print("Mirror error", error, flush=True)
        time.sleep(2)


def identity(header):
    return sessions.identify(header, connect)


class Handler(sessions.SessionMixin, BaseHTTPRequestHandler):
    connect = staticmethod(connect)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'",
        )
        super().end_headers()

    def redirect(self):
        self.send_response(303)
        self.send_header("Location", "/sign-in")
        self.end_headers()

    def html(self, file):
        content_type = {
            ".css": "text/css",
            ".js": "text/javascript",
            ".html": "text/html",
        }[Path(file).suffix]
        data = (
            (
                Path(__file__).resolve().parents[3]
                / "frontend"
                / {".css": "styles", ".js": "scripts", ".html": ""}[Path(file).suffix]
                / file
            )
            .read_bytes()
            .replace(
                b"__REGISTRY_KEY__",
                b"on" if os.getenv("UPLINK_REGISTRY_KEY") else b"off",
            )
            .replace(b"__MODE__", b"local" if LOCAL else b"jwt")
        )
        if file == "signin.html":
            enabled = False
            if LOCAL and oidc.deployment():
                with closing(connect()) as db:
                    enabled = oidc.active(providers.get(db, "oidc")) and not db.execute(
                        "select 1 from accounts where role='pending'"
                    ).fetchone()
            data = data.replace(b"__OIDC__", b"" if enabled else b"hidden")
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.end_headers()
        self.wfile.write(data)

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    server_version = "Uplink"
    sys_version = ""

    def send_response(self, code, message=None):
        self.status = code
        super().send_response(code, message)

    def handle_request(self):
        started = time.monotonic()
        activity.begin()
        try:
            self.process_http()
        except Busy:
            if not hasattr(self, "status"):
                self.send_error(503)
            self.close_connection = True
        finally:
            telemetry.observe(self, started)

    def process_http(self):
        # The gateway handles chunked OCI uploads separately. Uplink requires
        # unambiguous sizes for file uploads and single-valued credentials.
        if "Transfer-Encoding" in self.headers or any(
            len(self.headers.get_all(name, [])) > 1
            for name in (
                "Content-Length",
                "Authorization",
                "Cookie",
                "X-Uplink-Session",
            )
        ):
            return self.send_error(400)
        if not re.fullmatch(r"[0-9]{1,19}", self.headers.get("Content-Length", "0")):
            return self.send_error(400)
        try:
            methods = allowed(urlsplit(self.path).path)
        except ValueError:
            return self.send_error(400)
        if not methods:
            return self.send_error(404)
        if self.command not in methods.split():
            self.send_response(405)
            self.send_header("Allow", methods.replace(" ", ", "))
            self.send_header("Content-Length", "0")
            return self.end_headers()
        if self.path == "/ready" and self.command == "GET":
            if ROLE == "transfer" and not volume_health.ready():
                return self.send_error(503)
            with closing(connect()) as db:
                db.execute("select 1 from repos limit 1")
            return self.reply(True)
        try:
            self.dispatch()
        except storage.Capacity:
            self.send_error(507)
        except upstream.Unavailable:
            self.send_error(502)
        except (ConnectionResetError, BrokenPipeError):
            return
        except policies.Forbidden:
            self.send_error(403)
        except policies.Conflict:
            self.send_error(409)
        except LookupError:
            self.send_error(404)
        except PermissionError:
            if LOCAL and self.path.startswith(("/maven/", "/deb/", "/pypi/", "/rpm/")):
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Basic realm="Uplink packages"')
                self.send_header("Content-Length", "0")
                return self.end_headers()
            self.send_error(401)
        except (ValueError, TypeError, KeyError):
            self.send_error(400)

    def dispatch(self):
        path = urlsplit(self.path).path
        transfer = path in (
            "/inventory",
            "/registry-check",
            "/registry-tags",
        ) or path.startswith(
            ("/files/", "/maven/", "/deb/", "/rpm/", "/pypi/", "/receive/")
        )
        if ROLE != "all" and transfer != (ROLE == "transfer"):
            return self.send_error(404)
        if self.command == "GET" and self.path in (
            "/theme.js",
            "/index.js",
            "/policy-editor.js",
            "/backups.js",
            "/monitoring.js",
            "/replication.js",
            "/storage.js",
            "/tags.js",
            "/manage.js",
            "/admin.js",
            "/index.css",
            "/signin.js",
            "/signin.css",
        ):
            return self.html(path[1:])
        if path == "/registry-check":
            user = identity(self.headers.get("Authorization", ""))
            if not user:
                self.send_response(401)
                self.send_header(
                    "WWW-Authenticate", 'Basic realm="Uplink"' if LOCAL else "Bearer"
                )
                return self.end_headers()
            with closing(connect()) as db:
                try:
                    self.user = user[0]
                    if self.headers.get("X-Registry-Cache") == "1":
                        from uplink import oci_cache

                        return oci_cache.serve(
                            self,
                            db,
                            ROOT,
                            self.headers.get("X-Registry-Path", ""),
                            self.command,
                            user,
                        )
                    if self.headers.get("X-Registry-List") == "1":
                        if self.headers.get("X-Registry-Method") != "GET":
                            raise policies.Forbidden
                        try:
                            obj, link = tags.listing(
                                db, ROOT, self.headers.get("X-Registry-Path", ""), *user
                            )
                        except LookupError:
                            return self.send_error(404)
                        data = json.dumps(obj).encode()
                        self.send_response(200)
                        self.send_header("Content-Type", "application/json")
                        self.send_header(
                            "Docker-Distribution-Api-Version", "registry/2.0"
                        )
                        self.send_header("Content-Length", str(len(data)))
                        if link:
                            self.send_header("Link", link)
                        self.end_headers()
                        return self.wfile.write(data)
                    target = registry.resolve(
                        db,
                        ROOT,
                        self.headers.get("X-Registry-Method"),
                        self.headers.get("X-Registry-Path", ""),
                        *user,
                    )
                except (LookupError, ValueError):
                    raise policies.Forbidden
            self.send_response(204)
            if target:
                self.send_header("X-Registry-Target", target)
            return self.end_headers()
        self.sid = ""
        self.auth = self.headers.get("Authorization", "")
        self.token = self.headers.get("X-Uplink-Session", "")
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        if COOKIE in cookie:
            self.sid = sessions.digest(cookie[COOKIE].value)
        if self.command == "GET" and path in ("/", "/sign-in", "/console"):
            if self.path not in ("/sign-in", "/console"):
                return self.redirect()
            if path == "/sign-in":
                return self.html("signin.html")
            if not self.sid or not self.session(page=True):
                return self.redirect()
            return self.html("index.html")
        if self.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
            return self.send_error(403)
        # Optional exporter token cannot start a session or read named activity.
        if self.path == "/metrics?format=prometheus" and not (self.sid or self.token):
            token = os.getenv("UPLINK_SCRAPE_TOKEN", "")
            if token and hmac.compare_digest(
                self.auth.encode(), ("Bearer " + token).encode()
            ):
                with closing(connect()) as db:
                    content = telemetry.prometheus(db)
                self.send_response(200)
                self.send_header(
                    "Content-Type", "text/plain; version=0.0.4; charset=utf-8"
                )
                self.send_header("Content-Length", str(len(content)))
                self.end_headers()
                return self.wfile.write(content)
            raise PermissionError
        if path == "/session" and self.command == "POST":
            return self.login()
        if path.startswith("/receive/"):
            return transfers.serve(self, connect, ROOT)
        if (
            LOCAL
            and transfer
            and path not in ("/inventory", "/registry-tags")
            and self.command in ("GET", "HEAD")
            and not (self.sid or self.token)
        ):
            with closing(connect()) as db:
                if policies.package_client(db, path.split("/")[2], self.auth):
                    self.user = "key/" + path.split("/")[2]
                    self.package_access = True
                    return transfers.serve(self, connect, ROOT)
        if self.sid or self.token:
            user = self.session()
        elif self.headers.get("Sec-Fetch-Mode") and self.command != "GET":
            user = None
        else:
            user = identity(self.auth)
        if not user:
            raise PermissionError
        if self.path == "/logout" and self.command == "POST" and self.sid:
            with closing(connect()) as db, db:
                db.execute("delete from sessions where id=?", (self.sid,))
            self.send_response(204)
            self.set_cookie("", 0)
            return self.end_headers()
        self.user, self.role = user
        target = path
        if self.role != "admin" and (
            target
            in (
                "/users",
                "/policies",
                "/sources",
                "/groups",
                "/integrations",
                "/access",
                "/rules",
                "/metrics",
                "/replication",
                "/storage",
                "/registry-tags",
                "/backups",
            )
            or self.command == "POST"
            or (self.command == "PUT" and self.role != "writer")
        ):
            return self.send_error(403)
        try:
            if target == "/inventory" and self.command == "GET":
                q = parse_qs(urlsplit(self.path).query)
                with closing(connect()) as db:
                    if policies.check(db, q["repo"][0], self.user, self.role) != "oci":
                        raise LookupError
                    return self.reply(
                        registry.browse(
                            db,
                            ROOT,
                            q["repo"][0],
                            self.user,
                            self.role,
                            q.get("q", [""])[0],
                            q.get("after", [""])[0],
                        )
                    )
            if path == "/registry-tags":
                return self.route()
            if transfer:
                return transfers.serve(self, connect, ROOT)
            self.route()
        except (ValueError, TypeError):
            self.send_error(400)
        except LookupError:
            self.send_error(404)

    do_DELETE = do_PATCH = do_OPTIONS = do_HEAD = do_GET = do_POST = do_PUT = (
        handle_request
    )

    def route(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        length = int(self.headers.get("Content-Length", -1))
        if self.command != "GET" and (
            length < 0 or "Transfer-Encoding" in self.headers
        ):
            return self.send_error(411)
        if self.command == "POST" and url.path in (
            "/repos",
            "/users",
            "/policies",
            "/groups",
            "/integrations",
            "/rules",
            "/replication",
            "/storage",
            "/registry-tags",
            "/backups",
        ):
            if length > 65536 or self.headers.get("Content-Type") != "application/json":
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if not isinstance(body, dict):
                raise ValueError
            if url.path == "/registry-tags":
                with closing(connect()) as db, db:
                    self.guard(db)
                    result = tags.change(db, ROOT, body, self.user)
                return self.reply(result)
            if url.path == "/storage":
                with closing(connect()) as db, db:
                    self.guard(db)
                    result = lifecycle.change(db, body, self.user)
                return self.reply(result)
            if url.path == "/replication":
                with closing(connect()) as db, db:
                    self.guard(db)
                    lifecycle.serialize(db)
                    result = peers.update(db, body)
                return self.reply(result)
            if url.path in ("/rules", "/backups"):
                with closing(connect()) as db, db:
                    self.guard(db)
                    if url.path == "/rules" and DSN:
                        db.execute("select pg_advisory_xact_lock(71022)")
                    result = (
                        assignments.save(db, body)
                        if url.path == "/rules"
                        else backup.update(db, body, self.user)
                    )
                return self.reply(result)
            if url.path in ("/groups", "/integrations"):
                with closing(connect()) as db, db:
                    self.guard(db)
                    if url.path == "/groups":
                        result = policies.change_team(db, body)
                        # Re-enrollment must never reactivate a previously removed session.
                        db.execute(
                            "delete from sessions where name like 'oidc/%' and "
                            "not exists (select 1 from members where subject=sessions.name)"
                        )
                    elif LOCAL:
                        result = providers.update(db, body)
                    else:
                        raise policies.Forbidden
                return self.reply(result)
            if url.path == "/policies":
                with closing(connect()) as db, db:
                    self.guard(db)
                    result = policies.change(db, body)
                return self.reply(result)
            if url.path == "/users":
                sessions.account(connect, body, self.guard)
                return self.reply(True)
            if not isinstance(body["names"], list):
                raise ValueError
            configure(
                body["names"],
                body["action"],
                self.guard,
                body.get("kind", "generic"),
                body,
            )
            return self.reply(True)
        with closing(connect()) as db:
            if self.command == "GET":
                if url.path == "/registry-tags":
                    return self.reply(tags.state(db, ROOT, query))
                if url.path == "/storage":
                    return self.reply(lifecycle.state(db, query))
                if url.path == "/replication":
                    return self.reply(peers.listing(db))
                if url.path == "/rules":
                    return self.reply(assignments.listing(db))
                if url.path == "/backups":
                    return self.reply(backup.state(db))
                if url.path == "/metrics":
                    if query.get("view") == ["logs"]:
                        return self.reply(activity.logs(db, query))
                    return self.reply(
                        telemetry.dashboard(db, int(query.get("hours", ["1"])[0]))
                    )
                if url.path == "/access":
                    return self.reply(
                        dict(
                            repositories=db.execute(
                                "select formats.repo,kind,mode,restricted from formats join sources using(repo) order by formats.repo"
                            ).fetchall(),
                            types=db.execute(
                                "select kind,restricted from type_rules order by kind"
                            ).fetchall(),
                            users=[
                                x[0]
                                for x in db.execute(
                                    "select name from accounts order by name"
                                )
                            ],
                            groups=policies.teams(db),
                            oidcPrefix=oidc.deployment().get("prefix", ""),
                        )
                    )
                if url.path == "/groups":
                    return self.reply(policies.teams(db))
                if url.path == "/integrations":
                    return self.reply(
                        dict(
                            local=LOCAL,
                            ldap=providers.get(db, "ldap"),
                            oauth=providers.get(db, "oauth"),
                            oidc=providers.get(db, "oidc"),
                            oidcSite=oidc.deployment(),
                            issuer=os.getenv("UPLINK_ISSUER", ""),
                        )
                    )
                if url.path == "/me":
                    return self.reply([self.user, self.role])
                if url.path == "/users":
                    return self.reply(
                        db.execute(
                            "select name,role from accounts where name!='admin' order by name"
                        ).fetchall()
                    )
                if url.path == "/sources":
                    name = query["repo"][0]
                    cfg = sources.config(db, name)
                    cfg.update(sources.dependencies(db, name))
                    cfg.update(registry_auth.status(db, name))
                    cfg["blockers"] = lifecycle.blockers(db, name)
                    return self.reply(cfg)
                if url.path == "/policies":
                    return self.reply(policies.describe(db, query["repo"][0]))
                if url.path == "/artifacts":
                    policies.check(db, query["repo"][0], self.user, self.role)
                    items = sources.members(db, query["repo"][0], self)
                    return self.reply(
                        sources.artifacts(
                            db,
                            items,
                            query.get("after", [""])[0],
                            query.get("q", [""])[0],
                        )
                    )
            if self.command == "GET" and url.path == "/repos":
                return self.reply(
                    policies.repositories(
                        db,
                        self.user,
                        self.role,
                        query.get("after", [""])[0],
                        query.get("q", [""])[0],
                    )
                )
            raise LookupError


def main():
    init()
    telemetry.start(connect, ROLE)
    if ROLE == "transfer":
        volume_health.start()
    if ROLE in ("worker", *workers.LOCKS):
        selected = workers.tasks(ROLE, os.getenv("UPLINK_BACKUP") == "1")
        jobs = {
            "maintenance": [lambda: lifecycle.worker(connect, ROOT)],
            "replication": [worker],
            "backup": [lambda: backup.run(connect, ROOT, MIRROR)],
        }
        if os.getenv("UPLINK_REPLICATION_KEY"):
            jobs["replication"].append(lambda: peers.worker(connect, ROOT))
        workers.supervise(connect, {task: jobs[task] for task in selected})
    elif ROLE in ("all", "transfer", "api"):
        if ROLE == "all":
            for run in (lifecycle.worker, peers.worker):
                threading.Thread(target=run, args=(connect, ROOT), daemon=True).start()
            threading.Thread(target=worker, daemon=True).start()
        server = LimitedServer(
            (
                "127.0.0.1" if ROLE == "all" else "0.0.0.0",
                int(os.getenv("PORT", "8080")),
            ),
            Handler,
            int(os.getenv("UPLINK_MAX_CONNECTIONS", "32")),
        )
        if os.getenv("UPLINK_TLS") == "1":
            server.tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.tls.minimum_version = ssl.TLSVersion.TLSv1_2
            server.tls.load_cert_chain("/tls/tls.crt", "/tls/tls.key")
        server.serve_forever()
    else:
        raise ValueError("Unknown UPLINK_ROLE")
