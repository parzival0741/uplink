# Uplink

Apache-2.0 artifact repository and browser console. **0.16.1** serves Python wheels, RPM packages, Maven releases, signed APT snapshots, generic files, OCI images and Helm charts.

[Quick start](docs/QUICKSTART.md) · [Documentation](docs/README.md) · [Helm installation](docs/HELM.md) · [Security checks](docs/TESTING.md) · [Backup and restore](docs/BACKUPS.md) · [Roadmap](docs/ROADMAP.md)

[Monitoring and logs](docs/OBSERVABILITY.md) · [Storage and scaling](docs/STORAGE.md) · [Verification report](docs/VERIFICATION.md)

See [the 0.16 scale experiments](docs/SCALE.md) and [split-worker deployment](docs/HELM.md#background-workers).

The **0.17.0-alpha.1** branch adds optional [OpenID Connect browser sign-in](docs/ACCESS.md#browser-openid-connect-preview). The stable release remains 0.16.1.

## Repository layout

| Directory | Purpose |
|---|---|
| [backend/src/uplink](backend/src/uplink) | Python package, HTTP handlers, storage, identity and replication |
| [frontend](frontend) | HTML entry points, scripts and styles |
| [charts/uplink](charts/uplink) | Helm defaults, schema and templates |
| [examples](examples) | Lab and cluster settings and network policy |
| [scripts](scripts) | Operational tooling |
| [tests](tests) | Unit, endpoint, browser and integration tests |
| [docs](docs) | Guides, design decisions, diagrams and work queue |

## Console

- In **Storage**, [manage quotas, preview retention and restore deleted files](docs/STORAGE.md#managing-storage-in-011). For Docker and Helm, open [Registry tags](docs/OCI.md#tag-lifecycle).
- Combine [remote OCI caches](docs/OCI.md#remote-oci-cache) with hosted images and Helm charts in a virtual repository.
- Set [private upstream credentials](docs/OCI.md#private-registry-credentials) on a remote OCI repository. Select System, Light or Dark on the sign-in screen or below your account. Your preference follows this browser across sessions.
- [Inspect hosted references and check remote cache coverage](docs/OCI.md#inspecting-registry-storage) under **Storage → Registry tags**.
- Under **Repositories**, create several names at once, search, or delete a remote, or select across pages for local mirroring. Configure [push and pull](docs/REPLICATION.md) in **Replication**.
- Open a repository to search paths, expand SHA-256 checksums and download artifacts. **Upload artifact** accepts a destination path and key/value rows such as team = platform and build = 42. Replacing a path overwrites its properties.
- Under **Users**, administrators can create accounts, reset passwords, change roles and disable logins. Editing requires a new password. Disabling removes the local credentials. The initial admin password comes from the configured secret. After setup the database holds the replacement password verifier.
- Readers can list and download accessible content. Writers can also upload and replace artifacts. Administrators additionally manage users, repositories and replication. Use **Groups**, **Policies** and **Integrations** to manage membership, repository and format limits, and external sign-in. Machine credentials have separate grants.

## Local evaluation

Python 3.11+ runs all roles together with SQLite by default. Install packaging, defusedxml and zstandard for package indexes and the rpm and createrepo_c executables for RPM hosting. The container includes all three. This is a separate catalog from the Kubernetes database. No migration is performed.

### Start

```bash
git clone https://github.com/parzival0741/uplink.git
cd uplink
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r tests/requirements.txt
make test
export UPLINK_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
echo "$UPLINK_PASSWORD"
UPLINK_SECURE_COOKIE=false PYTHONPATH=backend/src python3 -m uplink
```

Open http://127.0.0.1:8080 and sign in as **admin** with the printed password. Choose a new password and sign in again. Keep it private. Create `releases, snapshots, staging` together. Names must start with a lowercase letter or digit and can include dots, underscores and hyphens (100 characters maximum).

Select releases and staging, then click **Enable local mirror**. The header checkbox selects the current 100-row page. Selection carries across pages and resets on search. Select staging and click **Disable local mirror** to stop updates for staging alone. Refresh to see pending counts.

## Try an upload

Run in another terminal. Curl prompts for the new admin password.

```bash
base=http://127.0.0.1:8080
curl -fu admin -T README.md -H 'X-Metadata: {"team":"platform","build":"42"}' "$base/files/releases/docs/readme"
curl -fu admin -i "$base/files/releases/docs/readme"
curl -fu admin "$base/repos?q=rel"
curl -fu admin -H 'Content-Type: application/json' -d '{"action":"remove","names":["releases"]}' "$base/repos"
```

PUT needs Content-Length. Replacing a path replaces its string metadata too. GET returns X-Metadata and a SHA-256 ETag. POST /repos accepts create, settings, delete_remote, enable or remove (the last two control local mirroring). GET /repos returns rows of name, enabled flag and unsynced count, including one lookahead row. Pass the last displayed name as after.

## Storage and credentials

- Local mode seeds admin once from PASSWORD_FILE or UPLINK_PASSWORD. Until the initial password is replaced through /sign-in, repository and account access is denied. Use a unique initial secret outside disposable labs. Changing the secret after initialization will not reset an existing account. UPLINK_TOKEN or TOKEN_FILE grants full administrator API access after setup.
- Uploads stream in 1 MiB chunks. Identical content shares one local blob under data/. SQLite tracks paths, properties and pending copies.
- Set UPLINK_MIRROR before startup to a dedicated directory on a mounted volume. The default data/mirror shares the local disk. Enabling queues existing and future files. Each repository gets digest-named blobs and JSON manifests mapping paths to blobs and metadata. Removal preserves copies. In-flight blob writes may finish. Changing the destination requires rebuilding copy state, which is currently manual.
- Keep this preview on loopback. Use the TLS-enabled chart for network deployments. The preview lacks quotas, path-level permissions, garbage collection, mirror reconciliation and high availability. Old blobs can accumulate. A failing mirror can stall the worker. No production capacity claims.

## Identity and storage protection

See [deployment security](docs/SECURITY.md) for signed access tokens, encrypted volume requirements and network policy.
