"""Uplink artifact services."""

import base64
from http.cookies import SimpleCookie
import hashlib
import hmac
import json
import os
import secrets
import re
import shutil
import sqlite3
import tempfile
import threading
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path("data")
MIRROR = Path(os.getenv("UPLINK_MIRROR", "data/mirror"))


ROLE = os.getenv("UPLINK_ROLE", "all")
DSN = os.getenv("DATABASE_URL")
if ROLE != "all" and not DSN:
    raise RuntimeError("Split services require DATABASE_URL")
if DSN:
    import psycopg

    class PostgreSQL(psycopg.Connection):
        def execute(self, query, params=None):
            return super().execute(query.replace("?", "%s"), params)


def connect():
    if DSN:
        return PostgreSQL.connect(DSN, connect_timeout=5)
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
        for statement in schema.strip().rstrip(";").split(";"):
            db.execute(statement)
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


def configure(names, action, guard=None):
    if not names or any(
        not re.fullmatch("[a-z0-9][a-z0-9._-]{0,99}", n) for n in names
    ):
        raise ValueError
    with closing(connect()) as db, db:
        if guard:
            guard(db)
        if action == "create":
            for name in names:
                db.execute(
                    "insert into repos(name) values (?) on conflict do nothing", (name,)
                )
        else:
            if action not in ("enable", "remove"):
                raise ValueError
            for name in names:
                if not db.execute(
                    "update repos set enabled=? where name=?",
                    (int(action == "enable"), name),
                ).rowcount:
                    raise ValueError


def store(repo, path, stream, length, metadata, guard=None):
    if not isinstance(metadata, dict) or any(type(v) != str for v in metadata.values()):
        raise ValueError
    with closing(connect()) as db, db:
        if not db.execute("select 1 from repos where name=?", (repo,)).fetchone():
            raise LookupError
    sha = hashlib.sha256()
    with tempfile.NamedTemporaryFile(dir=ROOT) as tmp:
        while length:
            chunk = stream.read(min(length, 1048576))
            if not chunk:
                raise ValueError
            tmp.write(chunk)
            sha.update(chunk)
            length -= len(chunk)
        tmp.flush()
        digest = sha.hexdigest()
        with closing(connect()) as db, db:
            if guard:
                guard(db)
            try:
                os.link(tmp.name, ROOT / digest)
            except FileExistsError:
                pass
            db.execute(
                "insert into files values (?,?,?,?,0) on conflict(repo,path) do update set digest=excluded.digest, metadata=excluded.metadata,copied=0",
                (repo, path, digest, json.dumps(metadata)),
            )
        return digest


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
                    with (ROOT / digest).open("rb") as src:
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


def authorized(header):
    file = os.getenv("TOKEN_FILE")
    token = Path(file).read_text().strip() if file else os.getenv("UPLINK_TOKEN")
    return bool(
        token and hmac.compare_digest(header.encode(), ("Bearer " + token).encode())
    )


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()


def identity(header):
    if os.getenv("UPLINK_AUTH", "local") != "local":
        if os.environ["UPLINK_AUTH"] != "jwt":
            return None
        from trust import authenticate

        return authenticate(header)
    with closing(connect()) as db:
        if db.execute(
            "select 1 from accounts where name='admin' and role='pending'"
        ).fetchone():
            return None
    if authorized(header):
        return "admin", "admin"
    if header.startswith("Basic "):
        try:
            name, password = (
                base64.b64decode(header[6:], validate=True).decode().split(":", 1)
            )
        except ValueError:
            return None
        with closing(connect()) as db:
            row = db.execute(
                "select role,salt,verifier from accounts where name=?", (name,)
            ).fetchone()
        if row and hmac.compare_digest(derive(password, row[1]), row[2]):
            return name, row[0]
    return None


def account(body, guard=None):
    name = body["name"]
    if name == "admin" or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,63}", name):
        raise ValueError
    with closing(connect()) as db, db:
        if guard:
            guard(db)
        db.execute("delete from sessions where name=?", (name,))
        if body["action"] == "disable":
            db.execute("delete from accounts where name=?", (name,))
            return
        role = body["role"]
        password = body["password"]
        if (
            body["action"] != "save"
            or role not in ("admin", "writer", "reader")
            or not isinstance(password, str)
            or len(password) < 12
        ):
            raise ValueError
        salt = secrets.token_hex(16)
        db.execute(
            """insert into accounts values (?,?,?,?) on conflict(name)
          do update set role=excluded.role,salt=excluded.salt,verifier=excluded.verifier""",
            (name, role, salt, derive(password, salt)),
        )


LOCAL = os.getenv("UPLINK_AUTH", "local") == "local"
SECURE = os.getenv("UPLINK_SECURE_COOKIE", "true") == "true"
COOKIE = "__Host-uplink" if SECURE else "uplink_lab"


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def admin_secret():
    path = os.getenv("PASSWORD_FILE")
    return Path(path).read_text().strip() if path else os.getenv("UPLINK_PASSWORD", "")


class Handler(BaseHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'; object-src 'none'",
        )
        super().end_headers()

    def redirect(self):
        self.send_response(303)
        self.send_header("Location", "/sign-in")
        self.end_headers()

    def html(self, file):
        data = (
            Path(__file__)
            .with_name(file)
            .read_bytes()
            .replace(b"__MODE__", b"local" if LOCAL else b"jwt")
        )
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(data)

    def set_cookie(self, value, age):
        self.send_header(
            "Set-Cookie",
            f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
            + ("; Secure" if SECURE else ""),
        )

    def login(self):
        n = int(self.headers.get("Content-Length", "-1"))
        if (
            self.path != "/session"
            or self.headers.get("X-Uplink-Login") != "1"
            or self.headers.get("Content-Type") != "application/json"
            or "Transfer-Encoding" in self.headers
            or not 0 < n <= 4096
        ):
            return self.send_error(400)
        body = json.loads(self.rfile.read(n))
        if not isinstance(body, dict):
            raise ValueError
        if LOCAL:
            name, password = body["username"], body["password"]
            if not isinstance(password, str) or not re.fullmatch(
                "[a-z0-9][a-z0-9._-]{0,63}", name
            ):
                raise ValueError
            with closing(connect()) as db, db:
                pending = db.execute(
                    "select salt,verifier from accounts where name='admin' and role='pending'"
                ).fetchone()
                if pending:
                    if name != "admin" or not hmac.compare_digest(
                        derive(password, pending[0]), pending[1]
                    ):
                        raise PermissionError
                    if "replacement" not in body:
                        return self.reply({"reset": True})
                    replacement = body["replacement"]
                    if (
                        not isinstance(replacement, str)
                        or not 12 <= len(replacement.strip()) <= 256
                        or replacement.strip() == password.strip()
                    ):
                        raise ValueError
                    salt = secrets.token_hex(16)
                    if not db.execute(
                        "update accounts set role='admin',salt=?,verifier=? where name='admin' and role='pending' and verifier=?",
                        (salt, derive(replacement, salt), pending[1]),
                    ).rowcount:
                        raise PermissionError
                    db.execute("delete from sessions")
                    return self.reply({"changed": True})
                if "replacement" in body:
                    raise PermissionError
            user = identity(
                "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()
            )
        else:
            user = identity(self.auth)
        if not user:
            raise PermissionError
        name, role = user
        raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        with closing(connect()) as db, db:
            proof = "jwt"
            if LOCAL:
                row = db.execute(
                    "select role,salt,verifier from accounts where name=?", (name,)
                ).fetchone()
                if (
                    not row
                    or row[0] != role
                    or not hmac.compare_digest(derive(password, row[1]), row[2])
                ):
                    raise PermissionError
                proof = row[2]
            db.execute(
                "delete from sessions where id=? or touched<=? or created<=?",
                (self.sid, now - 900, now - 28800),
            )
            db.execute(
                "insert into sessions values (?,?,?,?,?,?,?)",
                (digest(raw), name, role, proof, digest(csrf), now, now),
            )
        self.send_response(200)
        self.set_cookie(raw, 28800)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"csrf": csrf}).encode())

    def validate(self, db, page=False):
        now = int(time.time())
        row = db.execute(
            "select name,role,proof,csrf from sessions where id=? and touched>? and created>?",
            (self.sid, now - 900, now - 28800),
        ).fetchone()
        if not row:
            return None
        name, role, proof, csrf = row
        download = self.command == "GET" and self.path.startswith("/files/")
        if not (page or download) and not hmac.compare_digest(csrf, digest(self.token)):
            return None
        if not LOCAL:
            if proof != "jwt" or identity(self.auth) != (name, role):
                return None
        elif not db.execute(
            "select 1 from accounts where name=? and role=? and verifier=?",
            (name, role, proof),
        ).fetchone():
            return None
        return name, role

    def session(self, page=False):
        with closing(connect()) as db, db:
            user = self.validate(db, page)
            if user and not page:
                db.execute(
                    "update sessions set touched=? where id=?",
                    (int(time.time()), self.sid),
                )
            return user

    def guard(self, db):
        # Recheck the authorization at commit, after streaming or reading the body.
        if self.sid:
            if not db.execute(
                "update sessions set touched=touched where id=?", (self.sid,)
            ).rowcount:
                raise PermissionError
            user = self.validate(db)
        else:
            user = identity(self.auth)
        if user != (self.user, self.role):
            raise PermissionError

    def reply(self, obj):
        data = json.dumps(obj).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)

    def handle_request(self):
        if self.path == "/ready" and self.command == "GET":
            with closing(connect()) as db:
                db.execute("select 1 from repos limit 1")
            return self.reply(True)
        try:
            self.dispatch()
        except PermissionError:
            self.send_error(401)
        except (ValueError, TypeError, KeyError):
            self.send_error(400)

    def dispatch(self):
        path = urlsplit(self.path).path
        if ROLE != "all" and path.startswith("/files/") != (ROLE == "transfer"):
            return self.send_error(404)
        self.sid = ""
        self.auth = self.headers.get("Authorization", "")
        self.token = self.headers.get("X-Uplink-Session", "")
        cookie = SimpleCookie()
        cookie.load(self.headers.get("Cookie", ""))
        if COOKIE in cookie:
            self.sid = digest(cookie[COOKIE].value)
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
        if path == "/session" and self.command == "POST":
            return self.login()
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
            target == "/users"
            or self.command == "POST"
            or (self.command == "PUT" and self.role != "writer")
        ):
            return self.send_error(403)
        try:
            self.route()
        except (ValueError, TypeError):
            self.send_error(400)
        except LookupError:
            self.send_error(404)

    do_GET = do_POST = do_PUT = handle_request

    def route(self):
        url = urlsplit(self.path)
        query = parse_qs(url.query)
        length = int(self.headers.get("Content-Length", -1))
        if self.command != "GET" and (
            length < 0 or "Transfer-Encoding" in self.headers
        ):
            return self.send_error(411)
        if self.command == "POST" and url.path in ("/repos", "/users"):
            if length > 65536 or self.headers.get("Content-Type") != "application/json":
                raise ValueError
            body = json.loads(self.rfile.read(length))
            if url.path == "/users":
                account(body, self.guard)
                return self.reply(True)
            if not isinstance(body["names"], list):
                raise ValueError
            configure(body["names"], body["action"], self.guard)
            return self.reply(True)
        with closing(connect()) as db:
            if self.command == "GET":
                if url.path == "/me":
                    return self.reply([self.user, self.role])
                if url.path == "/users":
                    return self.reply(
                        db.execute(
                            "select name,role from accounts where name!='admin' order by name"
                        ).fetchall()
                    )
                if url.path == "/artifacts":
                    rows = db.execute(
                        """select path,digest,metadata from files where repo=? and path>? and path like ? order by path limit 101""",
                        (
                            query["repo"][0],
                            query.get("after", [""])[0],
                            "%" + query.get("q", [""])[0] + "%",
                        ),
                    )
                    return self.reply(
                        [
                            [path, digest, json.loads(meta)]
                            for path, digest, meta in rows
                        ]
                    )
            if self.command == "GET" and url.path == "/repos":
                rows = db.execute(
                    """select name,enabled,
                    (select count(*) from files where repo=name and copied=0)
                    from repos where name>? and name like ? order by name limit 101""",
                    (query.get("after", [""])[0], "%" + query.get("q", [""])[0] + "%"),
                )
                return self.reply(rows.fetchall())
            match = re.fullmatch("/files/([^/]+)/(.+)", unquote(url.path))
            if not match:
                raise LookupError
            repo, path = match.groups()
            if (
                any(part in ("", ".", "..") for part in path.split("/"))
                or len(path.encode()) > 2000
                or "\x00" in path
            ):
                raise ValueError
            if self.command == "PUT":
                db.close()
                return self.reply(
                    store(
                        repo,
                        path,
                        self.rfile,
                        length,
                        json.loads(self.headers.get("X-Metadata", "{}")),
                        self.guard,
                    )
                )
            if self.command != "GET":
                raise LookupError
            row = db.execute(
                "select digest,metadata from files where repo=? and path=?",
                (repo, path),
            ).fetchone()
            if not row:
                raise LookupError
            db.close()
            with (ROOT / row[0]).open("rb") as src:
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Disposition", "attachment")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(os.fstat(src.fileno()).st_size))
                self.send_header("X-Metadata", row[1])
                self.send_header("ETag", '"' + row[0] + '"')
                self.end_headers()
                shutil.copyfileobj(src, self.wfile, 1048576)


if __name__ == "__main__":
    init()
    if ROLE == "worker":
        worker()
    elif ROLE in ("all", "transfer", "api"):
        if ROLE == "all":
            threading.Thread(target=worker, daemon=True).start()
        server = ThreadingHTTPServer(
            (
                "127.0.0.1" if ROLE == "all" else "0.0.0.0",
                int(os.getenv("PORT", "8080")),
            ),
            Handler,
        )
        server.serve_forever()
    else:
        raise ValueError("Unknown UPLINK_ROLE")
