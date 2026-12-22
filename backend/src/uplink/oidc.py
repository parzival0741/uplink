"""Browser OIDC for enrolled readers. Only operator-pinned origins are trusted."""

import base64
import hashlib
import http.client
import json
import os
import re
import secrets
import ssl
import time
from urllib.parse import urlencode

import jwt

from uplink import upstream

SCHEMA = """
insert into providers(name,settings) values ('oidc','{}') on conflict do nothing;
create table if not exists oidc_flows(
 state text primary key, challenge text, nonce text, profile text, expires bigint
);
create index if not exists oidc_expiration on oidc_flows(expires);
"""
LIMIT = 256 * 1024


def deployment():
    issuer = os.getenv("UPLINK_OIDC_ISSUER", "")
    origin = os.getenv("UPLINK_OIDC_ORIGIN", "")
    if not issuer or not origin:
        return {}
    # Invalid optional settings disable OIDC without locking out local recovery.
    try:
        upstream.validate(issuer)
        console = upstream.validate(origin)
    except ValueError:
        return {}
    if (
        console.path
        or any(c in issuer + origin for c in "?#")
        or os.getenv("UPLINK_SECURE_COOKIE", "true") != "true"
        or os.getenv("UPLINK_AUTH", "local") != "local"
    ):
        return {}
    # A different issuer must never inherit another issuer's group memberships.
    prefix = hashlib.sha256(issuer.encode()).hexdigest()[:32]
    return {
        "issuer": issuer,
        "redirect": origin + "/sign-in",
        "prefix": f"oidc/{prefix}/",
    }


def settings(body):
    if not body["enabled"]:
        return {"enabled": False}
    site = deployment()
    client = body["client"]
    if (
        not site
        or not isinstance(client, str)
        or not re.fullmatch(r"[A-Za-z0-9._:@~-]{1,255}", client)
    ):
        raise ValueError
    return dict(site, enabled=True, client=client, role="reader")


def active(cfg):
    site = deployment()
    return bool(
        site and cfg.get("enabled") and all(cfg.get(k) == v for k, v in site.items())
    )


def request(url, form=None):
    """Use pinned HTTPS, no redirects, no ambient credentials or response logging."""
    u = upstream.validate(url)
    conn = upstream.PinnedConnection(
        u.hostname, u.port or 443, timeout=4, context=ssl.create_default_context()
    )
    try:
        headers = {"Accept": "application/json"}
        if form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        conn.request(
            "GET" if form is None else "POST",
            u.path or "/",
            urlencode(form) if form else None,
            headers,
        )
        response = conn.getresponse()
        if form is not None and response.status == 400:
            raise PermissionError
        if response.status != 200:
            raise upstream.Unavailable("Identity provider unavailable")
        data = response.read(LIMIT + 1)
        if len(data) > LIMIT:
            raise ValueError
        result = json.loads(data)
        if not isinstance(result, dict):
            raise upstream.Unavailable("Invalid identity provider response")
        return result
    except PermissionError:
        raise
    except (OSError, http.client.HTTPException, ValueError, RecursionError):
        raise upstream.Unavailable("Invalid identity provider response") from None
    finally:
        conn.close()


def discover(cfg):
    issuer = cfg["issuer"]
    meta = request(issuer.rstrip("/") + "/.well-known/openid-configuration")
    try:
        if meta["issuer"] != issuer:
            raise ValueError
        for field in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            url = meta[field]
            if (
                not isinstance(url, str)
                or upstream.validate(url).netloc != upstream.validate(issuer).netloc
                or "?" in url
                or "#" in url
            ):
                raise ValueError
        return meta
    except (KeyError, ValueError):
        raise upstream.Unavailable("Untrusted OIDC discovery data") from None


def challenge(value):
    return (
        base64.urlsafe_b64encode(hashlib.sha256(value.encode()).digest())
        .decode()
        .rstrip("=")
    )


def profile(cfg):
    return challenge(json.dumps(cfg, sort_keys=True))


def begin(db, cfg, meta, sid):
    # The verifier lives in the initiating tab. Any API replica can consume the challenge.
    state, verifier, nonce = (secrets.token_urlsafe(32) for _ in range(3))
    now = int(time.time())
    db.execute("delete from oidc_flows where expires<=?", (now,))
    db.execute(
        "insert into oidc_flows values (?,?,?,?,?)",
        (
            challenge(state),
            challenge(verifier),
            nonce,
            challenge(profile(cfg) + ":" + sid),
            now + 300,
        ),
    )
    query = urlencode(
        {
            "response_type": "code",
            "response_mode": "fragment",
            "scope": "openid",
            "redirect_uri": cfg["redirect"],
            "client_id": cfg["client"],
            "state": state,
            "nonce": nonce,
            "code_challenge_method": "S256",
            "code_challenge": challenge(verifier),
        }
    )
    return {
        "url": meta["authorization_endpoint"] + "?" + query,
        "state": state,
        "verifier": verifier,
        "issuer": cfg["issuer"],
    }


def consume(db, cfg, body, sid):
    for field in ("state", "verifier"):
        if not isinstance(body.get(field), str) or not re.fullmatch(
            r"[A-Za-z0-9_-]{43}", body[field]
        ):
            raise PermissionError
    if not isinstance(body.get("code"), str) or not 0 < len(body["code"]) <= 2048:
        raise PermissionError
    row = db.execute(
        "delete from oidc_flows where state=? and challenge=? and profile=? and expires>? returning nonce",
        (
            challenge(body["state"]),
            challenge(body["verifier"]),
            challenge(profile(cfg) + ":" + sid),
            int(time.time()),
        ),
    ).fetchone()
    if not row:
        raise PermissionError
    return row[0]


def verify(cfg, token, nonce, keys):
    try:
        header = jwt.get_unverified_header(token)
        kid = header["kid"]
        if (
            not isinstance(kid, str)
            or not kid
            or header.get("alg") != "RS256"
            or header.get("typ", "JWT") != "JWT"
            or "crit" in header
        ):
            raise ValueError
        (key,) = [k for k in keys["keys"] if k.get("kid") == kid]
        if (
            key["kty"] != "RSA"
            or key.get("use", "sig") != "sig"
            or key.get("alg", "RS256") != "RS256"
            or key.get("key_ops", ["verify"]) != ["verify"]
            or "d" in key
        ):
            raise ValueError
        public = jwt.PyJWK.from_dict(key, algorithm="RS256").key
        if public.key_size < 2048:
            raise ValueError
        claims = jwt.decode(
            token,
            public,
            algorithms=["RS256"],
            issuer=cfg["issuer"],
            audience=cfg["client"],
            options={
                "require": ["iss", "sub", "aud", "exp", "iat", "nonce"],
                "strict_aud": True,
            },
        )
        if (
            claims["nonce"] != nonce
            or claims.get("azp", cfg["client"]) != cfg["client"]
            or type(claims["exp"]) is not int
            or type(claims["iat"]) is not int
            or claims["iat"] < time.time() - 300
            or claims["exp"] <= claims["iat"]
            or not re.fullmatch(r"[!-~]{1,200}", claims["sub"])
        ):
            raise ValueError
        return cfg["prefix"] + claims["sub"], min(claims["exp"], int(time.time()) + 900)
    except (
        jwt.PyJWTError,
        ValueError,
        KeyError,
        TypeError,
        AttributeError,
        OverflowError,
        RecursionError,
    ):
        raise PermissionError from None


def exchange(cfg, body, nonce):
    meta = discover(cfg)
    tokens = request(
        meta["token_endpoint"],
        {
            "grant_type": "authorization_code",
            "client_id": cfg["client"],
            "code": body["code"],
            "code_verifier": body["verifier"],
            "redirect_uri": cfg["redirect"],
        },
    )
    if "error" in tokens or not isinstance(tokens.get("id_token"), str):
        raise PermissionError
    # Fetch the current signing set for each exchange, including overlapping rotations.
    return verify(cfg, tokens["id_token"], nonce, request(meta["jwks_uri"]))
