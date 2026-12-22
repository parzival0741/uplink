# Deploy with Helm

| Deployment | Default pods | Responsibility |
| --- | ---: | --- |
| web | 2 | Nginx routes console requests and streams requests without buffering artifact bodies. Optional Distribution sidecar handles OCI |
| api | 2 | Console assets, catalog, users, properties and replication configuration |
| transfer | 3 | File and package traffic, OCI authorization and tag inventory |
| worker | 1 | Runs replication, background inventory, retention and optional backup by default |

The transfer service talks directly to PostgreSQL and the shared filesystem. Known file URLs continue working during an API outage if the gateway, database and storage are available. Browsing and account changes require the API. The single worker uses Recreate to avoid concurrent manifest writers. A worker outage leaves pending copies in the catalog.

## Background workers

Keep `workerMode: combined` for the original single deployment. Set `workerMode: split` to run the same image in dedicated deployments. Each uses one replica and the Recreate strategy.

| Deployment suffix | Work | Access |
| --- | --- | --- |
| replication | Local mirror and peer transfers | Writable mirror, data writes only for peer transfers, peer key and optional CA |
| maintenance | File inventory, retention, OCI indexing, telemetry pruning | Data writes only when collection is enabled |
| backup | Online encrypted snapshots, only with backup.enabled | Read-only data and mirror, writable backup claim and backup key |

Use a PostgreSQL endpoint with session affinity, never transaction pooling for workers. Each background pod holds an extra database connection for ownership. Do not scale them for throughput. A second instance waits for ownership, even though Kubernetes can show it as running. Check worker logs for ownership and task startup. A failed connection or dead task triggers a restart. Locks coordinate healthy sessions and cannot fence a partitioned node from shared storage. A queued backup survives a restart. A running backup is marked failed on takeover and requires a new run.

Before switching from a pre-0.16 chart, let active backups and transfers finish. Stop the old worker and wait for its pod to exit before enabling the new workers. Reverse this sequence for rollback. Older workers lack ownership locks. Update network policy selectors for the new deployment names using [the example](../examples/single-node-policy.yaml). For backups in split mode use a mirror volume mountable from both pods. With ReadWriteOnce keep those pods on one node. Use ReadWriteMany for separate nodes. Do not use ReadWriteOncePod for the shared mirror.

## Optional browser sign-in

For 0.17.0-alpha.1 use the chart and both images built from this branch. The commands below refer to stable 0.16.1. Set `auth.oidcIssuer` and `auth.consoleOrigin` together in local mode with secure cookies. See [enrollment and rollback](ACCESS.md#browser-openid-connect-preview).

## Prerequisites

Start with [bootstrap instructions](QUICKSTART.md). Review [storage choices](STORAGE.md) and the [TLS profile](TLS.md).

Use a dedicated PostgreSQL database with schema creation rights, an existing ReadWriteMany PVC named `uplink-data` supporting POSIX hard links, and a separate writable `uplink-mirror` PVC. Ensure UID/GID 10001 has write access. Provide a Secret named `uplink-config` in the release namespace with keys `DATABASE_URL` (PostgreSQL connection URI), `UPLINK_PASSWORD` and optionally `UPLINK_TOKEN`. Restart affected pods to pick up Secret changes. Chart values allow overriding resource names. The chart can create PVCs. Provide the underlying storage, PostgreSQL, credentials and ingress. See [dedicated backup storage](BACKUPS.md#choose-a-dedicated-backup-disk).

## Build and install

Run from a checkout with Docker, Make, kubectl and Helm. Set REGISTRY to a registry namespace you control and can pull from in the cluster. The images must be built and pushed first.

```bash
export REGISTRY=registry.example.org/team
make push REGISTRY="$REGISTRY"
make package
helm upgrade --install uplink ./uplink-0.16.1.tgz \
  --set-string image="$REGISTRY/uplink:0.16.1" \
  --set-string webImage="$REGISTRY/uplink-web:0.16.1" --wait
kubectl port-forward service/uplink-web 8080:8080
```

For loopback-only HTTP testing set `--set auth.secureCookie=false` on the initial install. Visit http://127.0.0.1:8080 and authenticate as admin. Keep access private. Configure TLS, access controls, rate limits and upload limits before network exposure. This preview uses Python's development HTTP server, limited request threads and direct database connections. Benchmark database connections, shared volume throughput and gateway capacity before scaling.

Scale only the transfer tier with the same chart version.

```bash
helm upgrade uplink ./uplink-0.16.1.tgz --reset-then-reuse-values --set replicas.transfer=8 --wait
kubectl get deployments
```


## Choose configuration

Use one reviewed values file per environment. Start from [cluster values](../examples/cluster-values.yaml) for an identity-aware gateway or [lab values](../examples/lab-values.yaml) for a private single node. The lab disables Secure cookies for a loopback tunnel. Never expose it to an untrusted network.

| Setting | What to provide |
|---|---|
| image, webImage | Matching application and gateway tags built by make images |
| existingSecret | Database URI and local bootstrap credentials. In JWT mode only the database URI is required here |
| storageClaim, mirrorClaim | Existing encrypted PVC names. Keep the mirror separate |
| replicas | Separate counts for web, api and transfer. Worker remains single-instance |
| databaseConnections | Maximum simultaneous PostgreSQL sessions per Python process, default 12. Allow for all replicas, workers, rolling upgrades and independent backup utilities. This is a connection limit without session reuse. |
| transferNodeSelector | Optional label map for transfer pods. For example, label eligible nodes with `transfer=enabled` and use `--set transferNodeSelector.transfer=enabled`. Keep an NFS server off its own transfer client nodes. |
| maxConnections | Active sockets per Python HTTP replica, default 32. Budget PostgreSQL and storage concurrency separately |
| resources | Per-container requests and limits. Count the registry container when enabled |
| auth | Follow [security setup](SECURITY.md) for the JWT public key, issuer and audience |
| oci | Enable only after provisioning the [shared registry secret](OCI.md) |
| storage | Create new PVCs or reuse existing claims. Keep the three volume names distinct |
| blobs | Store package bytes on filesystem, S3 or Azure Blob |
| backup | Mount the separate archive claim and key on the worker. Schedule in Backups |
| tls | Enable TLS-only listeners and upstream verification. Keep Secure cookies on |
| metricsSecret | Optional aggregate-only Prometheus credential. See [monitoring](OBSERVABILITY.md) |
| replicationSecret | Secret containing the initiating server's peer credential encryption key. See [replication](REPLICATION.md) |
| privatePeers | Comma-separated private host:port entries permitted for peer transfers |
| privateOrigins | Exact trusted private HTTPS hosts and ports for upstream packages. Leave empty by default |

## Preview and upgrade

Review settings and ensure a recovery point exists before upgrading. Use a complete values file to keep settings reproducible.

```sh
helm lint charts/uplink --strict -f site-values.yaml
helm template uplink charts/uplink -n uplink -f site-values.yaml
helm upgrade --install uplink charts/uplink -n uplink -f site-values.yaml --atomic --wait
kubectl -n uplink get deploy
helm history uplink -n uplink
```

For an existing 0.8 release, plain --reuse-values can omit defaults introduced since installation. With Helm 3.17 the lab upgrade used --reset-then-reuse-values and explicit 0.9 image tags to merge defaults with saved overrides. Check the saved values first. Use an explicit file when removing old overrides. Use helm rollback with a reviewed previous revision only after confirming database compatibility. Helm rollback does not restore data.

## Chart organization

Chart templates separate gateway configuration, the web Deployment, shared backend Deployments and three Services. The gateway configuration checksum triggers a web rollout. Secret changes still require restarting affected deployments. A schema rejects misspelled settings and invalid types. Run make test-chart for the local/JWT and OCI combinations. See [Helm template practices](https://docs.helm.sh/docs/chart_best_practices/templates/) and [chart schema support](https://helm.sh/docs/topics/charts/).

### Storage lifecycle

Leave `collectBlobs` false for upgrades until you verify backups, inventory and exclusive ownership of the package store. Enabling it grants the worker write access to the data mount for physical reclamation. Configure logical policies separately in [Storage](STORAGE.md#managing-storage-in-011). Keep the worker at one replica.

### Registry credential key

Use a dedicated Secret for private OCI remotes. Generate a separate key for each installation and escrow it in your secret manager. For an existing deployment use the same namespace and release name throughout.

```bash
openssl rand -hex 32 | kubectl -n uplink create secret generic uplink-registry-key --from-file=key=/dev/stdin
```

Set `registryCredentialSecret: uplink-registry-key` alongside your normal values. Use an existing secret operator if available. The key must contain 32 random bytes encoded as 64 hex characters. The API and transfer pods receive it. The web gateway and worker do not. The default empty reference leaves anonymous pulls available.

The catalog stores AES-GCM ciphertext bound to the repository and upstream URL. Backups contain sealed credentials. Protect both the database and key, and keep the key separate from the archives. Restoring without the original key requires replacing the saved credentials. Changing the key requires a coordinated restart of API and transfer pods and re-entry of all upstream secrets. Rotating just an upstream token uses Settings and needs no restart.


## Readiness and storage

The gateway checks both backend services and requires two successful probes before joining the Service. Each backend checks PostgreSQL. Each transfer process separately writes and syncs a temporary file on its data mount every five seconds. A failed check or 20 seconds without a completed check makes that transfer return HTTP 503 on /ready. A single daemon thread runs this check so a stuck mount cannot consume all HTTP threads through repeated probes. This does not validate remote object storage or guarantee every network path is healthy.

Use an independent storage host for sustained NFS workloads. During an upgrade, inspect the rendered selection rules and confirm eligible nodes have capacity. Keep a copy of the previous values and Helm revision. The search change uses the existing primary key and introduces no schema migration. Rolling back to alpha.3 loses the new readiness checks and session limits.

## Keeping sign-in reachable during worker loss

In Kubernetes 1.35 or newer, set `preferSameNode: true` to prefer local ready endpoints for the web, API and transfer Services. The default is false to preserve existing placement. With this option, all three deployments use `transferNodeSelector` and spread each tier by hostname. Confirm the selected nodes can host all three tiers, including rollout capacity. For a two-worker pool labeled `transfer=enabled`, merge these settings into your existing values.

```yaml
preferSameNode: true
transferNodeSelector:
  transfer: enabled
replicas:
  web: 2
  api: 2
  transfer: 2
```

Use at least one replica of each tier per eligible node. Check placement after every scale or rollout. Spread constraints apply at scheduling time and do not rebalance existing pods. [Kubernetes traffic distribution](https://kubernetes.io/docs/reference/networking/virtual-ips/#traffic-distribution) is a preference. A node without a local endpoint can still route to a failed peer during failure detection.

- Provide healthy DNS on every worker. In the disposable k0s lab we used one CoreDNS replica per node and `PreferSameNode` on the DNS Service. Configure the equivalent through your cluster manager. The chart leaves cluster DNS alone. Check that the setting survives reconciliation.
- Verify the actual ingress path. Ingress controllers that route to Pod IPs directly can bypass Service hints. Configure health checks, short connection timeouts and removal of unavailable gateways. Never replay a submitted session POST. It can change a password.
- Check the Service endpoints and their node hints with `kubectl get endpointslices -o yaml` in the release namespace. Verify gateway readiness and database hostname resolution from each surviving worker. Test through the public hostname separately.
- To revert placement, set `preferSameNode: false` and restore your earlier replica counts. Keep working DNS redundancy.
