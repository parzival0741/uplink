# From a fresh checkout to the first download

This guide uses local authentication. A publisher needs a writer account, a hosted repository and publish access. A consumer needs only a reader account, the repository endpoint and trust in the server certificate. For OCI use the [registry guide](OCI.md).

## Try the console on one computer

Use Python 3.11 or newer and a disposable working directory. This mode stores SQLite and files under data/. It excludes the Kubernetes registry and online backup worker. For RPM also install rpm and createrepo_c.

```bash
git clone https://github.com/parzival0741/uplink.git
cd uplink
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r backend/requirements.txt
export UPLINK_PASSWORD="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
printf '%s\n' "$UPLINK_PASSWORD"
UPLINK_SECURE_COOKIE=false PYTHONPATH=backend/src python -m uplink
```

Open http://127.0.0.1:8080/sign-in. Use admin and the printed one-time password. Choose a different password of at least 12 characters, then sign in again. Do not expose this loopback evaluation to your network. The administrator verifier is in the database after setup. Changing the bootstrap secret later does not reset the account.

## Start a Kubernetes deployment

1. Prepare Kubernetes, Helm, kubectl, a PostgreSQL database dedicated to Uplink, a private registry for your builds, and encrypted volumes. The chart provisions claims on request. It does not install a PostgreSQL server, certificates or an ingress. Use [Helm configuration](HELM.md) and [storage choices](STORAGE.md).
2. Prepare a protected directory outside the checkout. Provide a DATABASE_URL file with a PostgreSQL URI, a UPLINK_PASSWORD file containing the temporary password and the certificate files described in [TLS](TLS.md). Use your secret manager for key generation and escrow. The following commands assume KEYDIR is an absolute path. Use separate random values in the files backup-key and registry-secret.
3. Set REGISTRY to the namespace where the cluster can pull your two images. Run these commands from the checkout. The example expects three existing claims named uplink-data, uplink-mirror and uplink-backups.

```bash
kubectl create namespace uplink
kubectl -n uplink create secret generic uplink-config \
  --from-file=DATABASE_URL="$KEYDIR/DATABASE_URL" \
  --from-file=UPLINK_PASSWORD="$KEYDIR/UPLINK_PASSWORD"
kubectl -n uplink create secret generic uplink-tls \
  --from-file="$KEYDIR/tls.crt" --from-file="$KEYDIR/tls.key" --from-file="$KEYDIR/ca.crt"
kubectl -n uplink create secret generic uplink-backup-key --from-file=key="$KEYDIR/backup-key"
kubectl -n uplink create secret generic uplink-registry --from-file=secret="$KEYDIR/registry-secret"
make push REGISTRY="$REGISTRY"
helm upgrade --install uplink charts/uplink -n uplink \
  -f examples/secure-values.yaml \
  --set-string image="$REGISTRY/uplink:0.16.0-alpha.3" \
  --set-string webImage="$REGISTRY/uplink-web:0.16.0-alpha.3" --wait --atomic
kubectl -n uplink get deploy
kubectl -n uplink port-forward service/uplink-web 8443:8080
```

For a new storage class deployment also pass -f examples/storage-class.yaml after adapting class names and sizes. Access https://localhost:8443/sign-in if localhost is covered by the certificate. Trust the issuing CA. Complete the same first-login rotation. For a public host, route only the web Service through a protected edge and set the host in client configurations.

## Create a private repository

1. Under **Users**, create publisher as Writer and consumer as Reader with separate unique credentials.
2. Under **Repositories**, create a Generic hosted repository named releases.
3. Under **Policies → New policy**, create publish-releases for publisher, Generic, releases and Publish. Create read-releases for consumer with Read only. Use groups for teams. Do this before storing sensitive files. New repositories otherwise start with inherited access.
4. As publisher open releases, choose **Upload artifact**, select a file and set its path to hello.txt. Add a property with key team and value platform. Alternatively publish using the first curl command below.

```bash
base=https://localhost:8443
printf 'hello uplink\n' > hello.txt
curl --cacert "$KEYDIR/ca.crt" -fu publisher -T hello.txt "$base/files/releases/hello.txt"
curl --cacert "$KEYDIR/ca.crt" -fu consumer "$base/files/releases/hello.txt" -o received.txt
cmp hello.txt received.txt
```

Curl prompts for the user password. For the standalone loopback exercise use http://127.0.0.1:8080 as the base and omit --cacert. A successful comparison is silent. Uploading as consumer should return HTTP 403. Check **Monitoring** for the delivery after the next batch flush. Under **Backups** set a folder and schedule, then test an isolated recovery before relying on it.

## Give a user a package endpoint

| Client | Path after the host | Credential option |
|---|---|---|
| pip | /pypi/wheels/simple/ | Protected netrc or credential helper |
| DNF | /rpm/linux/ | Restricted repo file with username and password |
| Maven | /maven/java/ | Matching server ID in settings.xml |
| APT | /deb/ubuntu | Restricted auth.conf.d file plus a trusted archive signing key |
| Podman, Docker or Helm | prod-docker/image:tag or oci://host/prod-docker/chart | Native registry login |

Use [client examples](OPERATIONS.md). A 401 means missing or invalid credentials. A 403 means check the account, named policies, type and repository limits, and all virtual members. A 404 can indicate an incorrect layout or a missing artifact.
