"""Outbound requests are never authenticated with the caller's credentials."""

import shutil
import hashlib
import http.client
import ipaddress
import os
import socket
import ssl
import tempfile
from contextlib import contextmanager
from urllib.parse import urldefrag, urljoin, urlsplit


class Unavailable(Exception):
    pass


def explain(exc):
    if isinstance(exc, Unavailable):
        return str(exc)
    if isinstance(exc, socket.gaierror):
        return "DNS lookup failed"
    if isinstance(exc, ssl.SSLCertVerificationError):
        return "TLS certificate verification failed"
    if isinstance(exc, ssl.SSLError):
        return "TLS handshake failed"
    if isinstance(exc, TimeoutError):
        return "Upstream timed out"
    if isinstance(exc, OSError):
        return "I/O failure (errno " + str(exc.errno) + ")"
    return "Invalid or incomplete response (" + type(exc).__name__ + ")"


def validate(url):
    u = urlsplit(url)
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.fragment
        or u.query
        or u.port is not None
        and not 0 < u.port <= 65535
        or any(ord(c) < 33 or ord(c) > 126 or c == "\\" for c in url)
    ):
        raise ValueError("Expected an HTTPS base URL")
    return u


def resolve(base, link):
    url = urldefrag(urljoin(base, link)).url
    src = validate(base)
    dst = validate(url)
    if src.netloc != dst.netloc and not (
        src.netloc == "pypi.org" and dst.netloc == "files.pythonhosted.org"
    ):
        raise ValueError("Unexpected package host")
    return url


class PinnedConnection(http.client.HTTPSConnection):
    def connect(self):
        # Check and connect to the same address, preserving TLS name verification.
        addresses = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        private = os.getenv("UPLINK_PRIVATE_ORIGINS", "").split(",")
        for family, kind, proto, _, address in addresses:
            ip = ipaddress.ip_address(address[0])
            if (
                ip.is_multicast or not ip.is_global
            ) and f"{self.host}:{self.port}" not in private:
                raise Unavailable("Origin not public")
        reason = "Connection failed"
        for family, kind, proto, _, address in addresses:
            sock = socket.socket(family, kind, proto)
            sock.settimeout(self.timeout)
            try:
                sock.connect(address)
                self.sock = self._context.wrap_socket(sock, server_hostname=self.host)
                return
            except OSError as exc:
                if reason == "Connection failed" or isinstance(
                    exc, (TimeoutError, ssl.SSLError)
                ):
                    reason = explain(exc)
                sock.close()
        raise Unavailable(reason)


@contextmanager
def fetch(url):
    u = validate(url)
    conn = PinnedConnection(
        u.hostname, u.port or 443, timeout=30, context=ssl.create_default_context()
    )
    try:
        conn.request(
            "GET",
            u.path or "/",
            headers={"User-Agent": "Uplink/0.9", "Accept-Encoding": "identity"},
        )
        r = conn.getresponse()
        if r.status != 200:
            reason = " (redirects disabled)" if 300 <= r.status < 400 else ""
            raise Unavailable(f"Upstream HTTP {r.status}{reason}")
        yield r
    except (OSError, http.client.HTTPException) as e:
        raise Unavailable(explain(e)) from e
    finally:
        conn.close()


def read(url, limit=8 << 20):
    with fetch(url) as response:
        data = response.read(limit + 1)
        if len(data) > limit or (
            response.getheader("Content-Length")
            and int(response.getheader("Content-Length")) != len(data)
        ):
            raise Unavailable("Bad response size")
        return data


def cache(connect, root, repo, name, url, digest, guard):
    # HTTP clients may select the same file concurrently on different pods.
    import fcntl

    from uplink.transfers import store

    locks = root / "origin-locks"
    locks.mkdir(exist_ok=True)
    with (locks / digest).open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _cache(connect, root, repo, name, url, digest, guard, store)


def _cache(connect, root, repo, name, url, digest, guard, store):
    from contextlib import closing

    with closing(connect()) as db:
        existing = db.execute(
            "select digest from files where repo=? and path=?", (repo, name)
        ).fetchone()
        if existing:
            if existing[0] != digest:
                raise Unavailable("Origin replaced an immutable package")
            return
    from uplink import storage

    with fetch(url) as response, tempfile.TemporaryFile(dir=root) as tmp:
        with closing(connect()) as db:
            storage.reserve(
                db, root, int(response.getheader("Content-Length") or 0) * 2
            )
            floor = db.execute("select reserve from space").fetchone()[0]
        sha = hashlib.sha256()
        while chunk := response.read(1 << 20):
            if floor and shutil.disk_usage(root).free < floor + len(chunk):
                raise storage.Capacity
            tmp.write(chunk)
            sha.update(chunk)
            if tmp.tell() > 16 << 30:
                raise Unavailable("Package too large")
        if sha.hexdigest() != digest:
            raise Unavailable("Checksum mismatch")
        length = tmp.tell()
        tmp.seek(0)
        store(connect, root, repo, name, tmp, length, {"source": repo}, guard, digest)
