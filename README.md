# Uplink

An Apache-2.0 artifact repository with selective replication. **Single-node developer preview** for local evaluation with Python 3.11+ and no third-party dependencies.

## Start

```bash
git clone https://github.com/parzival0741/uplink.git
cd uplink
python3 -m unittest
export UPLINK_PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')"
echo "$UPLINK_PASSWORD"
python3 uplink.py
```

Open http://127.0.0.1:8080 and sign in as **admin** with the printed password. Keep it private. Create `releases, snapshots, staging` together. Names must start with a lowercase letter or digit and can include dots, underscores and hyphens (100 characters maximum).

Select releases and staging, then click **Enable replication**. The header checkbox selects the current 100-row page. Selection carries across pages and resets on search. Select staging and click **Remove replication** to stop updates for staging alone. Refresh to see pending counts.

## Try an upload

Run in another terminal. Curl prompts for the admin password.

```bash
base=http://127.0.0.1:8080
curl -fu admin -T README.md -H 'X-Metadata: {"team":"platform","build":"42"}' "$base/files/releases/docs/readme"
curl -fu admin -i "$base/files/releases/docs/readme"
curl -fu admin "$base/repos?q=rel"
curl -fu admin -H 'Content-Type: application/json' -d '{"action":"remove","names":["releases"]}' "$base/repos"
```

PUT needs Content-Length. Replacing a path replaces its string metadata too. GET returns X-Metadata and a SHA-256 ETag. POST /repos accepts create, enable or remove (replication only). GET /repos returns rows of name, enabled flag and unsynced count, including one lookahead row. Pass the last displayed name as after.

## Storage and credentials

- Set UPLINK_TOKEN for Bearer access. PASSWORD_FILE and TOKEN_FILE override their corresponding environment secrets and are reread per request for mounted secrets or Vault Agent output. Both methods grant full admin access. With neither configured access is denied.
- Uploads stream in 1 MiB chunks. Identical content shares one local blob under data/. SQLite tracks paths, properties and pending copies.
- Set UPLINK_MIRROR before startup to a dedicated directory on a mounted volume. The default data/mirror shares the local disk. Enabling queues existing and future files. Each repository gets digest-named blobs and JSON manifests mapping paths to blobs and metadata. Removal preserves copies. In-flight blob writes may finish. Changing the destination requires rebuilding copy state, which is currently manual.
- Keep this preview on loopback. It lacks TLS, quotas, granular permissions, garbage collection, mirror reconciliation and high availability. Old blobs can accumulate. A failing mirror can stall the worker. No production capacity claims.

## Roadmap

1. Benchmark concurrent uploads, downloads and replication lag with thousands of repositories. Add object storage, PostgreSQL, resumable uploads and independent retry queues.
2. Implement native registry APIs with real client publish and install tests for OCI/Docker, Helm, Maven/Gradle, npm, PyPI, NuGet, Go, Cargo, RubyGems, Composer, Debian and RPM. Today these files can be stored as generic bytes only.
3. Add OIDC, LDAP, scoped service accounts, audit events, direct secret-manager integrations and indexed property search.
4. Add multiple remote targets, path filters, schedules, pause/resume and per-target diagnostics.
