"""Read-only package protocols over immutable artifact paths."""

import fcntl
import hashlib
import html
import json
import os
import re
import subprocess
import tarfile
import tempfile
import zipfile
from pathlib import Path
from urllib.parse import quote

from uplink import blobs


def project(name):
    from packaging.utils import parse_sdist_filename, parse_wheel_filename

    parse = parse_wheel_filename if name.endswith(".whl") else parse_sdist_filename
    return str(parse(name)[0])


def validate(kind, name, file):
    if kind in ("maven", "deb"):
        if kind == "maven" and name.endswith(".jar") and not zipfile.is_zipfile(file):
            raise ValueError
        if kind == "deb" and name.endswith(".deb"):
            with open(file, "rb") as src:
                if src.read(8) != b"!<arch>\n":
                    raise ValueError
        return
    if kind == "generic":
        return
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.+~-]{0,239}", name):
        raise ValueError
    if kind == "rpm":
        if not name.endswith(".rpm"):
            raise ValueError
        result = subprocess.run(
            ["rpm", "-qp", "--qf", "%{NAME}", file], capture_output=True, timeout=30
        )
        if result.returncode or not result.stdout:
            raise ValueError
    elif kind == "pypi":
        project(name)
        if name.endswith(".tar.gz"):
            if not tarfile.is_tarfile(file):
                raise ValueError
        elif not zipfile.is_zipfile(file):
            raise ValueError
        elif name.endswith(".whl"):
            with zipfile.ZipFile(file) as archive:
                if not any(
                    path.endswith(".dist-info/METADATA") for path in archive.namelist()
                ):
                    raise ValueError
    else:
        raise ValueError


def simple(db, repo, slug):
    from packaging.utils import canonicalize_name

    links = []
    if not slug:
        for (name,) in db.execute(
            "select distinct project from projects where repo=? order by project",
            (repo,),
        ):
            links.append((f"/pypi/{repo}/simple/{quote(name)}/", name))
    else:
        for name, digest in db.execute(
            """select files.path,digest from projects join files
        on files.repo=projects.repo and files.path=projects.path where projects.repo=? and project=? order by files.path""",
            (repo, canonicalize_name(slug)),
        ):
            links.append((f"/files/{repo}/{quote(name)}#sha256={digest}", name))
        if not links:
            raise LookupError
    return (
        "<!doctype html><html><body>\n"
        + "".join(
            f'<a href="{html.escape(url)}">{html.escape(label)}</a><br>\n'
            for url, label in links
        )
        + "</body></html>"
    ).encode()


def rpm_index(db, root, repo, name):
    """Build once per snapshot, keep old checksum-named indexes for in-flight DNF clients."""
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,200}", name):
        raise LookupError
    cache = root / "rpm-cache" / repo
    cache.mkdir(parents=True, exist_ok=True)
    with (cache / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        target = cache / "repodata" / name
        if name != "repomd.xml" and target.is_file():
            return target
        rows = db.execute(
            "select path,digest from files where repo=? order by path", (repo,)
        ).fetchall()
        version = hashlib.sha256(json.dumps(rows).encode()).hexdigest()
        marker = cache / "version"
        if not marker.exists() or marker.read_text() != version:
            with tempfile.TemporaryDirectory(dir=cache) as folder:
                stage = Path(folder)
                for filename, digest in rows:
                    with blobs.materialize(root, digest) as source:
                        os.link(source, stage / filename)
                subprocess.run(
                    ["createrepo_c", "--no-database", "--checksum", "sha256", folder],
                    timeout=300,
                    check=True,
                )
                dest = cache / "repodata"
                dest.mkdir(exist_ok=True)
                for item in (stage / "repodata").iterdir():
                    if item.name != "repomd.xml":
                        item.replace(dest / item.name)
                (stage / "repodata" / "repomd.xml").replace(dest / "repomd.xml")
                marker.write_text(version)
        if not target.is_file():
            raise LookupError
        return target
