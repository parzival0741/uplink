# Uplink

Apache-2.0 artifact repository and browser console. **0.7 developer preview** hosts Python packages for pip, RPM repositories for DNF, generic files and optional OCI namespaces for Docker images and Helm charts.

[Remote and virtual repositories](REMOTE.md) · [Package setup and policies](OPERATIONS.md) · [Replication](REPLICATION.md) · [Architecture diagrams](ARCHITECTURE.md) · [Work queue](ROADMAP.md)

[Access and identity](ACCESS.md) · [OCI registry](OCI.md) · [Monitoring plan](OBSERVABILITY.md) · [Engineering decisions](ENGINEERING.md) · [Security](SECURITY.md)

## Console

- Under **Repositories**, create several names at once, search, or select across pages to enable and remove replication.
- Open a repository to search paths, expand SHA-256 checksums and download artifacts. **Upload artifact** accepts a destination path and key/value rows such as team = platform and build = 42. Replacing a path overwrites its properties.
- Under **Users**, administrators can create accounts, reset passwords, change roles and disable logins. Editing requires a new password. Disabling removes the local credentials. The initial admin password comes from the configured secret. After setup the database holds the replacement password verifier.
- Readers can list and download accessible content. Writers can also upload and replace artifacts. Administrators additionally manage users, repositories and replication. Use **Groups**, **Policies** and **Integrations** to manage membership, repository and format limits, and external sign-in. Machine credentials have separate grants.

## Kubernetes

| Deployment | Default pods | Responsibility |
| --- | ---: | --- |
| web | 2 | Nginx routes console requests and streams requests without buffering artifact bodies. Optional Distribution sidecar handles OCI |
| api | 2 | Console assets, catalog, users, properties and replication configuration |
| transfer | 3 | File and package traffic, OCI authorization and tag inventory |
| worker | 1 | Copies pending blobs and manifests to a separate volume |

The transfer service talks directly to PostgreSQL and the shared filesystem. Known file URLs continue working during an API outage if the gateway, database and storage are available. Browsing and account changes require the API. The single worker uses Recreate to avoid concurrent manifest writers. A worker outage leaves pending copies in the catalog.

### Prerequisites

Use a dedicated PostgreSQL database with schema creation rights, an existing ReadWriteMany PVC named `uplink-data` supporting POSIX hard links, and a separate writable `uplink-mirror` PVC. Ensure UID/GID 10001 has write access. Provide a Secret named `uplink-config` in the release namespace with keys `DATABASE_URL` (PostgreSQL connection URI), `UPLINK_PASSWORD` and optionally `UPLINK_TOKEN`. Restart affected pods to pick up Secret changes. Chart values allow overriding resource names. The chart does not provision storage, PostgreSQL, credentials or ingress.

### Build and install

Run from a checkout with Docker, Make, kubectl and Helm. Set REGISTRY to a registry namespace you control and can pull from in the cluster. The images must be built and pushed first.

```bash
export REGISTRY=registry.example.org/team
make push REGISTRY="$REGISTRY"
make package
helm upgrade --install uplink ./uplink-0.7.0.tgz \
  --set-string image="$REGISTRY/uplink:0.7.0" \
  --set-string webImage="$REGISTRY/uplink-web:0.7.0" --wait
kubectl port-forward service/uplink-web 8080:8080
```

For loopback-only HTTP testing set `--set auth.secureCookie=false` on the initial install. Visit http://127.0.0.1:8080 and authenticate as admin. Keep access private. Configure TLS, access controls, rate limits and upload limits before network exposure. This preview uses Python's development HTTP server, unbounded request threads and direct database connections. Benchmark database connections, shared volume throughput and gateway capacity before scaling.

Scale only the transfer tier with the same chart version.

```bash
helm upgrade uplink ./uplink-0.7.0.tgz --reuse-values --set replicas.transfer=8 --wait
kubectl get deployments
```

## Local evaluation

Python 3.11+ runs all roles together with SQLite by default. Install packaging, defusedxml and zstandard for package indexes and the rpm and createrepo_c executables for RPM hosting. The container includes all three. This is a separate catalog from the Kubernetes database. No migration is performed.
## Start

```bash
git clone https://github.com/parzival0741/uplink.git
cd uplink
python3 -m pip install packaging==25.0 zstandard==0.25.0 defusedxml==0.7.1
python3 -m unittest
export UPLINK_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
echo "$UPLINK_PASSWORD"
UPLINK_SECURE_COOKIE=false python3 uplink.py
```

Open http://127.0.0.1:8080 and sign in as **admin** with the printed password. Choose a new password and sign in again. Keep it private. Create `releases, snapshots, staging` together. Names must start with a lowercase letter or digit and can include dots, underscores and hyphens (100 characters maximum).

Select releases and staging, then click **Enable replication**. The header checkbox selects the current 100-row page. Selection carries across pages and resets on search. Select staging and click **Remove replication** to stop updates for staging alone. Refresh to see pending counts.

## Try an upload

Run in another terminal. Curl prompts for the new admin password.

```bash
base=http://127.0.0.1:8080
curl -fu admin -T README.md -H 'X-Metadata: {"team":"platform","build":"42"}' "$base/files/releases/docs/readme"
curl -fu admin -i "$base/files/releases/docs/readme"
curl -fu admin "$base/repos?q=rel"
curl -fu admin -H 'Content-Type: application/json' -d '{"action":"remove","names":["releases"]}' "$base/repos"
```

PUT needs Content-Length. Replacing a path replaces its string metadata too. GET returns X-Metadata and a SHA-256 ETag. POST /repos accepts create, settings, enable or remove (replication only). GET /repos returns rows of name, enabled flag and unsynced count, including one lookahead row. Pass the last displayed name as after.

## Storage and credentials

- Local mode seeds admin once from PASSWORD_FILE or UPLINK_PASSWORD. Until the initial password is replaced through /sign-in, repository and account access is denied. Use a unique initial secret outside disposable labs. Changing the secret after initialization will not reset an existing account. UPLINK_TOKEN or TOKEN_FILE grants full administrator API access after setup.
- Uploads stream in 1 MiB chunks. Identical content shares one local blob under data/. SQLite tracks paths, properties and pending copies.
- Set UPLINK_MIRROR before startup to a dedicated directory on a mounted volume. The default data/mirror shares the local disk. Enabling queues existing and future files. Each repository gets digest-named blobs and JSON manifests mapping paths to blobs and metadata. Removal preserves copies. In-flight blob writes may finish. Changing the destination requires rebuilding copy state, which is currently manual.
- Keep this preview on loopback. It lacks TLS, quotas, granular permissions, garbage collection, mirror reconciliation and high availability. Old blobs can accumulate. A failing mirror can stall the worker. No production capacity claims.

## Integration tests

Use `python -m unittest` with cryptography and PyJWT installed for TLS and token tests. Run `python tests/browser_sessions.py` with Playwright Chromium installed. To exercise pip and DNF, run `python tests/packages_live.py /path/to/package.rpm /path/to/packaging-25.0-py3-none-any.whl` with a trusted test RPM, pip, packaging, rpm, createrepo_c and DNF installed. Leave DATABASE_URL unset for these local tests.

Use a fresh disposable PostgreSQL database only. The test writes example users, repositories and file records. Install psycopg[binary] and playwright into a virtual environment, then run `playwright install chromium`. With DATABASE_URL pointing at that empty database, run `python tests/integration.py` on an isolated test host. Ports 18080–18082 and 18084 must be free. The test stops the management API during transfers and exercises the console in all-in-one mode. It does not deploy Kubernetes.

## Identity and storage protection

See [deployment security](SECURITY.md) for signed access tokens, encrypted volume requirements and network policy.
