"""Optional providers for local mode. No directory service password is stored."""

import json
import re
import ssl
from urllib.parse import urlsplit

from uplink import oidc, policies

SCHEMA = (
    """
create table if not exists providers(name text primary key,settings text,revision bigint default 0);
insert into providers(name,settings) values ('ldap','{}'),('oauth','{}') on conflict do nothing;
"""
    + oidc.SCHEMA
)


def get(db, name):
    data, rev = db.execute(
        "select settings,revision from providers where name=?", (name,)
    ).fetchone()
    return dict(json.loads(data), revision=rev)


def update(db, body):
    name = body["name"]
    if name not in ("ldap", "oauth", "oidc") or type(body["enabled"]) != bool:
        raise ValueError
    config = dict(enabled=body["enabled"], role=body.get("role", "reader"))
    if config["role"] not in ("reader", "writer"):
        raise ValueError
    if name == "oidc":
        config = oidc.settings(body)
        db.execute("delete from oidc_flows")
    elif name == "ldap":
        host = body["host"].strip()
        dn = body["dn"].strip()
        if (
            not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]{0,252}", host)
            or dn.count("{user}") != 1
            or not 1 <= int(body["port"]) <= 65535
        ):
            raise ValueError
        config.update(host=host, port=int(body["port"]), dn=dn)
    else:
        from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key

        issuer = body["issuer"].strip()
        pub = body["key"].strip()
        audience = body["audience"].strip()
        if (
            not issuer.startswith("https://")
            or not urlsplit(issuer).hostname
            or not audience
            or not re.fullmatch(
                r"-----BEGIN PUBLIC KEY-----[A-Za-z0-9+/=\r\n]+-----END PUBLIC KEY-----",
                pub,
            )
        ):
            raise ValueError
        key = load_pem_public_key(pub.encode())
        if not isinstance(key, RSAPublicKey) or key.key_size < 2048:
            raise ValueError
        config.update(issuer=issuer, audience=audience, key=pub)
    if not db.execute(
        "update providers set settings=?,revision=revision+1 where name=? and revision=?",
        (json.dumps(config), name, body["revision"]),
    ).rowcount:
        raise policies.Conflict
    db.execute("delete from sessions where name like ?", (name + "/%",))
    return True


def enrolled(db, subject):
    return bool(
        db.execute("select 1 from members where subject=?", (subject,)).fetchone()
    )


def directory(db, name, password):
    if not password or not re.fullmatch("ldap/[a-zA-Z0-9_.-]{1,64}", name):
        return None
    cfg = get(db, "ldap")
    if not cfg.get("enabled") or not enrolled(db, name):
        return None
    from ldap3 import NONE, Connection, Server, Tls
    from ldap3.core.exceptions import LDAPException

    try:
        server = Server(
            cfg["host"],
            port=cfg["port"],
            use_ssl=True,
            get_info=NONE,
            connect_timeout=5,
            tls=Tls(validate=ssl.CERT_REQUIRED),
        )
        client = Connection(
            server,
            user=cfg["dn"].replace("{user}", name[5:]),
            password=password,
            auto_referrals=False,
            receive_timeout=5,
        )
        try:
            if client.bind():
                return name, cfg["role"]
        finally:
            client.unbind()
    except (LDAPException, OSError):
        return None
    return None


def oauth(db, header):
    cfg = get(db, "oauth")
    if not cfg.get("enabled"):
        return None
    from uplink import trust

    result = trust.authenticate(header, cfg)
    if result:
        name = "oauth/" + result[0]
        if enrolled(db, name):
            return name, "reader" if "reader" in (cfg["role"], result[1]) else "writer"
    return None
