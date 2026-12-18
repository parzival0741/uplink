# Publish and consume packages

Create a repository in **Repositories → Create repositories**. Pick **Python · pip**, **RPM · DNF**, or **Generic files**. Existing repositories retain generic behavior. Formats are fixed at creation. Publish via the console upload button or PUT a file using its original basename. Typed paths cannot be overwritten with different bytes or properties.

| Type | Example repository | Client endpoint |
|---|---|---|
| Python | wheels | /pypi/wheels/simple/ |
| RPM | linux | /rpm/linux/ |
| Generic | releases | /files/releases/relative/path |

```sh
base=https://uplink.example.org
curl -fu publisher -T dist/demo-1.0-py3-none-any.whl "$base/files/wheels/demo-1.0-py3-none-any.whl"
curl -fu publisher -T demo-1.0-1.noarch.rpm "$base/files/linux/demo-1.0-1.noarch.rpm"
python -m pip install --index-url "$base/pypi/wheels/simple/" demo==1.0
```

Use the [Python Simple Repository API](https://packaging.python.org/en/latest/specifications/simple-repository-api/) with a pip credential helper or a protected netrc entry for the host. Supply one index for this example. Wheels and correctly named .tar.gz or .zip source archives are supported. Validation checks filenames and basic structure. For remote caches and aggregation see [remote repositories](REMOTE.md). No Twine publish endpoint, vulnerability scanning or package provenance verification is included.

Example DNF configuration for a publisher whose RPM signing key you have verified separately. Protect the file containing credentials and substitute actual values. See [DNF configuration reference](https://dnf.readthedocs.io/en/latest/conf_ref.html).

```ini
[uplink-linux]
name=Uplink Linux
baseurl=https://uplink.example.org/rpm/linux/
enabled=1
sslverify=1
gpgcheck=1
gpgkey=file:///etc/pki/rpm-gpg/RPM-GPG-KEY-your-publisher
username=__token__
password=REPLACE_WITH_PACKAGE_DOWNLOAD_KEY
```

Run `dnf --repo=uplink-linux repoquery --available`. RPM header parsing does not establish authenticity. Require package signatures at the client. Repository metadata is currently unsigned. Uplink does not yet manage hosts, entitlements, lifecycle environments, errata or upstream subscriptions.

## Repository policies

Open **Policies** and select **Edit policy** for a repository or artifact type. Choose **Restrict to listed identities**, add a permission row per user or group and save. See [access administration](ACCESS.md) for combined permissions. An empty restricted list permits administrators only, apart from independent machine keys. Policy updates use a revision to reject stale edits. Reload after a conflict.

| Global role | Global mode | Restricted mode |
|---|---|---|
| Reader | Browse and download | Requires a listed grant. Cannot publish. |
| Writer | Read and publish | Read-only grant caps access. Writer grant permits publication. |
| Admin | Full control | Full control including recovery |

Repositories start with global access for compatibility. Restrict the repository before uploading sensitive files. Disabling local users removes their grants. The local account form does not manage provider accounts. Avoid reusing subjects across issuers.

A **Package downloads** key grants read-only access to one repository over Basic authentication with username `__token__` in local mode. A **Receive replicas** key authorizes incoming replication only. Each purpose has one independent key per repository. They expire in 24 hours and are shown once. Rotating revokes the old key. Removing a user or changing a user policy does not revoke machine keys. Use the separate Revoke controls. Receiver keys are an independent authentication mechanism even in JWT mode. Limit the receive route to intended peers at the ingress.
