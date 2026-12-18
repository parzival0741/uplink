"""Authorization boundary for the Distribution sidecar."""

import re
from urllib.parse import parse_qs, urlsplit

from uplink import policies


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


def inventory(root, repo, search, after):
    base = root / "registry" / "docker" / "registry" / "v2" / "repositories" / repo
    result = []
    for link in base.glob("**/_manifests/tags/*/current/link"):
        path = str(link.parents[4].relative_to(base)) + ":" + link.parents[1].name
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

    authorize(db, method, request, user, role)
    path = urlsplit(request).path
    if path == "/v2/":
        return ""
    repo, relative = path[4:].split("/", 1)
    cfg = sources.config(db, repo)
    if cfg["mode"] != "virtual":
        return ""
    if method not in ("HEAD", "GET"):
        raise policies.Forbidden
    for member in cfg["members"]:
        policies.check(db, member, user, role)
    base = root / "registry/docker/registry/v2/repositories"
    for member in cfg["members"]:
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
            return "/v2/" + member + "/" + relative
    return ""


def browse(db, root, repo, user, role, search, after):
    from uplink import sources

    cfg = sources.config(db, repo)
    rows = {}
    for member in cfg["members"] if cfg["mode"] == "virtual" else [repo]:
        policies.check(db, member, user, role)
        for item in inventory(root, member, search, after):
            rows.setdefault(item[0], item)
    return [rows[key] for key in sorted(rows)[:101]]
