"""Write-only registry credentials sealed separately from the catalog."""

import base64
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from uplink import storage, upstream

SCHEMA = """
create table if not exists registry_credentials(repo text primary key,sealed text not null);
"""


def cipher():
    raw = bytes.fromhex(os.getenv("UPLINK_REGISTRY_KEY", ""))
    if len(raw) != 32:
        raise ValueError("Missing registry credential key")
    return AESGCM(raw)


def status(db, repo):
    try:
        cipher()
        available = True
    except ValueError:
        available = False
    return dict(
        keyAvailable=available,
        credentialSet=bool(
            db.execute(
                "select 1 from registry_credentials where repo=?", (repo,)
            ).fetchone()
        ),
    )


def binding(repo, origin):
    return ("uplink-oci-v1\0" + repo + "\0" + origin).encode()


def update(db, repo, body, actor):
    from uplink import sources

    action = body.get("credentialAction", "keep")
    if action == "keep":
        return
    cfg = sources.config(db, repo)
    if cfg["mode"] != "remote" or db.execute(
        "select kind from formats where repo=?", (repo,)
    ).fetchone() != ("oci",):
        raise ValueError
    storage.lock(db, repo)
    if action == "remove":
        db.execute("delete from registry_credentials where repo=?", (repo,))
    elif action == "replace":
        user = body["registryUser"]
        secret = body["registrySecret"]
        if (
            not all(
                isinstance(v, str) and v and v.isprintable() for v in (user, secret)
            )
            or ":" in user
            or user.strip() != user
            or len(user) > 256
            or len(secret) > 4096
        ):
            raise ValueError
        nonce = os.urandom(12)
        sealed = cipher().encrypt(
            nonce, (user + ":" + secret).encode(), binding(repo, cfg["origin"])
        )
        db.execute(
            """insert into registry_credentials values(?,?) on conflict(repo) do update set sealed=excluded.sealed""",
            (repo, base64.b64encode(nonce + sealed).decode()),
        )
        # A private upstream must not silently become readable to every local user.
        db.execute(
            "update formats set restricted=1, revision=revision+1 where repo=? and restricted=0",
            (repo,),
        )
    else:
        raise ValueError
    storage.audit(
        db,
        actor,
        repo,
        "Registry credentials " + ("removed" if action == "remove" else "updated"),
    )


def authorization(db, repo, origin):
    row = db.execute(
        "select sealed from registry_credentials where repo=?", (repo,)
    ).fetchone()
    if not row:
        return None
    try:
        raw = base64.b64decode(row[0], validate=True)
        plain = cipher().decrypt(raw[:12], raw[12:], binding(repo, origin))
        return "Basic " + base64.b64encode(plain).decode()
    except (InvalidTag, ValueError):
        from uplink.oci_upstream import Invalid

        raise Invalid(
            "Registry credential unavailable. Check the key or replace credentials."
        ) from None


def probe(db, root, repo, body):
    """Check the saved identity against a real manifest without populating the cache."""
    import tempfile
    from uplink import oci_cache, oci_upstream as origin, sources, tags

    cfg = sources.config(db, repo)
    if cfg["offline"]:
        return dict(ok=False, detail="Cache-only mode is enabled. No request was sent.")
    image, ref = body["image"], body["ref"]
    if not origin.IMAGE.fullmatch(image) or not (
        tags.TAG.fullmatch(ref) or tags.DIGEST.fullmatch(ref)
    ):
        raise ValueError
    try:
        header = authorization(db, repo, cfg["origin"])
        with (
            tempfile.NamedTemporaryFile(dir=root) as tmp,
            origin.fetch(cfg["origin"], image, "manifests", ref, header) as response,
        ):
            digest, _, _ = oci_cache.stage(db, root, tmp, response, "manifests", ref)
        return dict(ok=True, detail="Manifest verified · sha256:" + digest)
    except origin.Missing:
        return dict(
            ok=False,
            detail="Manifest not found. Check the namespace, tag and account access.",
        )
    except upstream.Unavailable as exc:
        return dict(ok=False, detail=upstream.explain(exc))
