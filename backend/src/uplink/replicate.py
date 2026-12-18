"""Push one local mirror to a named downstream. Never follow redirects."""

import argparse
import hashlib
import http.client
import json
import re
import ssl
from pathlib import Path
from urllib.parse import quote, urlsplit


def push(folder, target, keyfile, cafile=None):
    url = urlsplit(target)
    if (
        url.scheme != "https"
        or not url.hostname
        or url.username
        or url.query
        or url.fragment
        or not re.fullmatch("/receive/[a-z0-9][a-z0-9._-]{0,99}", url.path)
    ):
        raise ValueError("Expected https://host/receive/repository")
    context = ssl.create_default_context(cafile=cafile)

    def send(method, path, headers=None, body=None):
        conn = http.client.HTTPSConnection(
            url.hostname, url.port, context=context, timeout=300
        )
        try:
            auth = "Replica " + keyfile.read_text().strip()
            conn.request(method, path, body, {"Authorization": auth, **(headers or {})})
            response = conn.getresponse()
            if response.status != 200:
                raise RuntimeError(f"{method} rejected ({response.status})")
            return json.loads(response.read(4096))
        finally:
            conn.close()

    send("GET", url.path)
    for manifest in sorted(folder.glob("*.json")):
        data = json.loads(manifest.read_text())
        digest = data["sha256"]
        if not re.fullmatch("[a-f0-9]{64}", digest):
            raise ValueError
        with (folder / digest).open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != digest:
                raise ValueError("Corrupt source")
            file.seek(0)
            headers = {
                "Content-Length": str((folder / digest).stat().st_size),
                "X-SHA256": digest,
                "X-Metadata": json.dumps(data["metadata"]),
            }
            result = send("PUT", url.path + "/" + quote(data["path"]), headers, file)
            if result != digest:
                raise ValueError("Digest mismatch")
            print(digest, repr(data["path"]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("target")
    parser.add_argument("--keyfile", type=Path, required=True)
    parser.add_argument("--cafile")
    push(**vars(parser.parse_args()))
