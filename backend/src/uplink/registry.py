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
