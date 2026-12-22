"""Credential verification, bootstrap rotation and database-backed console sessions."""

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from contextlib import closing
from pathlib import Path

from uplink import oidc, providers


def authorized(header):
    file = os.getenv("TOKEN_FILE")
    token = Path(file).read_text().strip() if file else os.getenv("UPLINK_TOKEN")
    return bool(
        token and hmac.compare_digest(header.encode(), ("Bearer " + token).encode())
    )


def derive(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode(), salt.encode(), 600000).hex()


def identify(header, connect):
    if os.getenv("UPLINK_AUTH", "local") != "local":
        if os.environ["UPLINK_AUTH"] != "jwt":
            return None
        from uplink.trust import authenticate

        return authenticate(header)
    with closing(connect()) as db:
        if db.execute(
            "select 1 from accounts where name='admin' and role='pending'"
        ).fetchone():
            return None
    if authorized(header):
        return "admin", "admin"
    if header.startswith("Bearer "):
        with closing(connect()) as db:
            return providers.oauth(db, header)
    if header.startswith("Basic "):
        try:
            name, password = (
                base64.b64decode(header[6:], validate=True).decode().split(":", 1)
            )
        except ValueError:
            return None
        with closing(connect()) as db:
            if name.startswith("ldap/"):
                return providers.directory(db, name, password)
            row = db.execute(
                "select role,salt,verifier from accounts where name=?", (name,)
            ).fetchone()
        if row and hmac.compare_digest(derive(password, row[1]), row[2]):
            return name, row[0]
    return None


def account(connect, body, guard=None):
    name = body["name"]
    if name == "admin" or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,63}", name):
        raise ValueError
    with closing(connect()) as db, db:
        if guard:
            guard(db)
        db.execute("delete from sessions where name=?", (name,))
        if body["action"] == "disable":
            db.execute(
                "update teams set revision=revision+1 where team in (select team from members where subject=?)",
                (name,),
            )
            db.execute("delete from members where subject=?", (name,))
            db.execute(
                "update rules set revision=revision+1 where name in (select name from principals where category='users' and subject=?)",
                (name,),
            )
            db.execute(
                "delete from principals where category='users' and subject=?", (name,)
            )
            db.execute("delete from grants where subject=?", (name,))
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


class SessionMixin:
    """Handler supplies connect(), reply() and HTTP methods."""

    def identify(self, header):
        return identify(header, self.connect)

    def set_cookie(self, value, age):
        self.send_header(
            "Set-Cookie",
            f"{COOKIE}={value}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}"
            + ("; Secure" if SECURE else ""),
        )

    def oidc_login(self, body):
        if not LOCAL or not SECURE:
            raise PermissionError
        with closing(self.connect()) as db, db:
            cfg = providers.get(db, "oidc")
            if (
                not oidc.active(cfg)
                or db.execute("select 1 from accounts where role='pending'").fetchone()
            ):
                raise PermissionError
            if body.get("action") == "finish":
                nonce = oidc.consume(db, cfg, body, self.sid)
            elif body.get("action") != "begin":
                raise ValueError

        # Commit consumption before the exchange. Never hold a database slot
        # while waiting for the identity provider, even on a failed login.
        if body["action"] == "begin":
            meta = oidc.discover(cfg)
            with closing(self.connect()) as db, db:
                result = oidc.begin(db, cfg, meta, self.sid)
            return self.reply(result)
        name, expires = oidc.exchange(cfg, body, nonce)
        proof = f"oidc:{oidc.profile(cfg)}:{expires}"
        with closing(self.connect()) as db, db:
            if (
                providers.get(db, "oidc") != cfg
                or not providers.enrolled(db, name)
                or expires <= time.time()
                or db.execute("select 1 from accounts where role='pending'").fetchone()
            ):
                raise PermissionError
            raw, csrf = self.store_session(db, name, "reader", proof)
        return self.session_response(raw, csrf, max(0, expires - int(time.time())))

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
        provider = body.get("provider", "local")
        if provider == "oidc":
            return self.oidc_login(body)
        if LOCAL and provider == "oauth":
            with closing(self.connect()) as db:
                if db.execute("select 1 from accounts where role='pending'").fetchone():
                    raise PermissionError
                user = providers.oauth(db, self.auth)
        elif LOCAL:
            name, password = body["username"], body["password"]
            if not isinstance(password, str) or not re.fullmatch(
                "[a-z0-9][a-z0-9._-]{0,63}", name
            ):
                raise ValueError
            with closing(self.connect()) as db, db:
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
            if provider == "ldap":
                name = "ldap/" + name
            user = self.identify(
                "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()
            )
        else:
            user = self.identify(self.auth)
        if not user:
            raise PermissionError
        name, role = user
        with closing(self.connect()) as db, db:
            proof = "jwt"
            if LOCAL and provider in ("ldap", "oauth"):
                proof = provider + ":" + str(providers.get(db, provider)["revision"])
            elif LOCAL:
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
            raw, csrf = self.store_session(db, name, role, proof)
        return self.session_response(raw, csrf, 28800)

    def store_session(self, db, name, role, proof):
        raw, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        now = int(time.time())
        db.execute(
            "delete from sessions where id=? or touched<=? or created<=?",
            (self.sid, now - 900, now - 28800),
        )
        db.execute(
            "insert into sessions values (?,?,?,?,?,?,?)",
            (digest(raw), name, role, proof, digest(csrf), now, now),
        )
        return raw, csrf

    def session_response(self, raw, csrf, age):
        self.send_response(200)
        self.set_cookie(raw, age)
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
            if proof != "jwt" or self.identify(self.auth) != (name, role):
                return None
        elif proof.startswith("oidc:"):
            cfg = providers.get(db, "oidc")
            _, binding, expires = proof.split(":")
            if (
                not SECURE
                or role != "reader"
                or not oidc.active(cfg)
                or oidc.profile(cfg) != binding
                or int(expires) <= now
                or not providers.enrolled(db, name)
            ):
                return None
        elif proof.startswith(("ldap:", "oauth:")):
            source, _, revision = proof.partition(":")
            cfg = providers.get(db, source)
            if (
                not cfg.get("enabled")
                or str(cfg["revision"]) != revision
                or not providers.enrolled(db, name)
            ):
                return None
            if source == "oauth" and providers.oauth(db, self.auth) != (name, role):
                return None
        elif not db.execute(
            "select 1 from accounts where name=? and role=? and verifier=?",
            (name, role, proof),
        ).fetchone():
            return None
        return name, role

    def session(self, page=False):
        with closing(self.connect()) as db, db:
            user = self.validate(db, page)
            if user and not page:
                # Timestamps have second precision. Concurrent downloads from
                # one tab should not serialize on identical timestamp writes.
                now = int(time.time())
                db.execute(
                    "update sessions set touched=? where id=? and touched<?",
                    (now, self.sid, now),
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
            user = self.identify(self.auth)
        if user != (self.user, self.role):
            raise PermissionError
