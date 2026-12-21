"""Authorization boundary for the Distribution sidecar."""

import re
from urllib.parse import parse_qs, urlsplit

from uplink import policies, tags


def authorize(db, method, request, user, role):
    # Check the original request target. Encoded paths and dot segments must
    # never allow a registry to interpret a different namespace.
    if not request.startswith("/v2/") or method not in (
        "GET",
        "HEAD",
        "PUT",
        "POST",
        "PATCH",
    ):
        raise policies.Forbidden
    uri = urlsplit(request)
    if uri.path == "/v2/" and method in ("GET", "HEAD"):
        return
    parts = uri.path.split("/")
    if (
        len(parts) < 5
        or not re.fullmatch("[a-z0-9][a-z0-9._-]{0,99}", parts[2])
        or not re.fullmatch(r"/[a-zA-Z0-9_./:-]+", uri.path)
        or any(p in ("", ".", "..") for p in parts[2:-1])
        or parts[-1] in (".", "..")
    ):
        raise policies.Forbidden
    query = parse_qs(uri.query, keep_blank_values=True)
    # Do not permit cross-repository blob mounts, even from a guessed digest.
    if any(k.lower() in ("mount", "from") for k in query):
        raise policies.Forbidden
    if policies.check(db, parts[2], user, role, method not in ("GET", "HEAD")) != "oci":
        raise policies.Forbidden


def inventory(root, repo, search, after, status=None):
    base = root / "registry" / "docker" / "registry" / "v2" / "repositories" / repo
    result = []
    for link in base.glob("**/_manifests/tags/*/current/link"):
        path = str(link.parents[4].relative_to(base)) + ":" + link.parents[1].name
        if status and status.get(tuple(path.rsplit(":", 1)), ("", ""))[1] == "retired":
            continue
        if path <= after or search not in path:
            continue
        try:
            digest = link.read_text().strip()
        except FileNotFoundError:
            continue
        result.append([path, digest.removeprefix("sha256:"), {}])
    return sorted(result)[:101]


def resolve(db, root, method, request, user, role):
    """Resolve read-only virtual image names by ordered membership; never relay a write."""
    from uplink import sources

    uri = urlsplit(request)
    path = uri.path
    # A client proposing a cross-repository mount can still upload all bytes.
    # Never send the source name or digest to Distribution for this operation.
    fallback = False
    if method == "POST" and path.endswith("/blobs/uploads/"):
        params = parse_qs(uri.query, keep_blank_values=True)
        fallback = (
            set(params) == {"mount", "from"}
            and len(params["mount"]) == len(params["from"]) == 1
            and bool(tags.DIGEST.fullmatch(params["mount"][0]))
            and bool(params["from"][0])
        )
    authorize(db, method, path if fallback else request, user, role)
    if path == "/v2/":
        return ""
    repo, relative = path[4:].split("/", 1)
    cfg = sources.config(db, repo)
    if cfg["mode"] == "remote":
        if method not in ("GET", "HEAD"):
            raise policies.Forbidden
        return "cache"
    if cfg["mode"] != "virtual":
        tags.check(db, root, repo, relative, method)
        return path if fallback else ""
    if method not in ("HEAD", "GET"):
        raise policies.Forbidden
    for member in cfg["members"]:
        policies.check(db, member, user, role)
    base = root / "registry/docker/registry/v2/repositories"
    remote = False
    for member in cfg["members"]:
        if sources.config(db, member)["mode"] == "remote":
            remote = True
            continue
        folder = base / member
        if "/manifests/" in relative:
            image, ref = relative.rsplit("/manifests/", 1)
            target = folder / image / "_manifests"
            target = (
                target / "revisions/sha256" / ref[7:] / "link"
                if ref.startswith("sha256:")
                else target / "tags" / ref / "current/link"
            )
        elif "/blobs/sha256:" in relative:
            image, digest = relative.rsplit("/blobs/sha256:", 1)
            target = folder / image / "_layers/sha256" / digest / "link"
        elif relative.endswith("/tags/list"):
            target = folder / relative[:-10] / "_manifests/tags"
        else:
            raise policies.Forbidden
        if target.exists():
            tags.check(db, root, member, relative, method)
            return "/v2/" + member + "/" + relative
    return "cache" if remote else ""


def browse(db, root, repo, user, role, search, after):
    from uplink import sources

    cfg = sources.config(db, repo)
    rows = {}
    masked = set()
    from uplink import oci_cache, oci_index

    members = cfg["members"] if cfg["mode"] == "virtual" else [repo]
    for member in sorted(
        members, key=lambda m: sources.config(db, m)["mode"] == "remote"
    ):
        policies.check(db, member, user, role)
        if sources.config(db, member)["mode"] == "remote":
            for item in oci_cache.inventory(db, member, search, after)[:101]:
                if item[0] not in masked:
                    rows.setdefault(item[0], item)
            continue
        status = tags.marks(db, member)
        for (image, tag), (_, mark) in status.items():
            if mark == "retired":
                masked.add(image + ":" + tag)
        for item in (
            oci_index.browse(db, member, search, after)
            if oci_index.sampled(db, member)
            else inventory(root, member, search, after, status)
        ):
            if item[0] not in masked:
                rows.setdefault(item[0], item)
    return [rows[key] for key in sorted(rows)[:101]]
