"""Run with a disposable RPM and a wheel for packaging 25.0 as arguments."""

import base64, hashlib, http.client, json, os, subprocess, sys, tempfile, threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uplink as u

rpm, wheel = map(Path, sys.argv[1:])
with tempfile.TemporaryDirectory() as tmp:
    assert not u.DSN and u.LOCAL
    u.ROOT = Path(tmp) / "data"
    u.MIRROR = Path(tmp) / "mirror"
    os.environ["UPLINK_PASSWORD"] = "temporary"
    u.init()
    server = u.ThreadingHTTPServer(("127.0.0.1", 0), u.Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host = "127.0.0.1:" + str(server.server_port)

    def basic(name, password):
        return "Basic " + base64.b64encode(f"{name}:{password}".encode()).decode()

    admin = basic("admin", "test-password")

    def request(path, body=None, auth=admin, status=200, headers=None):
        method = "GET" if body is None else "PUT" if isinstance(body, bytes) else "POST"
        conn = http.client.HTTPConnection(host)
        conn.request(
            method,
            path,
            json.dumps(body) if method == "POST" else body,
            {
                "Authorization": auth,
                "Content-Type": "application/json",
                **(headers or {}),
            },
        )
        r = conn.getresponse()
        data = r.read()
        assert r.status == status, (path, r.status, data[:150])
        return data

    request(
        "/session",
        dict(username="admin", password="temporary", replacement="test-password"),
        headers={"X-Uplink-Login": "1"},
    )
    for name, kind in [("wheels", "pypi"), ("linux", "rpm"), ("copy", "generic")]:
        request("/repos", dict(action="create", names=[name], kind=kind))
    for repo, file in [("wheels", wheel), ("linux", rpm)]:
        request("/files/" + repo + "/" + file.name, file.read_bytes())
    request("/files/linux/bad.rpm", b"bad", status=400)
    request("/files/wheels/bad.exe", b"bad", status=400)
    request(
        "/users",
        dict(action="save", name="dev", role="writer", password="test-password"),
    )
    dev = basic("dev", "test-password")
    request(
        "/policies",
        dict(action="policy", repo="wheels", revision=0, restricted=True, grants={}),
    )
    assert b"wheels" not in request("/repos", auth=dev)
    for path in [
        "/files/wheels/" + wheel.name,
        "/pypi/wheels/simple/packaging/",
        "/artifacts?repo=wheels",
        "/policies?repo=wheels",
    ]:
        request(path, auth=dev, status=403)
    request(
        "/policies",
        dict(
            action="policy",
            repo="wheels",
            revision=1,
            restricted=True,
            grants={"dev": "reader"},
        ),
    )
    request("/files/wheels/" + wheel.name, wheel.read_bytes(), auth=dev, status=403)
    request("/pypi/wheels/simple/packaging/", auth=dev)

    def key(repo, revision, purpose):
        return json.loads(
            request(
                "/policies",
                dict(repo=repo, action="rotate", revision=revision, purpose=purpose),
            )
        )["key"]

    token = key("wheels", 2, "download")
    request("/files/linux/" + rpm.name, auth=basic("__token__", token), status=403)
    netrc = Path(tmp) / ".netrc"
    netrc.write_text(f"machine 127.0.0.1 login __token__ password {token}\n")
    netrc.chmod(0o600)
    subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "download",
            "--no-input",
            "--disable-pip-version-check",
            "--no-cache-dir",
            "--no-deps",
            "--index-url",
            f"http://{host}/pypi/wheels/simple/",
            "--dest",
            tmp,
            "packaging==25.0",
        ],
        env=dict(
            os.environ,
            NETRC=str(netrc),
            PIP_CONFIG_FILE=os.devnull,
            PIP_EXTRA_INDEX_URL="",
        ),
        check=True,
    )
    assert (Path(tmp) / wheel.name).read_bytes() == wheel.read_bytes()
    token = key("linux", 0, "download")
    conf = Path(tmp) / "dnf.conf"
    conf.write_text(
        f"[main]\nreposdir={tmp}\ncachedir={tmp}/cache\nlogdir={tmp}\n[lab]\nname=lab\nbaseurl=http://{host}/rpm/linux/\nusername=__token__\npassword={token}\n"
    )
    result = subprocess.check_output(
        ["dnf", "-c", str(conf), "--repo=lab", "repoquery", "--available"], text=True
    )
    assert rpm.name.split("-")[0] in result, result
    print(result)
    keycopy = key("copy", 0, "receive")
    replica = "Replica " + keycopy
    request("/receive/linux", auth=replica, status=403)
    request("/receive/copy", auth=replica)
    data = b"contents"
    path = "/receive/copy/test"
    request(path, data, auth=replica, headers={"X-SHA256": "0" * 64}, status=400)
    for content, status in [(data, 200), (data, 200), (b"other", 409)]:
        request(
            path,
            content,
            auth=replica,
            headers={"X-SHA256": hashlib.sha256(content).hexdigest()},
            status=status,
        )
    request("/policies", dict(action="revoke", repo="copy", revision=1))
    request("/receive/copy", auth=replica, status=403)
    assert request("/files/copy/test") == data
    print("Package and policy checks passed")
    server.shutdown()
