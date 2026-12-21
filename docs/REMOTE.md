# Remote and virtual package repositories

For Docker images and Helm charts see [remote OCI cache](OCI.md#remote-oci-cache).

Use one client URL per format. A hosted repository accepts internal uploads. A remote repository fetches and caches upstream packages as clients request them. A virtual repository combines repositories of the same format into one read-only view. Existing repositories remain hosted after upgrade.

## Set up from the console

1. In **Repositories → Create repositories**, choose Python or RPM and **Hosted**. Use this for your internal builds, or select an existing hosted repository.
2. Create another repository of the same format in **Remote** mode. For Python enter the Simple index root, such as `https://pypi.org/simple/`. For RPM enter the HTTPS root immediately above `repodata/repomd.xml`. Use a concrete distribution version and architecture. Mirror lists and DNF variable expansion are not supported. The first client request contacts the upstream.
3. Choose **Virtual**, search by member name and add the hosted and remote repositories. Enter up to 16 names. Nested virtual repositories, duplicates and mixed formats are rejected. Use **Settings** to edit members or put a remote in **Cache only** mode. Create a new remote to change an upstream URL. This prevents reusing cached content under a different publisher's identity.
4. Open the virtual repository to see its URL and the files already stored locally. Upload internal packages to the hosted member. Use the virtual endpoint for installs. Apply access policies before admitting clients.

| Format | Hosted | Remote | Virtual | Example consumer URL |
|---|---|---|---|---|
| Python | python-local | python-public | python-all | https://uplink.example.org/pypi/python-all/simple/ |
| RPM | rpm-local | rpm-vendor | rpm-all | https://uplink.example.org/rpm/rpm-all/ |

For pip, configure credentials using a protected netrc file or credential helper. Use a single index, without an extra upstream index.

```sh
python -m pip download --no-cache-dir --index-url https://uplink.example.org/pypi/python-all/simple/ packaging==25.0
```

For DNF, set `baseurl=https://uplink.example.org/rpm/rpm-all/` in the [repository configuration](OPERATIONS.md). Keep client package signature verification enabled and install the signing keys for each trusted publisher. Query with `dnf --repo=uplink-linux --refresh repoquery --available`. A query warms metadata only. Use `dnf --repo=uplink-linux download PACKAGE` to warm actual packages.

## Resolution and trust

- Hosted members take precedence. Within each mode the configured order applies. Python uses the first member with a matching normalized project. RPM merges primary metadata and suppresses upstream entries for names already provided internally. Do not rely on the index as a package firewall. Direct file access is controlled separately by repository permissions.
- Users must be allowed to read the virtual repository and every member. A download key issued on the virtual repository is rejected if a member is restricted. Use an authorized user for that case. Publishing, incoming replication and mirror configuration are limited to hosted repositories.
- Only anonymous HTTPS origins are supported. Uplink does not forward client credentials, follow redirects or accept URL credentials. Package links must stay on the configured host, except for PyPI's files.pythonhosted.org. Non-public upstream addresses are blocked by default. For a trusted private origin, explicitly allow its exact host and port in Helm `privateOrigins`, for example `packages.corp.example:443`. The transfer pods must trust its certificate. Limit outbound network access separately.
- The Python adapter reads HTML Simple pages with SHA-256 fragments. The project root lists stored projects, not the full upstream catalog. The RPM adapter requires SHA-256 package entries and SHA-256 or SHA-512 primary metadata checksums. It supports plain XML, gzip and Zstandard. Merged indexes contain primary metadata only. No filelists, modular streams, errata or metadata signatures are produced.
- Limits per response are 8 MiB for Simple pages, 64 MiB for compressed RPM metadata, 512 MiB for expanded remote primary XML and 16 GiB per downloaded artifact. The sender and replica workflows are separate from caching.

## Offline behavior

Metadata is checked on demand after five minutes. Failed refreshes use the last local snapshot and cached files. Until a refresh, a fresh index can still advertise uncached packages. For planned outages, prime the required versions and dependencies, enable **Cache only** on every remote member and repeat the installation in a clean environment. Uncached bytes cannot be recovered offline. There is no automatic eviction or offline synchronization of the full upstream. Back up the database and the entire shared volume, including metadata snapshots.

## Reproduce the outage test

Use an isolated test environment with pip, DNF 5, rpm, createrepo_c, packaging, defusedxml, zstandard, cryptography, Playwright and Chromium. Unset DATABASE_URL, PASSWORD_FILE and TOKEN_FILE. Supply trusted fixture files in this order.

```sh
PYTHONPATH="$PWD/backend/src" python tests/integration/offline.py liburing-2.9-2.fc43.x86_64.rpm libbpf-1.6.1-4.fc43.x86_64.rpm packaging-25.0-py3-none-any.whl idna-3.10-py3-none-any.whl
```

The test starts a temporary HTTPS origin and uses Chromium to configure six repositories. It rejects corrupt content, downloads two internal and two upstream files, shuts down the origin, starts a fresh HTTP listener and forces metadata expiry. It repeats the downloads with pip caching disabled and an empty DNF cache, compares the bytes and verifies member authorization. PostgreSQL tests require a fresh disposable database and UPLINK_DISPOSABLE_DB=1.

## Diagnosing an empty cache

1. Select **Monitoring → Logs** and the remote repository. **Cache only** prevents network access. Turn it off under repository settings if the remote is supposed to fetch packages.
2. Select **Check RPM metadata**. A 404 from the upstream for repodata/repomd.xml means the configured directory needs checking. A website homepage, mirror selection page or directory containing only RPM files will not work. Use a direct HTTPS base matching the release and architecture. Create a new remote to change the upstream address.
3. Confirm the log reports a nonempty index. Browsing a repository or retrieving metadata does not prefetch its contents. Using a DNF client configured with Uplink as the repository base, request a package with a cold client cache, for example `dnf --repo=uplink-fedora download liburing`. Use the repository ID in the client's configuration. Refresh Logs and look for **miss** and **stored**. Repeat from a clean client to see **hit**.
4. If an upstream fails, check for **fallback** even when the HTTP response succeeded. A zero-file remote with no matching requests may simply have had no traffic during the selected interval.

A tested example is [Fedora 44 Everything for x86_64](https://dl.fedoraproject.org/pub/fedora/linux/releases/44/Everything/x86_64/os/). This is a release-specific example. Choose the correct repository for your own system and configure updates separately. Uplink does not expand DNF variables or provide a complete Fedora mirror.

## Removing a remote

As an administrator, open **Repositories**, find the remote and choose **Delete remote**. Remove any listed virtual memberships or named policy targets first. Review the number of cached files, type the exact repository name and confirm. A changed configuration or file count requires a fresh review.

The remote definition and cached file records move to [Trash](STORAGE.md#managing-storage-in-011). Grants and download keys are revoked. Other repositories and the upstream remain untouched. Recreated repositories use a separate snapshot identity. Use Storage to remove hosted and virtual repositories.

The API uses POST /repos with action delete_remote, a single name in names, confirmation equal to that name, and the current revision, generation and count from GET /sources?repo=NAME. The older action remove only disables local mirroring.
