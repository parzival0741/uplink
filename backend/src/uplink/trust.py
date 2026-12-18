"""Validate access tokens at each service, independently of the ingress."""

import os
from pathlib import Path

import jwt


def authenticate(header, config=None):
    if not header.startswith("Bearer "):
        return None
    try:
        issuer = config["issuer"] if config else os.environ["UPLINK_ISSUER"]
        audience = config["audience"] if config else os.environ["UPLINK_AUDIENCE"]
        if not issuer.startswith("https://") or not audience:
            return None
        token = jwt.decode_complete(
            header[7:],
            config["key"].encode()
            if config
            else Path(os.environ["UPLINK_PUBLIC_KEY"]).read_bytes(),
            algorithms=["RS256"],
            audience=audience,
            issuer=issuer,
            options={
                "require": [
                    "iat",
                    "exp",
                    "sub",
                    "jti",
                    "client_id",
                    "scope",
                    "aud",
                    "iss",
                ]
            },
        )
        claims = token["payload"]
        if token["header"].get("typ") not in ("at+jwt", "application/at+jwt"):
            return None
        if not claims["sub"] or not claims["client_id"] or not claims["jti"]:
            return None
        if (
            not all(type(claims[k]) is int for k in ("iat", "exp"))
            or not 0 < claims["exp"] - claims["iat"] <= 900
        ):
            return None
        scopes = claims["scope"].split()
        for scope, role in [
            ("uplink:admin", "admin"),
            ("uplink:write", "writer"),
            ("uplink:read", "reader"),
        ]:
            if scope in scopes:
                return claims["sub"], role
    except (
        jwt.PyJWTError,
        OSError,
        KeyError,
        ValueError,
        TypeError,
        AttributeError,
        OverflowError,
    ):
        return None
    return None
