"""Authenticated and anonymous OCI v2 fetches. Never forward a client's registry credentials."""

import http.client
import json
import os
import re
import ssl
from contextlib import contextmanager
from urllib.parse import urlsplit, urlencode, urljoin

from uplink import upstream

TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.oci.image.manifest.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
    "application/vnd.docker.distribution.manifest.v2+json",
)
IMAGE = re.compile(
    r"[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*(?:/[a-z0-9]+(?:(?:[._]|__|-+)[a-z0-9]+)*)*"
)


class Missing(Exception):
    pass


class Invalid(upstream.Unavailable):
    pass


def origin(url):
    u = upstream.validate(url)
    if u.path != "/" and not IMAGE.fullmatch(u.path.strip("/")):
        raise ValueError("Expected registry host and optional namespace")
    return u


@contextmanager
def get(url, headers):
    u = urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.username is not None or u.fragment:
        raise Invalid("Unsafe registry URL")
    ctx = ssl.create_default_context()
    if os.getenv("UPLINK_TLS") == "1":
        ctx.load_verify_locations("/tls/ca.crt")
    conn = upstream.PinnedConnection(u.hostname, u.port or 443, timeout=30, context=ctx)
    try:
        conn.request(
            "GET", u.path + ("?" + u.query if u.query else ""), headers=headers
        )
        yield conn.getresponse()
    except (OSError, http.client.HTTPException) as e:
        raise upstream.Unavailable(upstream.explain(e)) from e
    finally:
        conn.close()


def bearer(base, image, challenge, authorization=None):
    if not challenge.lower().startswith("bearer "):
        raise Invalid("Upstream requires credentials")
    params = dict(re.findall(r'(\w+)="([^"]*)"', challenge))
    realm = params.get("realm", "")
    if not realm or not (
        urlsplit(realm).netloc == base.netloc
        or (
            base.netloc == "registry-1.docker.io"
            and realm == "https://auth.docker.io/token"
        )
    ):
        raise Invalid("Unsupported registry token issuer")
    upstream.validate(realm)
    query = urlencode(
        dict(service=params.get("service", ""), scope="repository:" + image + ":pull")
    )
    with get(
        realm + "?" + query, {"Authorization": authorization} if authorization else {}
    ) as r:
        if r.status != 200:
            raise Invalid("Registry token refused")
        try:
            payload = json.loads(r.read(65536))
            token = payload.get("token") or payload.get("access_token")
            if isinstance(token, str) and re.fullmatch(r"[A-Za-z0-9._~+/=-]+", token):
                return token
        except (AttributeError, ValueError):
            pass
        raise Invalid("Invalid registry token")


@contextmanager
def fetch(url, image, kind, ref, authorization=None):
    base = origin(url)
    name = (base.path.strip("/") + "/" + image).strip("/")
    target = "https://" + base.netloc + "/v2/" + name + "/" + kind + "/" + ref
    headers = {"Accept": ", ".join(TYPES) if kind == "manifests" else "*/*"}
    for attempt in range(4):
        with get(target, headers) as r:
            if r.status == 200:
                yield r
                return
            if r.status == 404:
                raise Missing
            if r.status == 401 and not attempt:
                challenge = r.getheader("WWW-Authenticate", "")
                if challenge.lower().startswith("basic ") and authorization:
                    headers["Authorization"] = authorization
                else:
                    headers["Authorization"] = "Bearer " + bearer(
                        base, name, challenge, authorization
                    )
                continue
            if r.status in (302, 307, 308) and kind == "blobs":
                target = urljoin(target, r.getheader("Location", ""))
                # Signed CDN URLs may contain query parameters. Drop bearer credentials.
                dst = urlsplit(target)
                if dst.netloc != base.netloc and (
                    dst.port not in (None, 443)
                    or (str(dst.hostname) + ":443")
                    in os.getenv("UPLINK_PRIVATE_ORIGINS", "").split(",")
                ):
                    raise Invalid("Disallowed blob redirect")
                headers = {}
                continue
            error = upstream.Unavailable if r.status >= 500 else Invalid
            raise error(f"Registry HTTP {r.status}")
    raise Invalid("Registry redirect limit")
