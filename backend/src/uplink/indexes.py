"""Shared, restart-safe Simple and RPM indexes for remote and virtual repositories."""

import fcntl
import gzip
import hashlib
import html
import io
import json
import os
import re
import tempfile
import time
from html.parser import HTMLParser
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree as ET

from uplink import packages, upstream, activity

TTL = 300


def fingerprint(value):
    return hashlib.sha256(value).hexdigest()


def snapshot(root, repo, key, config, refresh, *, streaming=False):
    directory = root / "origins" / repo
    directory.mkdir(parents=True, exist_ok=True)
    file = directory / fingerprint(
        (
            config.get("generation", "") + ":" + key
            if config.get("generation")
            else key
        ).encode()
    )
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not config["offline"] and (
            not file.exists() or time.time() - file.stat().st_mtime >= TTL
        ):
            try:
                with tempfile.NamedTemporaryFile(
                    dir=directory, delete=False, mode="w+b"
                ) as tmp:
                    try:
                        if streaming:
                            refresh(tmp)
                        else:
                            tmp.write(refresh())
                        tmp.flush()
                        os.replace(tmp.name, file)
                    finally:
                        if os.path.exists(tmp.name):
                            os.unlink(tmp.name)
                activity.note(
                    repo,
                    "refresh",
                    "Metadata downloaded and validated. Packages cache on demand.",
                )
            except Exception as exc:
                reason = upstream.explain(exc)
                if not file.exists():
                    activity.note(
                        repo,
                        "error",
                        "Metadata refresh failed. " + reason + ". No local index.",
                    )
                    raise upstream.Unavailable("Cannot refresh metadata") from exc
                activity.note(
                    repo,
                    "fallback",
                    reason + ". Using last good index and cached packages only.",
                )
                return file, False
        elif config["offline"]:
            if not file.exists():
                activity.note(
                    repo,
                    "error",
                    "Cache only is enabled. No local index. Enable upstream requests to populate it.",
                )
                raise upstream.Unavailable("No cached index")
            activity.note(
                repo,
                "offline",
                "Cache only is enabled. Filtering index to cached packages.",
            )
        else:
            activity.note(repo, "index", "Fresh metadata served from disk.")
        return file, not config["offline"]


def cached(db, repo, slug=None):
    if slug is None:
        return dict(
            db.execute("select path,digest from files where repo=?", (repo,)).fetchall()
        )
    return dict(
        db.execute(
            "select files.path,digest from files join projects on files.repo=projects.repo and files.path=projects.path where files.repo=? and project=?",
            (repo, slug),
        ).fetchall()
    )


class SimplePage(HTMLParser):
    def __init__(self, url, slug):
        super().__init__()
        self.url, self.slug, self.files = url, slug, {}

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag != "a" or "data-yanked" in a or not a.get("href"):
            return
        link = a["href"]
        parts = urlsplit(link)
        filename = unquote(parts.path.split("/")[-1])
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+~-]{0,239}", filename):
            return
        if not re.fullmatch("sha256=[a-fA-F0-9]{64}", parts.fragment):
            return
        try:
            if packages.project(filename) != self.slug:
                return
            self.files[filename] = (
                parts.fragment[7:].lower(),
                upstream.resolve(self.url, link),
                a.get("data-requires-python"),
            )
        except ValueError:
            return


def python_files(db, root, items, slug):
    from packaging.utils import canonicalize_name

    slug = canonicalize_name(slug, validate=True)
    for member, cfg in items:
        known = cached(db, member, slug)
        files = {name: (member, digest, None, None) for name, digest in known.items()}
        if cfg["mode"] == "remote":

            def refresh():
                url = cfg["origin"] + slug + "/"
                page = SimplePage(url, slug)
                page.feed(upstream.read(url).decode())
                return json.dumps(page.files).encode()

            try:
                index, online = snapshot(root, member, slug, cfg, refresh)
                for name, (digest, url, requires) in json.loads(
                    index.read_bytes()
                ).items():
                    if online or known.get(name) == digest:
                        files[name] = (member, known.get(name, digest), url, requires)
            except upstream.Unavailable:
                if not files:
                    continue
        # Never query an upstream for an internally published project.
        if files:
            return files
    return {}


def simple(db, root, repo, items, slug):
    links = []
    if not slug:
        names = set()
        for member, _ in items:
            names.update(
                r[0]
                for r in db.execute(
                    "select distinct project from projects where repo=?", (member,)
                )
            )
        for name in sorted(names):
            links.append(
                f'<a href="/pypi/{repo}/simple/{quote(name)}/">{html.escape(name)}</a>'
            )
    else:
        for name, (_, digest, _, requires) in python_files(
            db, root, items, slug
        ).items():
            attr = (
                ' data-requires-python="' + html.escape(requires) + '"'
                if requires
                else ""
            )
            links.append(
                f'<a href="/files/{repo}/{quote(name)}#sha256={digest}"{attr}>{html.escape(name)}</a>'
            )
        if not links:
            raise LookupError
    return (
        "<!DOCTYPE html><html><body>" + "<br>\n".join(links) + "</body></html>"
    ).encode()


COMMON = "http://linux.duke.edu/metadata/common"
REPO = "http://linux.duke.edu/metadata/repo"
ET.register_namespace("", COMMON)
ET.register_namespace("rpm", "http://linux.duke.edu/metadata/rpm")


def primary(read, output=None):
    from defusedxml.ElementTree import fromstring

    index = fromstring(read("repodata/repomd.xml"))
    if index.tag != "{" + REPO + "}repomd":
        raise upstream.Unavailable(
            "Expected RPM repomd.xml. Verify the upstream base directory"
        )
    entry = index.find("{*}data[@type='primary']")
    if entry is None:
        raise upstream.Unavailable("repomd.xml has no primary index")
    path = entry.find("{*}location").get("href")
    data = read(path)
    checksum = entry.find("{*}checksum")
    if (
        checksum.get("type") not in ("sha256", "sha512")
        or hashlib.new(checksum.get("type"), data).hexdigest() != checksum.text
    ):
        raise upstream.Unavailable(
            "Primary metadata checksum mismatch or unsupported algorithm"
        )
    if path.endswith(".gz"):
        stream = gzip.GzipFile(fileobj=io.BytesIO(data))
    elif path.endswith(".zst"):
        import zstandard

        stream = zstandard.ZstdDecompressor(max_window_size=32 << 20).stream_reader(
            data
        )
    elif path.endswith(".xml"):
        stream = io.BytesIO(data)
    else:
        raise upstream.Unavailable("Unsupported primary metadata compression")
    # Large distribution indexes expand far beyond the compressed download.
    dest = output if output is not None else io.BytesIO()
    limit = (512 if output is not None else 128) << 20
    with stream:
        while chunk := stream.read(1 << 20):
            if dest.tell() + len(chunk) > limit:
                raise upstream.Unavailable(
                    "Expanded RPM metadata exceeds " + str(limit >> 20) + " MiB"
                )
            dest.write(chunk)
    dest.seek(0)
    try:
        for _ in records(dest):
            pass
    except ET.ParseError as exc:
        raise upstream.Unavailable("Invalid primary XML") from exc
    if output is None:
        return dest.getvalue()


def records(file):
    from defusedxml.ElementTree import iterparse

    for _, node in iterparse(file, events=("end",)):
        if node.tag != "{" + COMMON + "}package":
            continue
        loc = node.find("{*}location")
        checksum = node.find("{*}checksum")
        if (
            loc is not None
            and checksum is not None
            and checksum.get("type") == "sha256"
            and re.fullmatch("[0-9a-f]{64}", checksum.text or "")
        ):
            path = loc.get("href", "")
            name = unquote(urlsplit(path).path.split("/")[-1])
            if re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+~-]{0,235}\.rpm", name):
                yield name, checksum.text, path, node
        node.clear()


def remote_primary(root, member, cfg):
    def refresh(output):
        def read(path):
            what = (
                "repodata/repomd.xml"
                if path == "repodata/repomd.xml"
                else "primary metadata"
            )
            try:
                return upstream.read(upstream.resolve(cfg["origin"], path), 64 << 20)
            except Exception as exc:
                raise upstream.Unavailable(what + ": " + upstream.explain(exc)) from exc

        primary(read, output)

    return snapshot(root, member, "rpm", cfg, refresh, streaming=True)


def rpm_index(db, root, repo, items, name):
    # A removed member must not remain accessible via an old checksum URL.
    identity = fingerprint(
        json.dumps(
            [
                key + (":" + cfg["generation"] if cfg.get("generation") else "")
                for key, cfg in items
            ]
        ).encode()
    )
    directory = root / "merged" / repo / identity
    directory.mkdir(parents=True, exist_ok=True)
    if name != "repomd.xml":
        if (
            not re.fullmatch("[a-f0-9]{64}-primary.xml.gz", name)
            or not (directory / name).exists()
        ):
            raise LookupError
        return directory / name
    with (directory / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        paths = set()
        internal = set()
        with tempfile.TemporaryFile(dir=directory) as body:
            for member, cfg in items:
                hosted = cfg["mode"] == "hosted"
                if hosted:

                    def read(path):
                        return packages.rpm_index(
                            db, root, member, path.split("/")[-1]
                        ).read_bytes()

                    file = io.BytesIO(primary(read))
                    online = True
                else:
                    try:
                        file, online = remote_primary(root, member, cfg)
                    except upstream.Unavailable:
                        if len(items) == 1:
                            raise
                        continue
                    if not online:
                        known = cached(db, member)
                for filename, digest, path, node in records(file):
                    package = node.findtext("{*}name")
                    if filename in paths:
                        continue
                    if hosted:
                        internal.add(package)
                    elif package in internal or (
                        not online and known.get(filename) != digest
                    ):
                        continue
                    if not hosted:
                        try:
                            upstream.resolve(cfg["origin"], path)
                        except ValueError:
                            continue
                    for element in node.iter():
                        element.attrib.pop(
                            "{http://www.w3.org/XML/1998/namespace}base", None
                        )
                    loc = node.find("{*}location")
                    loc.attrib.clear()
                    loc.set("href", filename)
                    paths.add(filename)
                    body.write(ET.tostring(node))
            activity.note(
                repo,
                "index",
                f"RPM index built with {len(paths)} package entries. No RPMs fetched by this request.",
            )
            body.seek(0)
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                with gzip.GzipFile(filename="", fileobj=tmp, mode="wb", mtime=0) as gz:
                    gz.write(
                        f'<metadata xmlns="{COMMON}" packages="{len(paths)}">'.encode()
                    )
                    while chunk := body.read(1048576):
                        gz.write(chunk)
                    gz.write(b"</metadata>")
            with open(tmp.name, "rb") as src:
                digest = hashlib.file_digest(src, "sha256").hexdigest()
            filename = digest + "-primary.xml.gz"
            os.replace(tmp.name, directory / filename)
            xml = f'<repomd xmlns="{REPO}"><revision>{int(time.time())}</revision><data type="primary"><checksum type="sha256">{digest}</checksum><location href="repodata/{filename}"/><timestamp>{int(time.time())}</timestamp><size>{(directory / filename).stat().st_size}</size></data></repomd>'
            with tempfile.NamedTemporaryFile(dir=directory, delete=False) as tmp:
                tmp.write(xml.encode())
            os.replace(tmp.name, directory / name)
            return directory / name


def locate(db, root, items, kind, name):
    if kind == "pypi":
        try:
            slug = packages.project(name)
        except ValueError:
            raise LookupError
        # Serve a cache hit without requiring a live project page.
        for member, cfg in items:
            files = cached(db, member, slug)
            if name in files:
                return member, files[name], None
            if files or cfg["mode"] == "remote":
                break
        entry = python_files(db, root, items, slug).get(name)
        if not entry:
            raise LookupError
        return entry[:3]
    for member, cfg in items:
        known = db.execute(
            "select digest from files where repo=? and path=?", (member, name)
        ).fetchone()
        if known:
            return member, known[0], None
        if cfg["mode"] == "remote" and cfg["offline"]:
            activity.note(
                member,
                "offline",
                "Package missing locally. Cache only prevents download.",
            )
        if cfg["mode"] == "remote" and not cfg["offline"]:
            try:
                file, online = remote_primary(root, member, cfg)
            except upstream.Unavailable:
                continue
            if online:
                for filename, digest, path, _ in records(file):
                    if name == filename:
                        return member, digest, upstream.resolve(cfg["origin"], path)
    raise LookupError
